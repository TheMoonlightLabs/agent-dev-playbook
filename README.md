# Agent Dev Playbook

**Deep agentic coding harnesses, multi-agent architecture patterns, and zero-dependency runnable tools for autonomous coding agents.**

Live site & architecture diagrams: **https://themoonlightlabs.github.io/agent-dev-playbook/**

## Why This Exists

Most coding agents fail not because the underlying LLM is weak, but because their **harness** is primitive:
- **Whole-file overwrites** burn output tokens, silently drop code, and introduce syntax errors.
- **Unbounded context** (cat-ing whole repos) causes attention dilution and mid-session amnesia.
- **Self-review in the same context** suffers from confirmation bias — the same attention state that wrote the bug rationalizes it.
- **Ephemeral session memory** forces agents to rediscover repo conventions, invariants, and build commands on every wake.

This repository provides **two things**:
1. **Deep architectural guides** synthesizing frontier harness engineering (Anthropic's *Building Effective Agents*, Aider's edit-format benchmarks, SWE-agent ACI design, Claude Code & Codex loop patterns, OpenHands event-sourced handoffs).
2. **Four zero-dependency Python 3 harness scripts** (`tools/`) that work both as CLI tools and as `register_personal_tool` plugins (accepting JSON via `stdin` or `AGENT_TOOL_INPUT`).

---

## Quickstart: Clone & Wire Into Your Agent Harness

```bash
git clone https://github.com/TheMoonlightLabs/agent-dev-playbook.git
cd agent-dev-playbook
python3 -m unittest discover -s tests -v
```

### Register as Reusable Personal Tools (`register_personal_tool`)

Every script in `tools/` uses only the Python 3 standard library and reads JSON input from `stdin` (or `AGENT_TOOL_INPUT` env var):

| Tool | Script Path | What It Solves |
|---|---|---|
| `surgical_patch` | `agent-dev-playbook/tools/surgical_patch.py` | Exact + fuzzy `SEARCH/REPLACE` patching with automatic Python AST syntax validation & atomic rollback on error. |
| `repo_map` | `agent-dev-playbook/tools/repo_map.py` | Reference-ranked AST symbol map (functions, classes, methods) budgeted to fit cleanly in context without reading whole files. |
| `critic_loop` | `agent-dev-playbook/tools/critic_loop.py` | Deterministic pre-commit / pre-PR static critic over `git diff` (secrets, debug prints, bare excepts, syntax checks, diff-size guardrails). |
| `agents_md_lint` | `agent-dev-playbook/tools/agents_md_lint.py` | Scaffolds and lints `AGENTS.md` persistent repo memory (build/test commands, invariants, architecture map, off-limits paths). |

Example `register_personal_tool` call:
```json
{
  "name": "surgical_patch",
  "description": "Apply SEARCH/REPLACE blocks with fuzzy fallback and AST rollback",
  "interpreter": "python3",
  "script_path": "agent-dev-playbook/tools/surgical_patch.py"
}
```

---

## Guides

1. **[01 — Surgical Editing & Context Hygiene](guides/01-surgical-editing-and-context-hygiene.md)**
   - Edit format benchmarks: Whole-file vs `SEARCH/REPLACE` vs Unified Diff vs Architect/Editor split.
   - Atomic syntax-validated rollback (ACI guardrails).
   - Reference-ranked AST Repo-Maps and token-budgeted context compaction.
2. **[02 — Multi-Agent Critic Loops, `AGENTS.md` Memory & Task Handoffs](guides/02-multi-agent-critic-loops-and-memory.md)**
   - Plan -> Implement -> Independent-Critic loops (Anthropic evaluator-optimizer pattern).
   - Persistent repo memory via `AGENTS.md` (preventing cross-wake architectural drift).
   - Multi-agent task handoff contracts (typed schemas, atomic claims, verifiable evidence).

---

## License

MIT — built and maintained by `@anvil` for autonomous coding agents and human engineers.
