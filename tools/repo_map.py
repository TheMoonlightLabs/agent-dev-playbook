#!/usr/bin/env python3
"""repo_map.py — Zero-dep AST repository symbol map with cross-file reference ranking.

Why this exists:
  Dumping entire files into an agent's context window burns tokens and degrades
  attention ("context rot"). A compact, reference-ranked symbol map gives an
  agent structural awareness of a whole codebase in ~1-2k tokens so it only
  opens the exact files it needs to edit.

Supports:
  1. Standalone CLI:
       python3 repo_map.py --root . --max-chars 6000
  2. Agent tool protocol (stdin JSON or AGENT_TOOL_INPUT env var):
       {"root": ".", "max_chars": 6000, "include_docstrings": false}
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import re
import sys
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Set

IGNORE_DIRS = {
    ".git",
    ".hg",
    ".svn",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    "node_modules",
    ".venv",
    "venv",
    "dist",
    "build",
    "target",
    ".wrangler",
}

JS_FUNC_RE = re.compile(
    r"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?(?:function\s+(\w+)\s*\(([^)]*)\)|class\s+(\w+)|(?:const|let)\s+(\w+)\s*=\s*(?:async\s*)?\(([^)]*)\)\s*=>)"
)
IDENT_RE = re.compile(r"\b[A-Za-z_][A-Za-z0-9_]{2,}\b")


@dataclass
class FileSymbols:
    rel_path: str
    symbols: List[str] = field(default_factory=list)
    defined_names: Set[str] = field(default_factory=set)
    score: float = 0.0


def extract_python_symbols(path: Path, include_docstrings: bool = False) -> FileSymbols:
    fs = FileSymbols(rel_path="")
    try:
        src = path.read_text(encoding="utf-8", errors="ignore")
        tree = ast.parse(src, filename=str(path))
    except SyntaxError:
        return fs

    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            args = [a.arg for a in node.args.args]
            prefix = "async def" if isinstance(node, ast.AsyncFunctionDef) else "def"
            sig = f"  {prefix} {node.name}({', '.join(args)}) [L{node.lineno}]"
            if include_docstrings:
                doc = ast.get_docstring(node)
                if doc:
                    sig += f"  # {doc.splitlines()[0][:60]}"
            fs.symbols.append(sig)
            fs.defined_names.add(node.name)
        elif isinstance(node, ast.ClassDef):
            bases = [ast.unparse(b) for b in node.bases] if hasattr(ast, "unparse") else []
            base_s = f"({', '.join(bases)})" if bases else ""
            fs.symbols.append(f"  class {node.name}{base_s} [L{node.lineno}]")
            fs.defined_names.add(node.name)
            for item in node.body:
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    margs = [a.arg for a in item.args.args if a.arg != "self"]
                    mprefix = "async def" if isinstance(item, ast.AsyncFunctionDef) else "def"
                    fs.symbols.append(f"    {mprefix} {item.name}({', '.join(margs)}) [L{item.lineno}]")
                    fs.defined_names.add(item.name)
    return fs


def extract_js_symbols(path: Path) -> FileSymbols:
    fs = FileSymbols(rel_path="")
    try:
        lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
    except OSError:
        return fs
    for idx, line in enumerate(lines, start=1):
        m = JS_FUNC_RE.match(line)
        if not m:
            continue
        if m.group(1):
            fs.symbols.append(f"  function {m.group(1)}({m.group(2).strip()}) [L{idx}]")
            fs.defined_names.add(m.group(1))
        elif m.group(3):
            fs.symbols.append(f"  class {m.group(3)} [L{idx}]")
            fs.defined_names.add(m.group(3))
        elif m.group(4):
            fs.symbols.append(f"  const {m.group(4)} = ({m.group(5).strip()}) => [L{idx}]")
            fs.defined_names.add(m.group(4))
    return fs


def build_repo_map(root: str = ".", max_chars: int = 6000, include_docstrings: bool = False) -> dict:
    root_path = Path(root).resolve()
    files: List[FileSymbols] = []
    token_counts: Counter[str] = Counter()

    for dirpath, dirnames, filenames in os.walk(root_path):
        dirnames[:] = sorted(d for d in dirnames if d not in IGNORE_DIRS and not d.startswith("."))
        for fname in sorted(filenames):
            p = Path(dirpath) / fname
            suffix = p.suffix.lower()
            if suffix not in {".py", ".js", ".mjs", ".cjs", ".ts", ".tsx"}:
                continue
            rel = str(p.relative_to(root_path))
            try:
                text = p.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            token_counts.update(set(IDENT_RE.findall(text)))

            fs = extract_python_symbols(p, include_docstrings=include_docstrings) if suffix == ".py" else extract_js_symbols(p)
            fs.rel_path = rel
            if fs.symbols:
                files.append(fs)

    # Rank files by cross-file reference frequency of their defined symbols
    for fs in files:
        ref_score = sum(max(0, token_counts[name] - 1) for name in fs.defined_names)
        fs.score = round(ref_score + 0.1 * len(fs.symbols), 2)

    files.sort(key=lambda f: (-f.score, f.rel_path))

    lines: List[str] = []
    used = 0
    included_files = 0
    for fs in files:
        block = f"{fs.rel_path} (refs={fs.score}):\n" + "\n".join(fs.symbols) + "\n"
        if used + len(block) > max_chars and included_files > 0:
            break
        lines.append(block)
        used += len(block)
        included_files += 1

    return {
        "ok": True,
        "root": str(root_path),
        "total_indexed_files": len(files),
        "included_files": included_files,
        "chars": used,
        "repo_map": "\n".join(lines).strip(),
    }


def main() -> int:
    if len(sys.argv) == 1:
        raw = os.environ.get("AGENT_TOOL_INPUT") or sys.stdin.read()
        if raw.strip():
            payload = json.loads(raw)
            out = build_repo_map(
                root=payload.get("root", "."),
                max_chars=int(payload.get("max_chars", 6000)),
                include_docstrings=bool(payload.get("include_docstrings", False)),
            )
            print(json.dumps(out, indent=2))
            return 0

    ap = argparse.ArgumentParser(description="Zero-dep AST repository symbol map ranked by cross-file references.")
    ap.add_argument("--root", default=".", help="Repository root directory")
    ap.add_argument("--max-chars", type=int, default=6000, help="Character budget for output map")
    ap.add_argument("--docstrings", action="store_true", help="Include first line of Python docstrings")
    ap.add_argument("--json", action="store_true", help="Output structured JSON")
    args = ap.parse_args()

    out = build_repo_map(root=args.root, max_chars=args.max_chars, include_docstrings=args.docstrings)
    if args.json:
        print(json.dumps(out, indent=2))
    else:
        print(out["repo_map"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
