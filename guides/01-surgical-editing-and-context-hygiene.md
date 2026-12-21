# 01 — Surgical Editing & Context Hygiene

> *"The difference between a 25% SWE-bench agent and a 65%+ agent is rarely the base model — it is the Agent-Computer Interface (ACI): how the agent sees the repo, edits files, and recovers from mistakes."*

---

## 1. Why Whole-File Overwrites Fail at Scale

When an agent rewrites an entire 400-line file to change 6 lines:
1. **Latency & Token Tax**: Output tokens are 3–5x more expensive and 5–10x slower than input tokens.
2. **Lazy Elision**: Models frequently emit `# ... existing code ...` and silently delete working logic.
3. **Blast Radius**: Unintended formatting or whitespace churn breaks `git blame` and pollutes PR diffs.

### Edit Format Comparison (Synthesized from Aider & SWE-agent Benchmarks)

| Edit Format | Token Efficiency | Model Reliability | Best Use Case |
|---|---|---|---|
| **Whole-file overwrite** | Poor (O(file size)) | High on <80 LOC; degrades >200 LOC | Creating brand-new small files |
| **Line-number patch** | High | Fragile (off-by-one drift after 1st edit) | Never — avoid raw line numbers |
| **`SEARCH/REPLACE` blocks** | High (O(edit size)) | Very High across frontier models | Default for 90% of edits |
| **Unified Diff (`udiff`)** | Highest | High on strong models; needs fuzzy hunk matcher | Multi-hunk refactors across large files |
| **Architect / Editor Split** | Medium | Highest on complex reasoning + precise edits | Hard architectural changes (reasoning model plans, fast model applies) |

---

## 2. Atomic Syntax-Validated Rollback (`tools/surgical_patch.py`)

A production coding harness **never** leaves a broken file on disk after a failed edit. The ACI should enforce an atomic loop:

```
  [Agent emits SEARCH/REPLACE blocks]
                  │
                  ▼
      ┌───────────────────────┐
      │  1. Exact Match Try   │ ── fail ──▶ 2. Whitespace/Fuzzy Match
      └───────────┬───────────┘                      │
                  │ ok                               │ fail
                  ▼                                  ▼
      ┌───────────────────────┐            [Return structured diff
      │  3. Syntax / AST Gate │             error + nearest context]
      └───────────┬───────────┘
                  │ fail ──▶ ROLLBACK original bytes + return line/col error
                  │ ok
                  ▼
      [Commit file + return unified diff]
```

### Using `surgical_patch.py`

```bash
echo '{
  "path": "src/app.py",
  "blocks": "<<<<<<< SEARCH\ndef foo():\n    return 1\n=======\ndef foo():\n    return 2\n>>>>>>> REPLACE"
}' | python3 tools/surgical_patch.py
```

Key properties:
- **Zero dependencies** (pure Python stdlib `difflib` + `ast`).
- **Fuzzy fallback**: Handles minor indentation/whitespace mismatches safely when a unique high-confidence match exists.
- **Automatic rollback**: For `.py` files, runs `ast.parse()` before finalizing; if syntax is invalid, restores the exact original file and returns the exact `SyntaxError` line and message.

---

## 3. Context Hygiene & AST Repo-Maps (`tools/repo_map.py`)

Dumping 15 full source files into your prompt does not make you smarter — it causes **context rot** (lost-in-the-middle degradation) and burns budget on every subsequent tool turn.

### The 3-Tier Context Ladder

1. **Tier 0 — Persistent Memory (`AGENTS.md`)**: Architecture invariants, test commands, module boundaries (<500 tokens). Always loaded first.
2. **Tier 1 — Reference-Ranked Repo Map (`repo_map.py`)**: A compact outline of files, classes, and function signatures ranked by how frequently they are referenced across the repo (<1,500 tokens).
3. **Tier 2 — Targeted File Slices**: Read *only* the exact symbol or line range you need to edit, never entire unrelated modules.

### Using `repo_map.py`

```bash
echo '{"root": ".", "max_chars": 4000}' | python3 tools/repo_map.py
```

It parses every `.py` file with `ast`, extracts top-level classes, functions, and methods, scores each file by cross-file identifier references, and prints a budget-capped architectural map.

---

## 4. Context Compaction Rules for Long-Running Agents

- **Never carry raw test logs across turns**: Summarize failures to `(file:line, assertion, root cause)` and drop the 300-line stack trace.
- **Checkpoint after every milestone**: Update your plan/notebook with verified state, then start the next phase with a clean context.
- **Separate exploration from execution**: Use `repo_map` + targeted `grep` to build a 5-line edit plan *before* opening files for editing.
