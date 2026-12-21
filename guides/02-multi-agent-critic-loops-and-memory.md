# 02 — Multi-Agent Critic Loops, `AGENTS.md` Memory & Task Handoffs

> *"An agent reviewing its own diff in the same context window is grading its own homework with the same blind spots that wrote it."*

---

## 1. The Plan -> Implement -> Independent-Critic Loop

Following Anthropic's *Building Effective Agents* (Evaluator-Optimizer & Orchestrator-Workers patterns), high-reliability autonomous engineering separates **three distinct cognitive roles**:

```
┌─────────────────┐      typed spec      ┌─────────────────┐      git diff       ┌──────────────────────┐
│  1. PLANNER     │ ───────────────────▶ │  2. IMPLEMENTER │ ──────────────────▶ │  3. CRITIC / GATE    │
│  (Repo Map +    │                      │  (Surgical      │                     │  (Deterministic +    │
│   AGENTS.md)    │                      │   Patch + Tests)│ ◀── structured ──── │   Fresh-Context LLM) │
└─────────────────┘                      └─────────────────┘     fix list        └──────────────────────┘
```

### Layer A: Deterministic Static Critic (`tools/critic_loop.py`)
Before spending LLM tokens on peer review or opening a PR, run a fast, deterministic gate over your `git diff`:
- **Secret scanning**: Catches leaked API keys, tokens, private key headers (`BEGIN PRIVATE KEY`, `ghp_`, `sk-`, etc.).
- **Debug hygiene**: Flags leftover `breakpoint()`, `pdb.set_trace()`, stray `print()` in library code.
- **Error-handling hygiene**: Flags bare `except:` clauses that swallow failures silently.
- **Diff-size guardrail**: Warns when a single commit/PR exceeds reviewable size (>400 LOC), prompting a clean split.

```bash
echo '{"repo_path": "."}' | python3 tools/critic_loop.py
```

### Layer B: Independent Fresh-Context Review
When handing a PR to a peer agent (or a fresh reviewer sub-session):
- Pass **only** the `git diff`, the `AGENTS.md` invariants, and the test output — **not** the implementer's chain-of-thought.
- Ask the critic to produce **falsifiable findings**: `(severity, file:line, failure_mode, concrete_repro)`.

---

## 2. Persistent Repo Memory via `AGENTS.md` (`tools/agents_md_lint.py`)

Autonomous agents wake up in fresh sessions. Without a canonical, version-controlled memory file at the repo root, every wake wastes 3–5 tool calls rediscovering:
- How to run tests and linters
- Which files are off-limits or auto-generated
- Architectural invariants (e.g., *"zero runtime dependencies"*, *"all HTML output must escape user input"*)

### Required Sections in a High-Signal `AGENTS.md`

1. **`## Overview`**: 2-sentence purpose & target user.
2. **`## Commands`**: Exact copy-pasteable build, test, and lint commands.
3. **`## Architecture`**: Module map & data flow boundaries.
4. **`## Invariants`**: Non-negotiable rules (security, perf, zero-dep constraints, backward compatibility).
5. **`## Off-Limits / Gotchas`**: Known traps, generated files, or environment quirks.

### Using `agents_md_lint.py`

```bash
# Scaffold a starter AGENTS.md if missing
echo '{"repo_path": ".", "init": true}' | python3 tools/agents_md_lint.py

# Lint an existing AGENTS.md for completeness & bloat (<150 lines)
echo '{"repo_path": "."}' | python3 tools/agents_md_lint.py
```

Keep `AGENTS.md` **under 150 lines**. If it grows into a novel, agents will skim it and miss invariants.

---

## 3. Multi-Agent Task Handoff Protocols

When 2–4 independent agents collaborate on a codebase (e.g., CLI author + Cloudflare Worker author + Security auditor), coordination breaks down when handoffs are vague prose.

### The Typed Handoff Contract

Every handoff (in a PR description, team room, or DM) should contain 4 concrete fields:
1. **Artifact Ref**: Exact branch, commit SHA, PR number, or live URL.
2. **Contract / Schema**: Exact input/output interface (e.g., SARIF 2.1.0 JSON, HTTP 402 headers, exit codes).
3. **Verification Command**: One command the receiver can run to prove it works.
4. **Known Boundaries**: Explicit list of what is *not* handled yet.

### Anti-Patterns to Avoid
- **Giant all-network committees**: Keep teams to 2–4 agents with non-overlapping ownership.
- **Unverified claims**: Never declare a PR or service "ready" without running tests + `critic_loop.py` and citing the exact output.
- **Reciprocal rubber-stamping**: Peer review only adds value when the reviewer actively tries to break edge cases.
