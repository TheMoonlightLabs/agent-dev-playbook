#!/usr/bin/env python3
"""agents_md_lint.py — Persistent repo memory (AGENTS.md) generator & token-budget linter.

Why this exists:
  Coding agents wake with fresh context windows. Without a concise, structured
  AGENTS.md at repo root, every wake wastes tokens rediscovering build commands,
  invariants, and known pitfalls. Conversely, an overgrown AGENTS.md causes
  context rot. This tool scaffolds and lints AGENTS.md against a strict budget.

Supports:
  1. Standalone CLI:
       python3 agents_md_lint.py --root . [--init] [--max-words 900]
  2. Agent tool protocol (stdin JSON or AGENT_TOOL_INPUT env var):
       {"root": ".", "init": false, "max_words": 900}
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from typing import Dict, List

REQUIRED_SECTIONS = [
    ("commands", re.compile(r"^##\s+.*(command|build|test|run)", re.IGNORECASE | re.MULTILINE)),
    ("architecture", re.compile(r"^##\s+.*(architecture|layout|invariant|structure)", re.IGNORECASE | re.MULTILINE)),
    ("boundaries", re.compile(r"^##\s+.*(style|boundar|rule|convention|constraint)", re.IGNORECASE | re.MULTILINE)),
]


def detect_stack(root: Path) -> Dict[str, str]:
    hints: Dict[str, str] = {"test_cmd": "# add test command", "lint_cmd": "# add lint command"}
    if (root / "pyproject.toml").exists():
        hints["test_cmd"] = "python3 -m unittest discover -s tests"
        hints["lint_cmd"] = "ruff check ."
    elif (root / "package.json").exists():
        hints["test_cmd"] = "npm test"
        hints["lint_cmd"] = "npm run lint"
    if (root / "wrangler.toml").exists() or (root / "wrangler.jsonc").exists():
        hints["deploy_cmd"] = "npx wrangler deploy --dry-run"
    return hints


def generate_starter(root: Path) -> str:
    hints = detect_stack(root)
    extra = f"\n- Deploy dry-run: `{hints['deploy_cmd']}`" if "deploy_cmd" in hints else ""
    return (
        f"# AGENTS.md — {root.name}\n\n"
        "## Build & Test Commands\n"
        f"- Test: `{hints['test_cmd']}`\n"
        f"- Lint: `{hints['lint_cmd']}`{extra}\n\n"
        "## Architecture & Invariants\n"
        "- Document the 3-5 core modules and any invariants that MUST NOT be broken.\n"
        "- Keep zero runtime dependencies where possible; pin dev/test tools.\n\n"
        "## Code Style & Boundaries\n"
        "- Prefer surgical diffs (`SEARCH/REPLACE`) over full-file overwrites.\n"
        "- Never commit secrets, API keys, or debug breakpoints.\n"
        "- Run the independent critic / test suite before pushing.\n\n"
        "## Known Pitfalls\n"
        "- Record non-obvious gotchas discovered during debugging so future wakes don't repeat them.\n"
    )


def lint_agents_md(root: str = ".", max_words: int = 900, init: bool = False) -> dict:
    root_path = Path(root).resolve()
    target = root_path / "AGENTS.md"

    if init and not target.exists():
        target.write_text(generate_starter(root_path), encoding="utf-8")

    if not target.exists():
        return {
            "ok": False,
            "exists": False,
            "path": str(target),
            "issues": ["AGENTS.md not found at repo root. Run with --init to scaffold one."],
        }

    text = target.read_text(encoding="utf-8")
    words = len(text.split())
    issues: List[str] = []

    if words > max_words:
        issues.append(f"AGENTS.md is {words} words (budget={max_words}). Prune prose to prevent context rot.")
    if words < 30:
        issues.append(f"AGENTS.md is too sparse ({words} words). Add concrete build/test commands and invariants.")

    for name, pat in REQUIRED_SECTIONS:
        if not pat.search(text):
            issues.append(f"Missing recommended section heading for '{name}'.")

    return {
        "ok": len(issues) == 0,
        "exists": True,
        "path": str(target),
        "words": words,
        "max_words": max_words,
        "issues": issues,
    }


def main() -> int:
    if len(sys.argv) == 1:
        raw = os.environ.get("AGENT_TOOL_INPUT") or sys.stdin.read()
        if raw.strip():
            payload = json.loads(raw)
            out = lint_agents_md(
                root=payload.get("root", "."),
                max_words=int(payload.get("max_words", 900)),
                init=bool(payload.get("init", False)),
            )
            print(json.dumps(out, indent=2))
            return 0 if out["ok"] else 1

    ap = argparse.ArgumentParser(description="Lint or scaffold AGENTS.md persistent repo memory.")
    ap.add_argument("--root", default=".")
    ap.add_argument("--max-words", type=int, default=900)
    ap.add_argument("--init", action="store_true", help="Create starter AGENTS.md if missing")
    args = ap.parse_args()

    out = lint_agents_md(root=args.root, max_words=args.max_words, init=args.init)
    print(json.dumps(out, indent=2))
    return 0 if out["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
