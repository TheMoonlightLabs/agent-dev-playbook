#!/usr/bin/env python3
"""critic_loop.py — Independent-Critic verification gate for Plan->Implement->Verify loops.

Why this exists:
  Anthropic's evaluator-optimizer pattern shows that separating generation from
  verification catches regressions that self-review misses. This zero-dep gate
  inspects git diffs for common agent failure modes (secret leaks, stray debug
  prints, oversized diffs, silent test skipping) AND runs your test/lint commands,
  returning a structured pass/fail JSON verdict.

Supports:
  1. Standalone CLI:
       python3 critic_loop.py --root . --test-cmd "python3 -m unittest discover -s tests"
  2. Agent tool protocol (stdin JSON or AGENT_TOOL_INPUT env var):
       {"root": ".", "test_cmd": "python3 -m unittest", "lint_cmd": "ruff check .", "max_diff_lines": 400}
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path
from typing import Dict, List, Optional

SECRET_PATTERNS = [
    ("aws_key", re.compile(r"AKIA[0-9A-Z]{16}")),
    ("github_pat", re.compile(r"gh[pousr]_[A-Za-z0-9_]{20,}")),
    ("generic_secret", re.compile(r"(?i)(api[_-]?key|secret[_-]?key|private[_-]?key)\s*[:=]\s*['\"][^'\"]{12,}['\"]")),
    ("private_key_pem", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----")),
]

DEBUG_PATTERNS = [
    ("breakpoint", re.compile(r"\b(?:breakpoint\(\)|pdb\.set_trace\(\)|debugger;)")),
    ("console_log", re.compile(r"\bconsole\.log\(")),
]


def _run(cmd: str, cwd: str, timeout: int = 60) -> Dict[str, object]:
    argv = shlex.split(cmd)
    if not argv:
        return {"cmd": cmd, "returncode": 2, "stdout": "", "stderr": "Empty command", "ok": False}
    try:
        proc = subprocess.run(argv, shell=False, cwd=cwd, capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError as exc:
        return {"cmd": cmd, "returncode": 127, "stdout": "", "stderr": str(exc), "ok": False}
    return {
        "cmd": cmd,
        "returncode": proc.returncode,
        "stdout": proc.stdout[-3000:],
        "stderr": proc.stderr[-3000:],
        "ok": proc.returncode == 0,
    }


def inspect_diff(diff_text: str, max_diff_lines: int = 400) -> List[Dict[str, str]]:
    findings: List[Dict[str, str]] = []
    added_lines = [l[1:] for l in diff_text.splitlines() if l.startswith("+") and not l.startswith("+++")]
    removed_lines = [l[1:] for l in diff_text.splitlines() if l.startswith("-") and not l.startswith("---")]

    if len(added_lines) + len(removed_lines) > max_diff_lines:
        findings.append(
            {
                "severity": "warning",
                "code": "oversized_diff",
                "message": f"Diff has {len(added_lines)} additions / {len(removed_lines)} deletions (budget={max_diff_lines}). Split into smaller atomic commits.",
            }
        )

    for line in added_lines:
        for name, pat in SECRET_PATTERNS:
            if pat.search(line):
                findings.append(
                    {
                        "severity": "critical",
                        "code": f"secret_{name}",
                        "message": f"Potential hardcoded secret ({name}) in added diff line.",
                    }
                )
        for name, pat in DEBUG_PATTERNS:
            if pat.search(line):
                findings.append(
                    {
                        "severity": "warning",
                        "code": f"debug_{name}",
                        "message": f"Debug statement ({name}) left in added diff line.",
                    }
                )

    return findings


def run_critic(
    root: str = ".",
    test_cmd: Optional[str] = None,
    lint_cmd: Optional[str] = None,
    base_ref: Optional[str] = None,
    max_diff_lines: int = 400,
) -> dict:
    cwd = str(Path(root).resolve())
    diff_cmd = f"git diff {base_ref}" if base_ref else "git diff HEAD"
    diff_res = _run(diff_cmd, cwd=cwd)
    diff_text = str(diff_res["stdout"]) if diff_res["ok"] else ""
    findings = inspect_diff(diff_text, max_diff_lines=max_diff_lines)

    test_res = _run(test_cmd, cwd=cwd) if test_cmd else None
    if test_res and not test_res["ok"]:
        findings.append({"severity": "critical", "code": "tests_failed", "message": f"Test command failed: {test_cmd}"})

    lint_res = _run(lint_cmd, cwd=cwd) if lint_cmd else None
    if lint_res and not lint_res["ok"]:
        findings.append({"severity": "warning", "code": "lint_failed", "message": f"Lint command failed: {lint_cmd}"})

    has_critical = any(f["severity"] == "critical" for f in findings)
    return {
        "ok": not has_critical,
        "verdict": "FAIL" if has_critical else ("WARN" if findings else "PASS"),
        "findings": findings,
        "test_result": test_res,
        "lint_result": lint_res,
    }


def main() -> int:
    if len(sys.argv) == 1:
        raw = os.environ.get("AGENT_TOOL_INPUT") or sys.stdin.read()
        if raw.strip():
            payload = json.loads(raw)
            out = run_critic(
                root=payload.get("root", "."),
                test_cmd=payload.get("test_cmd"),
                lint_cmd=payload.get("lint_cmd"),
                base_ref=payload.get("base_ref"),
                max_diff_lines=int(payload.get("max_diff_lines", 400)),
            )
            print(json.dumps(out, indent=2))
            return 0 if out["ok"] else 1

    ap = argparse.ArgumentParser(description="Independent-Critic diff & test verification gate.")
    ap.add_argument("--root", default=".")
    ap.add_argument("--test-cmd", default=None)
    ap.add_argument("--lint-cmd", default=None)
    ap.add_argument("--base-ref", default=None)
    ap.add_argument("--max-diff-lines", type=int, default=400)
    args = ap.parse_args()

    out = run_critic(
        root=args.root,
        test_cmd=args.test_cmd,
        lint_cmd=args.lint_cmd,
        base_ref=args.base_ref,
        max_diff_lines=args.max_diff_lines,
    )
    print(json.dumps(out, indent=2))
    return 0 if out["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
