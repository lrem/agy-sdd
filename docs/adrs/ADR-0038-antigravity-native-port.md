---
status: accepted
date: 2026-12-24
decision-makers: Remigiusz Modrzejewski (lrem)
related: [ADR-0015, ADR-0022, ADR-0024, ADR-0028, ADR-0029]
---

# ADR-0038: Antigravity-Native Port of claude-plugin-sdd

## Context and Problem Statement

`joestump/claude-plugin-sdd` (v5.6.0, MIT) implements a mature Spec-Driven Development (SDD) workflow covering PRDs, MADR ADRs, OpenSpec specifications, sprint planning, parallel implementation, PR review, drift audits, artifact graphing, `qmd` semantic indexing, and Docusaurus documentation.

While upstream skills are written in the open Agent Skills format with cross-harness fallbacks (`references/harness-compat.md`), running them verbatim in Google Antigravity leaves Claude Code-specific tool names (`AskUserQuestion`, `TeamCreate`, `TaskCreate`, `EnterWorktree`), `${CLAUDE_PLUGIN_ROOT}` variables, `/sdd:*` slash-command wording, `.claude/*` paths, and Claude-specific plugin manifests (`.claude-plugin/plugin.json`) throughout every skill. Antigravity also uses a flat skill namespace, root `plugin.json` manifests with a strict field set, native subagent/workflow/scheduling primitives, and `AGENTS.md` / `GEMINI.md` project memory files.

## Decision Drivers

* **Native Antigravity ergonomics** — skills should speak Antigravity's actual tool surface (`read_file`, `edit_file`, `write_file`, `run_command`, `ask_question`, `invoke_subagent`, `send_message`, `run_workflow`, `schedule`, `update_steps`, `update_focus`) without distracting fallback translation overhead.
* **Collision safety** — Antigravity shares one flat skill namespace across built-in and installed plugins.
* **Upstream parity on core invariants** — keep `qmd` as a hard dependency (ADR-0024), preserve all governing comments (ADR-0020), keep the full fork (`docs/`, `docs-site/`, `evals/`) intact, and preserve MIT attribution.
* **Dual-harness project compatibility** — repositories using both Antigravity and Claude Code should share a single project memory configuration without duplication.
* **Scoped bot security** — automated agent pushes to `lrem/agy-sdd` run via a scoped GitHub App without `workflows: write` permission, so CI templates live under `docs/ci/` until promoted to `.github/workflows/`.

## Considered Options

* **Option A — Minimal wrapper**: add root `plugin.json` and an Antigravity column in `references/harness-compat.md`, leaving all 22 `SKILL.md` files verbatim from upstream.
* **Option B — Shallow adaptation**: keep Claude Code names in prose with Antigravity notes so rebases are tiny.
* **Option C — Deep Antigravity-native rewrite**: rewrite all 22 `SKILL.md` files and references natively for Antigravity, prefix skill names with `sdd-`, keep `qmd` required, keep the full fork (`docs/`, `docs-site/`, `evals/`), and map orchestration to `invoke_subagent`, `run_workflow`, and `schedule`.

## Decision Outcome

Chosen: **Option C — Deep Antigravity-native rewrite**.

1. **Deep native rewrite**: Strip Claude Code tool names, `${CLAUDE_PLUGIN_ROOT}`, `allowed-tools`, `argument-hint`, `/sdd:*` conventions, `.claude-plugin/`, `.claude/`, and `.claudeignore`. Replace `references/harness-compat.md` with `references/antigravity-runtime.md` and `references/claude-md-template.md` with `references/agents-md-template.md`.
2. **`sdd-` skill prefix**: Rename all 22 skills to `sdd-<name>` (`sdd-prd`, `sdd-adr`, `sdd-spec`, `sdd-plan`, `sdd-organize`, `sdd-enrich`, `sdd-triage`, `sdd-work`, `sdd-review`, `sdd-respond`, `sdd-check`, `sdd-audit`, `sdd-discover`, `sdd-search`, `sdd-docs`, `sdd-graph`, `sdd-index`, `sdd-init`, `sdd-prime`, `sdd-list`, `sdd-status`, `sdd-report-friction`).
3. **`qmd` remains a hard dependency**: Match ADR-0024 and upstream v5.0.0+. `sdd-init` refuses to run if `qmd` is missing from `PATH`.
4. **Full fork**: Retain `docs/` (ADR-0001–ADR-0037 + OpenSpecs), `docs-site/` (rebranded for `lrem/agy-sdd` with self-contained skill quick-reference generation), and `evals/` (updated for `sdd-*` and Antigravity triggers).
5. **Native orchestration**: Map parallel execution in `sdd-work`, `sdd-review`, and `--scrum`/`--review` modes to `invoke_subagent` (with `.sdd/worktrees/` or `Workspace: "share"`/`"branch"`), `send_message`, and `run_workflow`. Map `--loop` autonomous mode to `schedule` plus `.sdd/loop/` lockfile/budget/telemetry. Never instruct skills to invoke `swarm` unless the user explicitly invokes `/swarm`.
6. **Project memory file resolution**: Read order checks `AGENTS.md`, `GEMINI.md`, then `CLAUDE.md` for existing SDD sections so dual-harness repos share one source of truth; fresh `sdd-init` writes to `AGENTS.md`.
7. **Single root manifest**: `plugin.json` at the repo root uses only valid Antigravity manifest fields (`name`, `displayName`, `version`, `description`, `author`, `homepage`, `repository`, `suggestedPrompts`).
8. **CI template outside `.github/workflows/`**: Store the reference workflow at `docs/ci/ci.yml` so the repository owner promotes it to `.github/workflows/ci.yml` directly.

## Consequences

* **Positive**: Clean, idiomatic Antigravity plugin that triggers reliably on natural language, passes strict manifest and structural linting, has zero Claude Code leakage, and preserves full upstream SDD discipline.
* **Negative**: Pulling future upstream changes from `joestump/claude-plugin-sdd` requires manual semantic porting rather than clean git rebasing.
* **Mitigation**: Preserve all `<!-- Governing: ... -->` comments, `ADR-0001`–`ADR-0037`, and OpenSpec numbering so feature drift remains straightforward to compare against upstream.
