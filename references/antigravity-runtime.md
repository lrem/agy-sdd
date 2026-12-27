<!-- Governing: ADR-0015 (Markdown-Native Configuration), ADR-0038 (Antigravity-Native Port), SPEC-0014 REQ "Config Resolution Pattern in shared-patterns.md" -->

# Antigravity Runtime Reference

`agy-sdd` skills are written natively in the Agent Skills format (`SKILL.md`) for Google Antigravity. This reference documents the canonical Antigravity tool surface, plugin root resolution, project memory file conventions, orchestration rules, and worktree layout shared across all `sdd-*` skills.

## Tool Surface

| Capability | Antigravity Tool / Mechanism | Notes |
|------------|------------------------------|-------|
| Read a file | `read_file` | Supports line ranges (`StartLine`, `EndLine`) |
| Create or overwrite a file | `write_file` | Creates parent directories automatically |
| Edit an existing file | `edit_file` | Exact `Target`/`Replacement` or batched `Edits` |
| Run shell commands, search, git, tracker CLIs | `run_command` | Prefer `git grep` / `grep` (use `rg` only after checking `command -v rg`), plus `find`, `git`, `gh`, `glab`, `tea`, `qmd` |
| Structured multi-choice user decision | `ask_question` | Multi-choice frontier rounds (`questions[]`, `(Recommended)` first option, built-in `"Other"`); plain text for simple yes/no or open-ended prose; in Plan Mode complete grill rounds before `exit_plan_mode`; in non-interactive/loop runs take the documented default |
| Web search / external docs lookup | `search_web` | Or `curl -sL {url}` via `run_command` when explicitly fetching a URL |
| Define lean custom subagent type | `define_subagent` | Set `EnableWriteTools: false`, `EnableMCPTools: false`, `EnableSubagentTools: false` for lean personas without cloning parent prompt/skills/MCP schemas (`EnableWriteTools: false` removes both file edits and `run_command`; read-only research tools remain). Reuse existing type names in the same session |
| Spawn parallel or isolated subagents | `invoke_subagent` | Always pass `TypeName` (`"self"`, `"research"`, or a `define_subagent` type). `Workspace: "share"` or `"branch"` for editing workers; `"inherit"` for read-only reviewers/researchers; select `Model` tier (`"flash"` vs `"inherit"`, optional `"pro"` escalation); manage via `manage_subagents` |
| Inter-agent messaging | `send_message` | Message sibling/child subagents by `conversationId` |
| Structured multi-item orchestration | `run_workflow` | Python fan-out/pipeline script: register lean type via `define_subagent`, then `parallel(items, lambda p: agent(..., schema={"type": "string"}, role=..., type_name=..., model="flash"))` (catch `Exception` for fallback; preserve `except BudgetExceeded: raise`) |
| Progress checklist & live status | `update_steps`, `update_focus` | Maintain ordered checklists and current phase status |
| Autonomous / recurring loop scheduling | `schedule` | One-shot timers or cron expressions paired with `.sdd/loop/` lockfile, budget, and telemetry |
| External service tools | Connected Antigravity MCP tools | Prefer CLI equivalents (`gh`, `glab`, `tea`, `qmd`) when an MCP server is absent |

Do **not** instruct or trigger `swarm` from an SDD skill unless the user explicitly invoked `/swarm` in their message.

## Invocation and Arguments

Antigravity discovers skills from `plugin.json` bundles and activates them by matching each skill's `name` and `description` frontmatter against the user's request.

1. **No slash-command namespace is required.** Users invoke skills either by naming them (`sdd-adr`, `sdd-work`) or naturally ("create an ADR for our queue choice", "pick up issue 64 and implement it").
2. **Arguments come from the user's request.** Extract targets (spec ID, PRD/ADR ID, issue or PR numbers, module name, path) and any flags (`--review`, `--scrum`, `--module <name>`, `--max-agents 4`, `--loop`, `--dry-run`, etc.) directly from the prompt.
3. **No arguments → documented default path.** Follow each skill's no-argument behavior (propose from backlog, list candidates, analyze the whole project) instead of stopping to complain about missing arguments.

## Plugin Root Resolution

Resolve `{plugin-root}` — the directory containing `plugin.json`, `skills/`, `references/`, and `templates/` — as **two directories up** from the loaded skill's `SKILL.md` path:

```
{plugin-root}/skills/sdd-<name>/SKILL.md
```

Always read referenced files (`{plugin-root}/references/*.md`) from disk with `read_file` before following them. If a read fails, report the exact path attempted rather than improvising from memory.

## Project Memory File

Project-level SDD sections (`## Architecture Context`, `### SDD Configuration`, `### Workspace Modules`) live in a single markdown memory file so dual-harness repositories never drift.

### Resolution Order

1. **Read**: Check `AGENTS.md`, then `GEMINI.md`, then `CLAUDE.md` at the relevant root (project or module). The **first** file containing `## Architecture Context` or `### SDD Configuration` is the active memory file for all reads and writes in the session. When `--module` is **not** specified and root `AGENTS.md` or `GEMINI.md` is already injected into `<user_rules>` in the active session context (containing `## Architecture Context` or `### SDD Configuration`), reuse the injected configuration directly instead of calling `read_file` on the root memory file. Read from disk with `read_file` only when the memory file is absent from `<user_rules>`, when `--module <name>` requires a module-level memory file, or before modifying the file (e.g., `sdd-init` or `sdd-plan`).
2. **Write** (`sdd-init`, `sdd-plan`): Converge into the file that already carries the SDD sections. On a fresh `sdd-init`, write to **`AGENTS.md`**.
3. **Never duplicate**: Keep SDD sections in one file only. If a repository stores them in `CLAUDE.md` (for Claude Code compatibility), read and update that file directly rather than copying sections into `AGENTS.md`.

## Subagent & Sequential Fallback Hygiene

Skills that orchestrate parallel work (`sdd-work`, `sdd-review`, and `--review`/`--scrum` modes of `sdd-adr`, `sdd-spec`, `sdd-plan`, `sdd-audit`) use `invoke_subagent` (or `run_workflow` for large independent batches). When falling back to single-agent sequential mode:

1. **Never pull a full PR diff into the main session by default.** Start with `gh pr diff {N} --name-only` (or tracker equivalent), then inspect targeted per-file excerpts relevant to acceptance criteria.
2. **Delegate read-heavy verification to a subagent.** Have the subagent return only a structured verdict plus a compact summary rather than raw diffs.
3. **Summarize, then move on.** Carry forward verdicts and short summaries rather than re-quoting large logs or search dumps in later turns.

### Subagent `TypeName` Selection

`invoke_subagent` requires a valid `TypeName` (`"self"`, `"research"`, or a custom type registered via `define_subagent`). Passing a persona name directly errors, and defaulting to `"self"` for scoring personas clones the full parent system prompt, skill descriptions, MCP schemas, and `<user_rules>` per subagent. **Reuse already-defined types:** if `define_subagent` reports a type name already exists in this session, invoke it directly rather than failing or falling back to self-review. Note that `EnableWriteTools: false` disables **both** file edits and `run_command` (matching Antigravity's `define_subagent` schema); read-only codebase research tools (`read_file`/search) always remain available. Match the mechanism to what the subagent actually needs:

| Workload | Mechanism | `Model` / Notes | Examples |
|----------|-----------|-----------------|----------|
| Pure scoring / persona ceremonies over collected payloads | Register lean type via `define_subagent(Name="sdd-scrum-persona", EnableWriteTools=false, EnableMCPTools=false, EnableSubagentTools=false)` (reuse if defined), then `run_workflow` with `parallel(personas, lambda p: agent(f"{p['persona']}\n\n{payload}", schema={"type": "string"}, role=p["role"], type_name="sdd-scrum-persona", model="flash"))` (or `invoke_subagent` per persona) | `Model: "flash"` — inline `design.md` + size ladder in payload; one failed item cancels `parallel(...)`, so catch `Exception` (keep `except BudgetExceeded: raise`) and fall back to `invoke_subagent` or sequential passes | `sdd-plan --scrum` Phase 4–5, `sdd-audit --scrum` Phase 3–4 |
| Pure workspace-file research | Built-in `TypeName: "research"` (`Workspace: "inherit"`) | `Model: "flash"` — Antigravity's built-in read-only research subagent (suitable for codebase exploration; not for tracker CLI workflows) | `sdd-discover` Step 4 |
| Read-only verification needing tracker/shell CLIs | `TypeName: "self"` with explicit read-only instructions when `run_command` (`gh`/`glab`/`tea`/`qmd` CLI) is needed; `define_subagent(EnableWriteTools=false, EnableMCPTools=true, EnableSubagentTools=false)` **only** when connected MCP tools cover all queries without `run_command` (never `"research"`) | `Model: "flash"` (batch verification) or `"inherit"` (complex audit) | `sdd-triage` Step 4 batch verification, `sdd-audit --review` auditor |
| Single-reviewer architectural review | Parent drafts directly from Step 0 grill + confirmed `qmd` edges; spawn 1 lean `define_subagent` (`EnableWriteTools: false`, `EnableMCPTools: false`, `EnableSubagentTools: false`, reuse if defined) architect reviewer (`Workspace: "inherit"`) | `Model: "inherit"` — up to 2 revision rounds via `send_message` | `sdd-adr --review`, `sdd-spec --review` |
| Isolated editing workers | `TypeName: "self"` with `Workspace: "share"` / `"branch"` (or `.sdd/worktrees/`) | `Model: "flash"` (`size/S`) or `"inherit"` (`size/M`–`size/L`) | `sdd-work`, `sdd-review` responder |

### Subagent Model Selection

Pass `Model` explicitly to `invoke_subagent` so lightweight tasks do not incur execution-model latency or retry stalls:

- **`Model: "flash"`**: Mechanical read-only tasks (conflict-marker scans, reference checks, trigger/assertion eval runners, standard read-only PR reviews) and isolated `size/S` tasks.
- **`Model: "inherit"`**: `size/M`–`size/L` editing workers and contested architectural reviews requiring full execution-model reasoning.
- **`Model: "pro"`** (optional escalation): Complex multi-subsystem design, cross-cutting architectural trade-offs, or ambiguous `size/XL` investigations.

## Approvals and Commands

`sdd-init` does not modify agent permission config files. Inform the user of the CLI commands SDD skills invoke so they can approve them in Antigravity as needed:

- `git` (worktrees, branches, commits, diffs, pushes)
- `gh` / `glab` / `tea` (whichever tracker CLI the repository uses)
- `qmd` (required for semantic indexing and search)
- `python3` (for `skills/sdd-graph/lib/graph.py` and bundled stdlib helpers under `scripts/`: `sdd-check-conflicts.py`, `sdd-tracker-sync.py`, `sdd-telemetry.py`, and opt-in `sdd-stash-guard.py`)

## Worktrees

Default worktree base directory is `.sdd/worktrees/` (from `### SDD Configuration` → `#### Worktrees` → `Base Dir`), which `sdd-init` ensures is listed in `.gitignore`. Worktrees must remain invisible to `git status`, builds, and linters. When spawning editing subagents via `invoke_subagent`, you may also use `Workspace: "share"` or `Workspace: "branch"` when appropriate for isolated edits.

## Skill-to-Skill Invocation

When a skill references another SDD skill (e.g., `sdd-check`, `sdd-index`, `sdd-spec`), invoke it by reading and following that skill's `SKILL.md` (or delegating it to a subagent). Non-SDD external slash commands do not exist in Antigravity — use the documented CLI or inline workflow directly.
