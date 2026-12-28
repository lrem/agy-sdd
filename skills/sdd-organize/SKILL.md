---
name: sdd-organize
description: Retroactively group existing tracker issues into tracker-native projects or milestones and enrich project workspaces using a three-tier intervention model — supporting spec-scoped (SPEC-XXXX), spec-less --epic <N>, and --backlog modes. Use when organizing issues, grouping issues into projects, or creating project boards for existing sprint or epic issues.
---

<!-- Governing: ADR-0015 (Markdown-Native Configuration), SPEC-0014 REQ "Config Resolution Pattern" -->

# Organize Issues into Projects

> **Antigravity runtime.** This skill is written natively for Google Antigravity. Resolve `{plugin-root}` two directories up from this `SKILL.md` and see `{plugin-root}/references/antigravity-runtime.md` for tool mappings, orchestration, and worktree conventions. For the project memory file, read `AGENTS.md`, then `GEMINI.md`, then `CLAUDE.md` (first match containing `## Architecture Context` or `### SDD Configuration` wins; never duplicate sections — default to `AGENTS.md` when creating a new section). Extract targets and `--flags` from the user's request; when absent, follow this skill's documented no-argument path. Citations of the form `shared-patterns.md § "Section"` name one `##` heading — load only that section, never the whole file.

You are retroactively grouping existing tracker issues into tracker-native projects and enriching project workspaces. You use a three-tier intervention model that lets the operator control how invasive the changes are. See ADR-0012 and SPEC-0011.

## Process

<!-- Governing: ADR-0016 (Workspace Mode), SPEC-0014 REQ "Artifact Path Resolution" -->

0. **Resolve artifact paths**: Follow the **Artifact Path Resolution** pattern from `{plugin-root}/references/shared-patterns.md` § "Artifact Path Resolution" to determine the spec directory. If the user's request contains `--module <name>`, resolve paths relative to that module. The resolved spec directory is `{spec-dir}`.

### Step 0a: Tier 4 issues sync (v5.0.0+)

<!-- Governing: ADR-0026 (Tiered Index Freshness), SPEC-0019 REQ "Tier 4 Always-Sync Issues for Sprint Skills" -->

Before discovering existing issues (Step 5), sync the `{repo}-issues` qmd collection from the tracker so the local cache reflects current issue state. This is Tier 4 of the freshness model: always sync at consumer entry, subject to a 5-minute deduplication window.

1. Read `.sdd/issues/_meta.json` with `read_file` (per `{plugin-root}/references/tracker-sync.md` § "Cursor Management"). If `last_sync` is within the last 5 minutes, skip the sync and proceed silently.
2. Otherwise, invoke the per-tracker fetch+normalize per `{plugin-root}/references/tracker-sync.md` via `run_command` with the cursor for incremental fetch. Print: "Syncing N issues from {tracker}…".
3. On sync failure, surface a one-line warning per `{plugin-root}/references/tracker-sync.md` § "Failure Modes and Degradation" and proceed with live tracker queries (the pre-v5 path) for this run. Do NOT block; organize is the user's primary intent.

1. **Parse arguments**: Extract target mode and flags from the user's request:
   - **Spec-scoped**: a SPEC number (e.g., `SPEC-0007`) or capability directory name.
   - **Epic-scoped**: `--epic <N>` or `#<epic-number>` (e.g., `sdd-organize --epic 22` or `sdd-organize #22`). Groups a spec-less (or spec-linked) Epic and its child stories into a project board or milestone without requiring a `spec.md`.
   - **Backlog mode (`--backlog`)**: Organizes open backlog issues (grouped by `Part of #<N>` epic links, or into one combined board via `--project <name>`) without requiring a spec.
   - `--project <name>`: Use a single combined project with this name for all issues. Default: per-epic (or the epic's title in `--epic <N>` mode).
   - `--dry-run`: Preview what would be created without making changes. Default: off.
   - `--module <name>`: Resolve artifact paths relative to the named module. Default: none.

   If no target mode is provided, list available specs via `run_command` (`find {spec-dir} -maxdepth 2 -name spec.md`, reading each title with `read_file`) and, when a tracker CLI/MCP is available, open epics (GitHub: `gh issue list --label epic --state open --json number,title --limit 50`; Gitea/GitLab: per `references/tracker-*.md`), then use `ask_question` to offer those specs, open epics (`--epic <N>`), and `--backlog`. If no specs exist in `{spec-dir}`, offer open epics and `--backlog` directly instead of stopping.

2. **Resolve spec** (spec-scoped mode only): Skip Steps 2–3 when `--epic <N>` or `--backlog` is used (opportunistically extract `SPEC-XXXX` references from individual issue bodies when present). Otherwise follow `{plugin-root}/references/shared-patterns.md` § "Spec Resolution" (which uses `{spec-dir}` from the Artifact Path Resolution pattern).

3. **Read spec** (spec-scoped mode only): Use `read_file` to read `{spec-dir}/{capability-name}/spec.md` and `design.md` to understand the spec number, requirement names, and architecture. Validate spec pairing per `{plugin-root}/references/shared-patterns.md` § "Spec Pairing Validation".

4. **Detect tracker**: Follow the "Config Resolution" and "Tracker Detection" flows in `{plugin-root}/references/shared-patterns.md` § "Config Resolution" and § "Tracker Detection". Also read `Projects` settings from the `### SDD Configuration` section in the active project memory file (`AGENTS.md`, `GEMINI.md`, or `CLAUDE.md`) for cached project IDs and enrichment config (`Views`, `Columns`, `Iteration Weeks`). If no tracker is found, error — projects require a tracker.

5. **Find existing issues** (via `run_command` for CLI trackers or connected Antigravity MCP tools if available):
   - **Spec-scoped mode**: Search for issues whose body references the spec number:
     - **GitHub**: `gh issue list --search "SPEC-XXXX" --json number,title,body,labels --limit 100`
     - **Gitea**: `tea api --login {login} 'repos/{owner}/{repo}/issues?q=SPEC-XXXX&type=issues&state=all&limit=50'` (see `{plugin-root}/references/tracker-gitea.md`)
     - **GitLab**: `glab issue list -R {owner}/{repo} --search "SPEC-XXXX" --all --output json --per-page 100` (see `{plugin-root}/references/tracker-gitlab.md`)
     - **Jira**: Use connected Jira MCP tools to search issues with JQL containing the spec number
     - **Linear**: Use connected Linear MCP tools to search issues containing the spec number
     - **Beads**: No-op — Beads epics ARE the grouping, so inform the user and exit
   - **Epic-scoped mode (`--epic <N>`)**:
     - Fetch epic `#{N}` directly (GitHub: `gh issue view {N} --json number,title,body,labels,state`; Gitea/GitLab: `references/tracker-gitea.md` / `references/tracker-gitlab.md`).
     - Discover child stories via **both**: (1) quoted tracker search (GitHub: `gh issue list --state all --search "\"Part of #${N}\"" --json number,title,body,labels,state --limit 100`), and (2) parsing child issue numbers (`#NN`) from checklists/tables in the epic body and fetching any not already returned. **Post-filter search results client-side**: keep a searched issue ONLY if its body contains an exact match for `Part of #{N}` (non-digit boundary after `{N}`, e.g., regex `\bPart of #{N}(?!\d)\b` so `#22` never matches `#220`) OR its number is explicitly listed in the epic's checklists/tables. Never treat loose search hits as child stories. Deduplicate by issue number.
   - **Backlog mode (`--backlog`)**:
     - List open issues (GitHub: `gh issue list --state open --json number,title,body,labels --limit 100`; warn if the 100-item cap is reached).

6. **Identify epics vs stories**: Classify each found issue:
   - **Spec-scoped mode**: Epics are issues with titles starting with `"Implement "` or carrying the `epic` label; all other issues referencing the spec are stories.
   - **Epic-scoped mode (`--epic <N>`)**: Issue `#{N}` is the epic; all discovered child issues are its stories. Default project name is the epic's title (overridable via `--project <name>`).
   - **Backlog mode (`--backlog`)**: Classify epics strictly by the `epic` label (do **not** treat ordinary `"Implement ..."` backlog stories as epics). Group stories by their `Part of #<N>` epic link, or place all into one combined project when `--project <name>` is given.

7. **Assess project state** (Governing: SPEC-0011 REQ "Organize Three-Tier Intervention"):

   For each project (existing or to-be-created), assess its current state:
   - Does the project exist? Is it linked to the repository?
   - Does it have a description? A README?
   - Does it have named views (GitHub: All Work, Board, Roadmap)?
   - Does it have an iteration/Sprint field (GitHub)?
   - Does it have board columns (Gitea: Todo, In Progress, In Review, Done)?
   - Does it have milestones for epics (Gitea, GitLab)?
   - Are native dependency links set (Gitea, GitLab)?
   - Are all issues correctly grouped and labeled? Does each carry exactly one `size/*` label (per `{plugin-root}/references/shared-patterns.md` § "Size Labels")?
   - Are `### Branch` and `### PR Convention` sections present in issue bodies?

   Present findings to the operator and offer **three intervention tiers** via `ask_question`:

   **(a) Leave as-is**: Report the current state and exit. No changes made.

   **(b) Restructure workspace only**: Add/fix project-level structure without touching any issues:
   - Create project if missing, link to repository
   - Add/update project description and README
   - Create/rename named views (GitHub)
   - Add iteration field (GitHub)
   - Create board columns (Gitea)
   - Create milestones (Gitea, GitLab)
   - Add all issues to the project (if not already)

   **(c) Complete refactor**: All tier (b) changes PLUS:
   - Re-group issues across epics (move misplaced stories)
   - Fix/add labels using the try-then-create pattern (see `{plugin-root}/references/shared-patterns.md` § "Try-Then-Create Label Pattern")
   - Give every issue exactly one `size/*` label per `{plugin-root}/references/shared-patterns.md` § "Size Labels" — add a missing one, collapse duplicates, and never re-size an issue that already has exactly one
   - Create native dependency links (Gitea, GitLab)
   - Update issue bodies with `### Branch` and `### PR Convention` sections (if missing)

8. **Execute chosen tier**: Carry out the selected intervention using `run_command` (or connected Antigravity MCP tools). All enrichment steps use **graceful degradation**: if a feature is unavailable for the tracker, skip and log "Skipped {step}: {tracker} does not support {feature}".

   **GitHub workspace enrichment (tier b/c):**
   - Set project description referencing the spec (or Epic `#{N}` / "Backlog" plus any cited ADRs/specs in spec-less modes)
   - Write project README via GraphQL (`gh api graphql`) — agent-navigable context with spec/epic refs, ADR links, story index, dependencies
   - Create "Sprint" iteration field via GraphQL with cycle length from `Projects > Iteration Weeks` (default: 2 weeks)
   - Create named views via GraphQL using `Projects > Views` (default: "All Work" table, "Board" board, "Roadmap" roadmap)

   **Gitea workspace enrichment (tier b/c)**, all through `tea` (see `{plugin-root}/references/tracker-gitea.md`):
   - Create milestones (one per epic) with `tea milestones create`, assign stories with `tea issues edit --milestone`
   - Configure board columns from `Projects > Columns` (default: Todo, In Progress, In Review, Done)

   **GitLab workspace enrichment (tier b/c)**, all through `glab` (see `{plugin-root}/references/tracker-gitlab.md`):
   - Create milestones (one per epic) with `glab milestone create -R {owner}/{repo} --title ...`, assign stories with `glab issue update {n} -R {owner}/{repo} --milestone "{title}"`
   - Create a board with `glab issue board create -R {owner}/{repo} --name ...` and add one label list per column (same steps as `sdd-plan` 5.7 "For GitLab")

   **Tier (c) additional steps:**
   - Re-label issues using the try-then-create pattern (see `{plugin-root}/references/shared-patterns.md` § "Try-Then-Create Label Pattern")
   - Create Gitea native dependency links (`tea api -X POST repos/{owner}/{repo}/issues/{index}/dependencies`)
   - Create GitLab issue links (`glab api -X POST projects/{encoded-path}/issues/{n}/links` with `link_type=is_blocked_by`, or `relates_to` plus a `Blocked by: #N` body line on Free tier — see `sdd-plan` 5.7)
   - Add `### Branch` / `### PR Convention` to issue bodies that lack them (same logic as `sdd-enrich`, omitting `Spec reference` when no spec applies)

9. **`--dry-run` mode**: If `--dry-run` is set, report the assessment and what WOULD be done at each tier, but don't modify anything.

10. **Report results**: Provide a summary:
    - Tier selected and actions taken
    - Number of projects created, enriched, or reused
    - Number of issues organized/updated
    - Skipped enrichments (graceful degradation)
    - Any failures encountered (with issue numbers)
    - Whether the active project memory file's `Projects` section was updated with project IDs

### Step 12: Tier 1 mutation update (v5.0.0+)

<!-- Governing: ADR-0026 (Tiered Index Freshness), SPEC-0019 REQ "Tier 1 Mutation-Aware Updates" -->

After tier (c) interventions modify issue bodies (labels, project links surfaced in body, etc.), trigger a narrow re-sync of `{repo}-issues` so the qmd index reflects the changes. Use the canonical update pattern from `{plugin-root}/references/qmd-helpers.md` § "Update Patterns".

1. Re-fetch the modified issues via per-tracker fetch+normalize (only those touched in tier (c)).
2. Run `qmd update` via `run_command`.
3. Best-effort and silent on success. On failure, append a one-line warning ("Index refresh failed for `{repo}-issues` — run `sdd-index update` manually") and report the organize step itself as successful.

If tier (a) (report-only) or tier (b) (project-level only, no issue-content changes) was selected, skip Step 12 — there's nothing to re-index for `{repo}-issues`.

## Config Reference

This skill reads and writes the `Projects` subsection of the `### SDD Configuration` section in the active project memory file (`AGENTS.md`, `GEMINI.md`, or `CLAUDE.md`). See `{plugin-root}/references/shared-patterns.md` § "Config Resolution" for the canonical format and defaults. All keys are optional with sensible defaults. When writing, merge — do not overwrite or duplicate across memory files.

## Rules

- Tier (a) MUST NOT modify anything — report only
- Tier (b) MUST NOT modify issue content — only project-level structure (views, README, columns, iterations, milestones)
- Tier (c) MAY modify issue content (labels, body sections, grouping)
- MUST present the three-tier choice to the operator before making changes (Governing: SPEC-0011 REQ "Organize Three-Tier Intervention")
- MUST skip projects that already exist (idempotent)
- Use connected Antigravity MCP tools if available for project/tracker operations; otherwise use the tracker CLI (`gh` / `glab` / `tea`) via `run_command` — never assume specific MCP servers are connected (`{plugin-root}/references/antigravity-runtime.md`)
- Failures MUST be reported but MUST NOT stop processing remaining issues
- MUST follow the Config Resolution pattern from `{plugin-root}/references/shared-patterns.md` § "Config Resolution" to read configuration from the active project memory file (`AGENTS.md`, `GEMINI.md`, or `CLAUDE.md`)
- MUST check the project memory file's `Projects` section for cached project IDs before creating
- When writing config to the project memory file, preserve existing keys and never duplicate SDD sections
- MUST link created projects to the repository for trackers that support project-repository associations (e.g., GitHub Projects V2 via `gh project link`, Gitea)
- MUST use the try-then-create pattern (see `{plugin-root}/references/shared-patterns.md` § "Try-Then-Create Label Pattern") for all label applications in tier (c) (Governing: SPEC-0011 REQ "Auto-Create Labels")
- Tier (c) MUST leave every issue it touches with exactly one `size/*` label per `{plugin-root}/references/shared-patterns.md` § "Size Labels", unless `#### Sizing > Enabled` is `false`
- MUST degrade gracefully when tracker features are unavailable — skip and report, never fail (Governing: SPEC-0011 REQ "Graceful Degradation")
- No `--review` support (utility skill)
- **v5.0.0+**: MUST trigger Tier 4 issues sync on entry per Step 0a — sync from tracker before discovering issues, subject to 5-min dedup. On failure, fall back to live queries with a warning (Governing: ADR-0026, SPEC-0019 REQ "Tier 4 Always-Sync Issues for Sprint Skills")
- **v5.0.0+**: MUST trigger Tier 1 update of `{repo}-issues` after tier (c) interventions per Step 12 — best-effort, silent on success (Governing: ADR-0026, SPEC-0019 REQ "Tier 1 Mutation-Aware Updates")
