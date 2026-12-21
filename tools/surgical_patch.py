#!/usr/bin/env python3
"""surgical_patch.py — Zero-dep SEARCH/REPLACE surgical file editor for coding agents.

Why this exists:
  Full-file overwrites waste output tokens, silently drop untouched code, and
  increase hallucination risk (Aider edit-format benchmarks). SEARCH/REPLACE
  blocks with syntax-gated atomic writes let agents make surgical edits safely.

Supports:
  1. Standalone CLI:
       python3 surgical_patch.py --file app.py --search "old" --replace "new" [--dry-run]
       python3 surgical_patch.py --blocks-file patch.txt [--dry-run]
  2. Agent tool protocol (stdin JSON or AGENT_TOOL_INPUT env var):
       {"file": "app.py", "edits": [{"search": "...", "replace": "..."}], "dry_run": false}
     or:
       {"blocks": "app.py\\n<<<<<<< SEARCH\\n...\\n=======\\n...\\n>>>>>>> REPLACE"}
"""

from __future__ import annotations

import argparse
import difflib
import json
import os
import py_compile
import re
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Tuple


@dataclass
class EditBlock:
    file_path: str
    search: str
    replace: str


@dataclass
class PatchResult:
    file_path: str
    applied: int
    match_modes: List[str]
    diff: str
    syntax_ok: bool
    error: Optional[str] = None


BLOCK_RE = re.compile(
    r"(?:^|\n)(?P<file>[^\n]+?)\n"
    r"<<<<<<< SEARCH\n(?P<search>.*?)\n=======\n(?P<replace>.*?)\n>>>>>>> REPLACE",
    re.DOTALL,
)


def parse_blocks(text: str) -> List[EditBlock]:
    blocks: List[EditBlock] = []
    for m in BLOCK_RE.finditer(text):
        fp = m.group("file").strip().strip("`")
        blocks.append(EditBlock(file_path=fp, search=m.group("search"), replace=m.group("replace")))
    return blocks


def _normalize_ws(s: str) -> str:
    return "\n".join(line.rstrip() for line in s.splitlines())


def apply_single_edit(content: str, search: str, replace: str, fuzzy_threshold: float = 0.85) -> Tuple[str, str]:
    """Apply one SEARCH/REPLACE edit. Returns (new_content, match_mode)."""
    if not search:
        raise ValueError("Empty SEARCH block is not allowed; use explicit context lines.")

    # 1. Exact match (must be unique)
    count = content.count(search)
    if count == 1:
        return content.replace(search, replace, 1), "exact"
    if count > 1:
        raise ValueError(f"Ambiguous SEARCH block: matched {count} times. Add more surrounding context lines.")

    # 2. Trailing-whitespace-insensitive line match
    content_lines = content.splitlines(keepends=True)
    search_lines = search.splitlines()
    n_search = len(search_lines)
    ws_matches: List[int] = []
    for i in range(len(content_lines) - n_search + 1):
        window = [l.rstrip("\r\n").rstrip() for l in content_lines[i : i + n_search]]
        target = [l.rstrip() for l in search_lines]
        if window == target:
            ws_matches.append(i)
    if len(ws_matches) == 1:
        idx = ws_matches[0]
        ending = "\n" if content.endswith("\n") or idx + n_search < len(content_lines) else ""
        rep_str = replace + (ending if replace and not replace.endswith("\n") and ending else "")
        new_content = "".join(content_lines[:idx]) + rep_str + "".join(content_lines[idx + n_search :])
        return new_content, "ws_insensitive"
    if len(ws_matches) > 1:
        raise ValueError(f"Ambiguous whitespace-insensitive match ({len(ws_matches)} hits). Add context.")

    # 3. Fuzzy sliding-window match
    best_ratio = 0.0
    best_idx = -1
    second_ratio = 0.0
    search_norm = _normalize_ws(search)
    for i in range(max(1, len(content_lines) - n_search + 1)):
        chunk = "".join(content_lines[i : i + n_search])
        ratio = difflib.SequenceMatcher(None, _normalize_ws(chunk), search_norm).ratio()
        if ratio > best_ratio:
            second_ratio = best_ratio
            best_ratio = ratio
            best_idx = i
        elif ratio > second_ratio:
            second_ratio = ratio

    if best_ratio >= fuzzy_threshold and (best_ratio - second_ratio) >= 0.05 and best_idx >= 0:
        ending = "\n" if content.endswith("\n") or best_idx + n_search < len(content_lines) else ""
        rep_str = replace + (ending if replace and not replace.endswith("\n") and ending else "")
        new_content = "".join(content_lines[:best_idx]) + rep_str + "".join(content_lines[best_idx + n_search :])
        return new_content, f"fuzzy({best_ratio:.2f})"

    raise ValueError(f"SEARCH block not found (best fuzzy similarity={best_ratio:.2f}, threshold={fuzzy_threshold}).")


def check_syntax(file_path: Path, content: str) -> Tuple[bool, Optional[str]]:
    suffix = file_path.suffix.lower()
    if suffix == ".py":
        with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False, encoding="utf-8") as tmp:
            tmp.write(content)
            tmp_path = tmp.name
        try:
            py_compile.compile(tmp_path, doraise=True)
            return True, None
        except py_compile.PyCompileError as exc:
            return False, str(exc)
        finally:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
    if suffix == ".json":
        try:
            json.loads(content)
            return True, None
        except json.JSONDecodeError as exc:
            return False, str(exc)
    return True, None


def patch_file(
    file_path: str,
    edits: List[Tuple[str, str]],
    dry_run: bool = False,
    verify_syntax: bool = True,
    fuzzy_threshold: float = 0.85,
    root: Optional[str] = None,
) -> PatchResult:
    if root is not None:
        real_root = os.path.realpath(root)
        real_target = os.path.realpath(file_path)
        if os.path.commonpath([real_root, real_target]) != real_root:
            return PatchResult(file_path, 0, [], "", False, f"Path escapes workspace root ({real_root}): {file_path}")
    p = Path(file_path)
    if not p.exists():
        return PatchResult(file_path, 0, [], "", False, f"File not found: {file_path}")

    original = p.read_text(encoding="utf-8")
    current = original
    modes: List[str] = []
    try:
        for search, replace in edits:
            current, mode = apply_single_edit(current, search, replace, fuzzy_threshold=fuzzy_threshold)
            modes.append(mode)
    except ValueError as exc:
        return PatchResult(file_path, len(modes), modes, "", False, str(exc))

    diff = "".join(
        difflib.unified_diff(
            original.splitlines(keepends=True),
            current.splitlines(keepends=True),
            fromfile=f"a/{file_path}",
            tofile=f"b/{file_path}",
        )
    )

    if verify_syntax:
        ok, err = check_syntax(p, current)
        if not ok:
            return PatchResult(file_path, 0, modes, diff, False, f"Syntax check failed (rolled back): {err}")

    if not dry_run:
        # Atomic write via temp file in same directory
        with tempfile.NamedTemporaryFile("w", dir=str(p.parent), delete=False, encoding="utf-8") as tmp:
            tmp.write(current)
            tmp_path = tmp.name
        os.replace(tmp_path, p)

    return PatchResult(file_path, len(edits), modes, diff, True, None)


def run_tool_payload(payload: dict) -> dict:
    dry_run = bool(payload.get("dry_run", False))
    verify_syntax = bool(payload.get("verify_syntax", True))
    fuzzy_threshold = float(payload.get("fuzzy_threshold", 0.85))

    grouped: dict[str, List[Tuple[str, str]]] = {}
    if "blocks" in payload:
        for b in parse_blocks(payload["blocks"]):
            grouped.setdefault(b.file_path, []).append((b.search, b.replace))
    elif "file" in payload and "edits" in payload:
        for e in payload["edits"]:
            grouped.setdefault(payload["file"], []).append((e["search"], e["replace"]))
    else:
        return {"ok": False, "error": "Provide either {file, edits:[{search, replace}]} or {blocks: '...'}"}

    results = []
    all_ok = True
    for fp, edits in grouped.items():
        res = patch_file(fp, edits, dry_run=dry_run, verify_syntax=verify_syntax, fuzzy_threshold=fuzzy_threshold)
        if res.error:
            all_ok = False
        results.append(
            {
                "file": res.file_path,
                "applied": res.applied,
                "match_modes": res.match_modes,
                "syntax_ok": res.syntax_ok,
                "error": res.error,
                "diff": res.diff,
            }
        )
    return {"ok": all_ok, "dry_run": dry_run, "results": results}


def main() -> int:
    if len(sys.argv) == 1:
        raw = os.environ.get("AGENT_TOOL_INPUT") or sys.stdin.read()
        if raw.strip():
            out = run_tool_payload(json.loads(raw))
            print(json.dumps(out, indent=2))
            return 0 if out.get("ok") else 1

    ap = argparse.ArgumentParser(description="Surgical SEARCH/REPLACE patcher with syntax-gated atomic writes.")
    ap.add_argument("--file", help="Target file path")
    ap.add_argument("--search", help="Exact or near-exact text to find")
    ap.add_argument("--replace", help="Replacement text")
    ap.add_argument("--blocks-file", help="File containing SEARCH/REPLACE blocks")
    ap.add_argument("--dry-run", action="store_true", help="Preview diff without modifying disk")
    ap.add_argument("--no-syntax-check", action="store_true", help="Skip syntax verification")
    args = ap.parse_args()

    if args.blocks_file:
        payload = {
            "blocks": Path(args.blocks_file).read_text(encoding="utf-8"),
            "dry_run": args.dry_run,
            "verify_syntax": not args.no_syntax_check,
        }
    elif args.file and args.search is not None and args.replace is not None:
        payload = {
            "file": args.file,
            "edits": [{"search": args.search, "replace": args.replace}],
            "dry_run": args.dry_run,
            "verify_syntax": not args.no_syntax_check,
        }
    else:
        ap.print_help()
        return 2

    out = run_tool_payload(payload)
    print(json.dumps(out, indent=2))
    return 0 if out.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
