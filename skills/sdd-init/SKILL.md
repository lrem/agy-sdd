---
name: sdd-init
description: Set up the project memory file (AGENTS.md) with SDD plugin references for architecture-aware sessions. Use when the user installs the plugin, says "initialize sdd", or wants to configure SDD for a repository.
---

<!-- Governing: ADR-0015 (Markdown-Native Configuration), ADR-0020 (Governing Comment Reform), ADR-0024 (qmd as hard dependency), ADR-0025 (.sdd/ directory rationale), SPEC-0002 REQ "Project Initialization", SPEC-0014 REQ "Migration from JSON to CLAUDE.md", SPEC-0019 REQ "qmd Preflight Enforcement", SPEC-0019 REQ "qmd Assumption in Consumer Skills", SPEC-0019 REQ ".sdd Gitignore Enforcement" -->

# Initialize SDD Plugin

> **Antigravity runtime.** Resolve `{plugin-root}` two directories up from this `SKILL.md` (`{plugin-root}/skills/sdd-init/SKILL.md`) and follow `{plugin-root}/references/antigravity-runtime.md` for tool mappings, memory file resolution (`AGENTS.md` → `GEMINI.md` → `CLAUDE.md`), and invocation arguments. Citations of the form `shared-patterns.md § "Section"` name one `##` heading — read only that section, never the whole file. Extract optional `--module <name>` from the user's request; when absent, initialize the project root.

Set up the project's memory file (default `AGENTS.md`) with architecture context so Antigravity sessions are design-aware. This skill uses **componentized convergence** — each component independently checks its own state and converges. No single gate blocks other components. Running `sdd-init` N times produces the same result as running it once.

Starting v5.0.0, init also enforces a hard install precondition: the `qmd` CLI MUST be available on PATH (per ADR-0024). If `qmd` is missing, `sdd-init` refuses to mutate any file so users discover the dependency at setup, not three skills deep into a workflow.

## Process

<!-- Governing: ADR-0016 (Workspace Mode), SPEC-0014 REQ "Artifact Path Resolution" -->

**Module support**: If the user's request contains `--module <name>`, resolve the module root using the Workspace Detection pattern from `{plugin-root}/references/shared-patterns.md` § "Workspace Detection". All memory file reads and writes in the steps below target the module's memory file at the module root instead of the project root. If workspace detection finds no modules and `--module` is provided, error: "No modules detected. Run `sdd-init` without `--module` first to set up workspace."

**Memory file selection**: As the config *producer*, `sdd-init` decides which project memory file carries the SDD sections. Resolve per `{plugin-root}/references/antigravity-runtime.md` § "Project Memory File":
1. Check `AGENTS.md`, then `GEMINI.md`, then `CLAUDE.md` at the relevant root.
2. If one already contains `## Architecture Context` or `### SDD Configuration`, converge into **that** file (single source of truth for dual-harness repositories).
3. On a fresh `sdd-init` where none carries SDD sections, write to **`AGENTS.md`**.
4. Never duplicate SDD sections across memory files.

All references to `{memory-file}` below mean the file selected here.

### Step -1: qmd Preflight (v5.0.0+)

<!-- Governing: ADR-0024, SPEC-0019 REQ "qmd Preflight Enforcement" -->

Before any other check or mutation, verify that the `qmd` CLI is available on PATH. Starting with v5.0.0, `qmd` is a hard dependency — every qmd-aware consumer skill (per SPEC-0019) assumes `qmd` is present, so `sdd-init` MUST refuse to operate without it.

1. Run `command -v qmd >/dev/null 2>&1` via `run_command`. If exit is non-zero, output the canonical error message and stop:

   ```
   The `qmd` CLI is required by the SDD plugin starting with v5.0.0 but was not found on PATH.

   Install with one of:
     npm install -g @tobilu/qmd
     bun install -g @tobilu/qmd

   See https://github.com/tobi/qmd for details. Re-run `sdd-init` after installing.
   ```

   The exit signal MUST be visible enough that downstream tooling (CI, install scripts) can detect the missing dependency. Do NOT modify `{memory-file}`, `.gitignore`, or any other file when this preflight fails.

2. If `qmd` is present, optionally run `qmd status` via `run_command` to detect whether the GGUF models are downloaded. Model download is `qmd`'s responsibility on first embed, NOT an init prerequisite — proceed even if models are absent. Note the upcoming ~2GB download in the Step 5 final report so users on bandwidth-constrained networks can plan.

3. Re-running `sdd-init` after a successful install is idempotent — `qmd` is present, the preflight passes silently, and no spurious changes are introduced to `{memory-file}` or `.gitignore`.

### Step 0: Component Status Scan

Before making any changes, read the current state (with `read_file` and `run_command`) and build a component checklist. This step is purely diagnostic — no mutations.

**Checks to perform:**

| Component | Check | Status Values |
|-----------|-------|---------------|
| Legacy v3 Headings | Does `{memory-file}` contain `### Design Plugin Configuration` or `### Design Plugin Skills`? | `needs-migration` / `absent` |
| Memory File | Does `{memory-file}` (`AGENTS.md`, `GEMINI.md`, or `CLAUDE.md`) exist at the target root? | `exists` / `missing` |
| Memory File Size | Measure `wc -c < "{memory-file}"` against Antigravity's 24,000-byte per-rule truncation cap | `ok (< 20,000 B)` / `warning (20,000–24,000 B)` / `over-cap (> 24,000 B)` |
| Architecture Context | Does `{memory-file}` contain `## Architecture Context`? | `present` / `missing` |
| Path References | Does `{memory-file}` contain `docs/adrs/`, `docs/openspec/specs/`, and `docs/prds/`? | `all-present` / `partial` / `missing` |
| Skills Table | Run `python3 {plugin-root}/skills/sdd-graph/lib/summary.py skills-table --plugin-root {plugin-root} --memory-file {memory-file} --format json` (Step 2b) and check `up_to_date` / `added` | `up-to-date` / `outdated` / `missing` |
| Workflow Section | Does the Workflow section contain the same steps as the canonical template? | `up-to-date` / `outdated` / `missing` |
| Session Coordination | Does `{memory-file}` contain `### Session Coordination`? | `present` / `missing` |
| SDD Configuration | Does `{memory-file}` contain `### SDD Configuration`? | `present` / `missing` |
| qmd Assumption Note | Does `{memory-file}` include the v5 `### qmd Dependency` section? | `present` / `missing` |
| Constitution Pointer | Only when a constitution exists per `shared-patterns.md` § "Constitution Resolution": does `{memory-file}` include a compact standing-rules pointer/summary? (Silent / omit row when absent.) | `up-to-date` / `outdated` / `missing` / `n/a` |
| `.sdd/` Gitignore | Does `.gitignore` contain a `.sdd/` entry? (Required for v5.0.0+ — see ADR-0025 / SPEC-0019 REQ ".sdd Gitignore Enforcement") | `present` / `missing` |
| Recommended Commands | Which CLI tools (`git`, `gh`, `glab`, `tea`, `qmd`, `python3`) are detected for Antigravity approval summary? | `summarized` |
| Workspace Modules | Does `### Workspace Modules` exist? (only check if `.gitmodules` exists) | `present` / `missing` / `n/a` |

If `{memory-file}` is `>= 20,000` bytes, display a prominent warning before making changes: Antigravity truncates each rule file (`AGENTS.md` / `GEMINI.md`) at **24,000 bytes**, so advise moving non-essential prose out of `{memory-file}` (and note exact byte count). Display the scan results before proceeding so the user can see what will change.

### Step 1: Legacy v3 Migration

This step cleanly upgrades repositories carrying legacy v3 headings (from pre-v4 installations) and notes retirement of legacy JSON configuration (deprecated by ADR-0015).

- **Heading rewrite**: If `{memory-file}` contains `### Design Plugin Configuration`, rewrite it in place to `### SDD Configuration` using `edit_file`. If it contains `### Design Plugin Skills`, rewrite it in place to `### SDD Skills` (Step 2b merges current `sdd-*` rows additively without removing custom user rows). Preserve all body content.
- **Retired JSON config**: SDD configuration is markdown-native in `{memory-file}` (`### SDD Configuration`). If a legacy v3 JSON config file is discovered in an old repository, translate its present keys (`tracker`, `branches`, `pr_conventions`, `review`, `worktrees` with `.sdd/worktrees/`, `projects`) into `### SDD Configuration` without overwriting existing markdown keys, then remove the obsolete JSON file after confirmation or deterministic migration.

No prompt is required for the deterministic, lossless heading rewrite.

### Step 2: Project Memory File Convergence

**Precondition**: Always runs. Each sub-check acts independently.

**If no memory file exists**: Read the canonical template from `{plugin-root}/references/agents-md-template.md` with `read_file` and create `AGENTS.md` (with `write_file`) containing its contents plus any config section carried over from Step 1. The template's `### SDD Skills` section contains a placeholder marker (`<!-- SDD-SKILLS-TABLE -->`) where the skills table belongs — generate the table via **Skills Table Generation** (Step 2b below) and replace the marker with the generated GFM table. Then skip to Step 3.

**If `{memory-file}` exists**, perform section-level convergence with `edit_file`. Each sub-check below runs independently:

a. **Path references**: If `docs/adrs/`, `docs/openspec/specs/`, or `docs/prds/` are missing from the `## Architecture Context` section, add them. If a DIFFERENT path exists (e.g., `docs/decisions/`), ask the user via `ask_question` (or plain text) to resolve — this is a genuine ambiguity that requires user input.

   The PRD line is `- Product Requirements Documents are in {path}` (ADR-0036). Add it whether or not the project has any PRDs — declaring the path costs nothing and is what lets `sdd-graph` and `sdd-index` find them later. Do NOT create the directory: PRDs are optional, and an empty `docs/prds/` implies a gap that is not there.

b. **Skills table**: Generate the canonical skills table dynamically by enumerating `skills/sdd-*/SKILL.md` in `{plugin-root}/skills/`. Follow the procedure in **Skills Table Generation** below. For each plugin-owned skill row that is NOT present in `{memory-file}`'s skills table (match by `sdd-<name>` in the first column), insert it. Do NOT remove existing rows — the user may have added custom entries for other skills, and those MUST be preserved (additive-only, per the Idempotency Rules below).

   **Why dynamic, not template-driven**: The plugin's set of skills changes across releases. Enumerating `skills/sdd-*/SKILL.md` at runtime makes adding a new skill a single drop-in operation — its row appears in the next `sdd-init` run automatically without hand-editing `agents-md-template.md`.

#### Skills Table Generation

<!-- Governing: SPEC-0002 REQ "Project Initialization" -->

Run the deterministic stdlib helper instead of calling `read_file` on all 22 `SKILL.md` files:

```bash
# Converging an existing memory file (additive merge; preserves custom rows):
python3 {plugin-root}/skills/sdd-graph/lib/summary.py skills-table \
  --plugin-root {plugin-root} --memory-file {memory-file} --format json

# Creating a fresh AGENTS.md from agents-md-template.md:
python3 {plugin-root}/skills/sdd-graph/lib/summary.py skills-table \
  --plugin-root {plugin-root}
```

The helper reads every `skills/sdd-*/SKILL.md` YAML frontmatter (`name`, `description`), derives the Purpose column from the first sentence (split on `. `, capped at 80 chars with `…`), orders rows by `{plugin-root}/skills/_index.json` group order (falling back to alphabetical order if `_index.json` is absent or invalid), and outputs a GFM `| Skill | Purpose |` table.

When `--memory-file` is passed, the helper performs a read-only additive merge:
- Existing rows (including custom user rows and customized `Purpose` text on existing `sdd-*` rows) are preserved verbatim.
- Only missing `sdd-*` skills are inserted at their canonical anchor position (reported in JSON `added`).
- If JSON `up_to_date` is `true`, make no edit to the `### SDD Skills` table. Otherwise replace the table body inside `### SDD Skills` with the returned `table` string via `edit_file`.

If `{plugin-root}/skills` does not exist or the helper exits non-zero, abort dynamic generation and emit a clear error — do NOT silently fall back to a stale template.

Idempotency invariant: running `sdd-init` twice in a row MUST produce zero changes on the second run.

c. **Workflow section**: Compare the current Workflow steps against `{plugin-root}/references/agents-md-template.md`. If steps are missing (e.g., a "Review" or "Respond" step), insert them at the correct position and renumber subsequent steps. Preserve existing step content.

d. **Session Coordination section**: If `### Session Coordination` heading is missing, append the section from `{plugin-root}/references/agents-md-template.md` after the Workflow section.

e. **SDD Configuration section**: If Step 1 produced config markdown and no `### SDD Configuration` section exists yet, append it at the end of the `## Architecture Context` section. If the section already exists, Step 1 already handled the merge.

f. **qmd Assumption Note** (v5.0.0+, per SPEC-0019 REQ "qmd Assumption in Consumer Skills"): Read the `### qmd Dependency` paragraph from `{plugin-root}/references/agents-md-template.md`. If `{memory-file}`'s `## Architecture Context` section does not include this paragraph (match by heading text "qmd Dependency"), append it after the existing intro paragraph and before the `### SDD Skills` heading. This documents that qmd-aware consumer skills MAY assume `qmd` is installed (because `sdd-init` enforced it) and MUST NOT include conditional fallback paths.

g. **Constitution pointer** (Governing: ADR-0037): Resolve the project constitution once via `{plugin-root}/references/shared-patterns.md` § "Constitution Resolution" (`docs/constitution.md` or configured path).
   - **If no constitution exists**: do nothing and stay completely silent — do NOT add a section, mention a constitution, or prompt the user to create one.
   - **If a constitution exists**: converge a compact `### Standing Rules (Constitution)` subsection inside `## Architecture Context` so standing owner rules are visible during everyday coding turns too (not only inside the SDD skills that explicitly load `{constitution-path}`). Include a pointer to `{constitution-path}` and a compact one-line bullet per non-retired rule (number + title only, never copying full rule bodies). Before writing, check `{memory-file}` byte size against Antigravity's 24,000-byte per-rule truncation cap: if the inline rule list would push `{memory-file}` to `>= 20,000` bytes, emit the one-line pointer to `{constitution-path}` only and surface a size warning in Step 5.

**Duplicate prevention**: Before inserting any section, check for the section heading. Before inserting a skills table row, check for the skill name. This makes the step idempotent.

### Step 3: Recommended Commands Summary (No Permission File Writes)

Antigravity manages command approvals directly in its runtime rather than through a repository permission file. **Do NOT create or modify any agent permission config file.**

Instead, detect available CLIs with `command -v git gh glab tea qmd python3` via `run_command` and include a concise informational summary in the Step 5 report listing the commands SDD skills will invoke so the user can approve them in Antigravity as needed:

| Command | Used For |
|---------|----------|
| `git` | Worktrees (`.sdd/worktrees/`), branches, commits, diffs, pushes |
| `gh` / `glab` / `tea` | Whichever tracker CLI is installed / configured for the repo |
| `qmd` | Required semantic indexing and search across ADRs, specs, PRDs, issues, and code |
| `python3` | Running `skills/sdd-graph/lib/graph.py` and `skills/sdd-graph/lib/summary.py` |

**Optional Antigravity sandbox tip (informational only — never blocking):** Users may optionally whitelist `~/.config/qmd`, `~/.cache/qmd`, and `~/.gnupg` in Antigravity sandbox settings so `qmd` and GPG-signed `git commit` calls succeed without sandbox retry round-trips. This note is strictly informational — `sdd-init` MUST NOT fail if these paths are absent or restricted, and MUST NOT modify any file outside the project memory file (and `.gitignore` per Step 3.5).

See `{plugin-root}/references/antigravity-runtime.md` § "Approvals and Commands".

### Step 3.5: `.sdd/` Gitignore Enforcement

<!-- Governing: ADR-0025 (Tracker Issues as Fourth qmd Collection), SPEC-0019 REQ ".sdd Gitignore Enforcement" -->

**Precondition**: `.sdd/` Gitignore status is `missing`.

The `.sdd/` directory holds local synced tracker issues (per ADR-0025), worktrees (`.sdd/worktrees/`), and loop state (`.sdd/loop/`). It is replaceable on demand, may carry sensitive content, and MUST NOT be committed to the repository.

1. **If `.gitignore` does not exist**: create it with `write_file` containing a single line `.sdd/` (followed by a trailing newline). Done.

2. **If `.gitignore` exists and contains `.sdd/`** (anywhere in the file, on its own line): leave the file unchanged. Idempotent — running init repeatedly MUST NOT produce duplicate `.sdd/` lines.

3. **If `.gitignore` exists but does not contain `.sdd/`**: append `.sdd/` to the end of the file using `edit_file`, preceded by a single newline if the file does not already end with one. All existing entries MUST remain in their original positions — this step is purely additive.

**No prompt needed** — `.sdd/` belongs in `.gitignore` for every v5+ project. The decision is universal, not user-preference.

### Step 4: Workspace Detection and Setup

<!-- Governing: ADR-0016 (Workspace Mode), SPEC-0014 REQ "Workspace Detection", SPEC-0014 REQ "Init Workspace Setup" -->

**Precondition**: `.gitmodules` exists in the project root.

If `.gitmodules` does not exist, skip this step silently (single-module project is the default).

If `.gitmodules` exists:

a. Parse it to extract submodule names and paths (using the algorithm in `{plugin-root}/references/shared-patterns.md` § "Workspace Detection > Step 1").

b. Display the discovered submodules to the user.

c. For each submodule, check for an existing memory file at the submodule root in read order (`AGENTS.md`, `GEMINI.md`, `CLAUDE.md`):
   - **If one exists**: Report "Already configured" and skip.
   - **If none exists**: Offer to create `AGENTS.md` with a minimal `## Architecture Context` section via `ask_question` (or plain text).

d. **Write `### Workspace Modules` table** in the root `{memory-file}` (inside the `## Architecture Context` section). If the table already exists, update it with any newly discovered modules (preserve existing entries).

### Step 5: Report

Output a component-level status table showing what was done, plus the recommended commands for Antigravity approval.

**When changes were made:**

```
## SDD Plugin Init Report

| Component | Status | Action Taken |
|-----------|--------|-------------|
| Memory File | Updated | Converged {memory-file} |
| Architecture Context | Up to date | No changes |
| Skills Table | Updated | Added sdd-review, sdd-respond |
| Workflow | Updated | Added Review step, renumbered subsequent steps |
| Session Coordination | Added | New section appended |
| .sdd/ Gitignore | Added | Appended `.sdd/` to `.gitignore` |
| Workspace | Skipped | No .gitmodules found |

### Recommended Commands to Approve in Antigravity:
- `git`, `{detected tracker CLI}`, `qmd`, `python3`

### Optional Sandbox Tip (non-blocking):
- Consider whitelisting `~/.config/qmd`, `~/.cache/qmd`, and `~/.gnupg` in Antigravity sandbox settings so `qmd` and GPG-signed `git commit` calls avoid sandbox retry round-trips.

### Next steps:
- Prime a session with context: `sdd-prime [topic]`
- Review your architecture: `sdd-check`
```

**When everything is already up-to-date:**

```
## SDD Plugin Already Up to Date

All components are current. No changes made.

| Component | Status |
|-----------|--------|
| Memory File | Up to date ({memory-file}) |
| Architecture Context | Up to date |
| Skills Table | Up to date ({N} skills) |
| Workflow | Up to date ({N} steps) |
| Session Coordination | Present |
| SDD Configuration | Present |
| .sdd/ Gitignore | Present |
```

**When `AGENTS.md` is created (first run):**

```
## SDD Plugin Initialized

Created AGENTS.md with architecture context.

### What was created:
- New `AGENTS.md` at project root
- Reference to `docs/adrs/` (Architecture Decision Records)
- Reference to `docs/openspec/specs/` (OpenSpec Specifications)
- Reference to `docs/prds/` (Product Requirements Documents, optional)
- SDD plugin skills table and workflow guide
- `.sdd/` ensured in `.gitignore`

### Recommended Commands to Approve in Antigravity:
- `git`, `{detected tracker CLI}`, `qmd`, `python3`

### Optional Sandbox Tip (non-blocking):
- Consider whitelisting `~/.config/qmd`, `~/.cache/qmd`, and `~/.gnupg` in Antigravity sandbox settings so `qmd` and GPG-signed `git commit` calls avoid sandbox retry round-trips.

### Next steps:
- Create your first ADR: `sdd-adr [description]`
- Create your first spec: `sdd-spec [capability]`
- Prime a session with context: `sdd-prime [topic]`
```

## Content Reference

When creating a fresh `AGENTS.md` or checking for drift in any **non-skills-table** section (intro paragraph, `qmd` Dependency, Workflow, Session Coordination, Governing Comments), read the canonical content from `{plugin-root}/references/agents-md-template.md`. That file is the source of truth for everything except the `### SDD Skills` table.

The `### SDD Skills` table is generated dynamically from `skills/sdd-*/SKILL.md` frontmatter — see **Skills Table Generation** under Step 2b. The template file contains a `<!-- SDD-SKILLS-TABLE -->` placeholder marker in the skills section; `sdd-init` replaces that marker when materializing a fresh `AGENTS.md`, and converges additively against an existing memory file.

## Idempotency Rules

Each component is independently idempotent:

- **Legacy Heading Rewrite**: Skip if neither `### Design Plugin Configuration` nor `### Design Plugin Skills` is present.
- **Skills table**: Skip rows already present (match by `sdd-<name>` in first column). Never remove existing rows.
- **Workflow**: Skip steps already present (match by step name). Never remove existing steps.
- **Named sections**: Skip if heading already exists (`### Session Coordination`, `### SDD Configuration`, `### qmd Dependency`).
- **`.sdd/` Gitignore**: Skip if `.sdd/` already appears on its own line in `.gitignore`.
- **Workspace**: Skip submodules that already have a memory file. Skip if `### Workspace Modules` already exists and is current.
- Running `sdd-init` N times produces the same result as running it once.
- Init NEVER removes content from `{memory-file}` (additive only, except lossless heading rewrites / merging during migration where existing markdown values take precedence on conflicts).
- NEVER append a duplicate `## Architecture Context` section.
- NEVER duplicate SDD sections across `AGENTS.md`, `GEMINI.md`, and `CLAUDE.md`.
- NEVER mutate agent permission config files.

## Rules

- MUST use componentized convergence — each component checks its own precondition, no single gate blocks other components
- MUST be idempotent — running twice produces no duplicate content
- MUST NOT remove or modify any existing content in `{memory-file}` (except lossless heading rewrites / config merge)
- MUST append the Architecture Context section after existing content, not prepend
- On a fresh init with no existing memory file carrying SDD sections, MUST create `AGENTS.md`
- Do NOT create `docs/adrs/`, `docs/openspec/specs/`, or `docs/prds/` directories — those are created by `sdd-adr`, `sdd-spec`, and `sdd-prd` when needed
- MUST NOT create or modify agent permission config files — instead, summarize recommended CLI commands (`git`, detected tracker CLI, `qmd`, `python3`) per Step 3
- MUST detect `.gitmodules` and offer workspace setup when submodules are found (Governing: ADR-0016, SPEC-0014 REQ "Init Workspace Setup")
- MUST NOT create submodule memory files without the user's consent, gathered via `ask_question` or plain text
- MUST write `### Workspace Modules` table in root `{memory-file}` when workspace is detected
- MUST read canonical template from `{plugin-root}/references/agents-md-template.md` for section-level diffing of non-skills-table content — never hardcode template content in this skill
- MUST generate the `### SDD Skills` table dynamically via `python3 {plugin-root}/skills/sdd-graph/lib/summary.py skills-table --plugin-root {plugin-root} --memory-file {memory-file}` (Step 2b) instead of manually reading all 22 `SKILL.md` files
- MUST preserve user-added rows in the `### SDD Skills` table during convergence
- MUST check `{memory-file}` byte size in Step 0 and warn when `>= 20,000` bytes (approaching) or `> 24,000` bytes (exceeding) Antigravity's 24,000-byte per-rule truncation cap
- When a project constitution exists (per `shared-patterns.md` § "Constitution Resolution"), MUST converge a compact `### Standing Rules (Constitution)` pointer/summary in `{memory-file}` without pushing it past the 24 KB rule cap; when none exists, stay silent (Governing: ADR-0037)
- MUST display component status scan before making changes
- MUST report all changes in the final component status table
- **v5.0.0+**: MUST run the `qmd` preflight (Step -1) before any other check or mutation. If `qmd` is not on PATH, MUST refuse to operate and emit the canonical install message — silent fall-through to the rest of init MUST NOT happen (Governing: ADR-0024, SPEC-0019 REQ "qmd Preflight Enforcement")
- **v5.0.0+**: MUST add `.sdd/` to `.gitignore` (creating the file if absent) per Step 3.5. Idempotent — duplicate `.sdd/` lines MUST NOT be appended; existing `.gitignore` entries MUST remain in their original positions (Governing: ADR-0025, SPEC-0019 REQ ".sdd Gitignore Enforcement")
- **v5.0.0+**: MUST converge the `### qmd Dependency` paragraph in `{memory-file}` per Step 2 sub-check (f). The paragraph documents the v5 invariant that qmd-aware consumer skills MAY assume `qmd` is installed (Governing: SPEC-0019 REQ "qmd Assumption in Consumer Skills")
