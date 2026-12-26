---
name: sdd-enrich
description: Retroactively add branch naming, PR convention sections, and missing size labels to existing tracker issue bodies without overwriting existing content — supporting spec-scoped (SPEC-XXXX), explicit issue numbers, and spec-less --backlog open issues. Use when adding branch names to issues, enriching spec or backlog issues, or applying developer workflow conventions to existing issues.
---

<!-- Governing: ADR-0009 (Branch Naming Conventions), ADR-0015 (Markdown-Native Configuration), SPEC-0011 (Project Organization and Workspace Enrichment), SPEC-0014 REQ "Config Resolution Pattern" -->

# Enrich Issues with Developer Workflow Conventions

> **Antigravity runtime.** This skill is written natively for Google Antigravity. Resolve `{plugin-root}` two directories up from this `SKILL.md` and see `{plugin-root}/references/antigravity-runtime.md` for tool mappings, orchestration, and worktree conventions. For the project memory file, read `AGENTS.md`, then `GEMINI.md`, then `CLAUDE.md` (first match containing `## Architecture Context` or `### SDD Configuration` wins; never duplicate sections — default to `AGENTS.md` when creating a new section). Extract targets and `--flags` from the user's request; when absent, follow this skill's documented no-argument path. Citations of the form `shared-patterns.md § "Section"` name one `##` heading — load only that section, never the whole file.

You are retroactively adding `### Branch` and `### PR Convention` sections (and missing `size/*` labels) to existing tracker issues — either for a spec, for explicit issue numbers, or across unenriched backlog issues via `--backlog`. The canonical templates for these sections live in `{plugin-root}/references/issue-authoring.md` § Enrichment Sections (which references `shared-patterns.md` for the underlying Branch Naming Conventions and PR Close Keywords). This skill is purely additive — it never replaces existing content.

## Process

<!-- Governing: ADR-0016 (Workspace Mode), SPEC-0014 REQ "Artifact Path Resolution" -->

0. **Resolve artifact paths**: Follow the **Artifact Path Resolution** pattern from `{plugin-root}/references/shared-patterns.md` § "Artifact Path Resolution" to determine the spec directory. If the user's request contains `--module <name>`, resolve paths relative to that module. The resolved spec directory is `{spec-dir}`.

### Step 0a: Tier 4 issues sync (v5.0.0+)

<!-- Governing: ADR-0026 (Tiered Index Freshness), SPEC-0019 REQ "Tier 4 Always-Sync Issues for Sprint Skills" -->

Before iterating issues, sync the `{repo}-issues` qmd collection from the tracker so the local cache reflects current issue state. This is Tier 4 of the freshness model: always sync at consumer entry, subject to a 5-minute deduplication window.

1. Read `.sdd/issues/_meta.json` with `read_file` (per `{plugin-root}/references/tracker-sync.md` § "Cursor Management"). If `last_sync` is within the last 5 minutes, skip the sync and proceed silently.
2. Otherwise, invoke the per-tracker fetch+normalize per `{plugin-root}/references/tracker-sync.md` § "Per-Tracker Sync" via `run_command` with the `cursor.{tracker}` from `_meta.json` for incremental fetch. Print a one-line note: "Syncing N issues from {tracker}…".
3. On sync failure (rate limit, auth, network), surface the failure per `{plugin-root}/references/tracker-sync.md` § "Failure Modes and Degradation" — emit a one-line warning and proceed with live tracker queries (the pre-v5 path) for this run. Do NOT block; enrichment is the user's primary intent.

1. **Parse arguments**: Extract target mode and flags from the user's request:
   - **Spec-scoped**: a SPEC number (e.g., `SPEC-0007`) or capability directory name.
   - **Explicit issue numbers**: one or more issue numbers (e.g., `sdd-enrich 3 4 5` or `sdd-enrich #3 #4`). Enriches those exact issues directly without requiring a spec.
   - **Backlog mode (`--backlog`)**: enriches all open non-`epic` issues missing `### Branch`, `### PR Convention`, or a `size/*` label, without requiring a spec.
   - `--branch-prefix <prefix>`: Custom branch prefix instead of the default prefixes. Default: `feature`.
   - `--dry-run`: Preview what would be added without modifying any issues. Default: off.
   - `--module <name>`: Resolve artifact paths relative to the named module. Default: none.

   If no target mode is provided, list available specs via `run_command` (`find {spec-dir} -maxdepth 2 -name spec.md`, reading each title with `read_file`) and use `ask_question` to offer those specs alongside `--backlog` ("Enrich all open unenriched backlog issues"). When no specs exist in `{spec-dir}`, offer `--backlog` directly instead of stopping.

2. **Resolve spec** (spec-scoped mode only): Skip Steps 2–3 when explicit issue numbers or `--backlog` are given. Otherwise follow `{plugin-root}/references/shared-patterns.md` § "Spec Resolution" (using `{spec-dir}` from Artifact Path Resolution).

3. **Read spec** (spec-scoped mode only): Use `read_file` to read `{spec-dir}/{capability-name}/spec.md` to get the spec number and understand the requirements. Validate spec pairing per `{plugin-root}/references/shared-patterns.md` § "Spec Pairing Validation". (In explicit-issue or `--backlog` mode, extract `SPEC-XXXX` opportunistically from an individual issue body if present, without requiring `spec.md`.)

4. **Detect tracker**: Follow the "Tracker Detection" flow in `{plugin-root}/references/shared-patterns.md` § "Tracker Detection". If no tracker is found, error — enrichment requires a tracker.

5. **Read branch/PR config from project memory file**: Follow the "Config Resolution" pattern in `{plugin-root}/references/shared-patterns.md` § "Config Resolution". Read the `### SDD Configuration` section from the active project memory file (`AGENTS.md`, `GEMINI.md`, or `CLAUDE.md`), specifically the `#### Branch Conventions` and `#### PR Conventions` subsections:

   ```markdown
   #### Branch Conventions
   - **Enabled**: true
   - **Prefix**: feature
   - **Epic Prefix**: epic
   - **Slug Max Length**: 50

   #### PR Conventions
   - **Enabled**: true
   - **Close Keyword**: Closes
   - **Ref Keyword**: Part of
   - **Include Spec Reference**: true
   ```

   - If `Enabled` under Branch Conventions is `false`, skip `### Branch` sections entirely
   - If `Enabled` under PR Conventions is `false`, skip `### PR Convention` sections entirely
   - Use `Prefix` from Branch Conventions as the default task prefix (overridden by `--branch-prefix`)
   - Use `Epic Prefix` from Branch Conventions for epic issues (default: `epic`)
   - Use `Slug Max Length` from Branch Conventions for slug truncation (default: 50)
   - Use `Close Keyword` from PR Conventions if set; otherwise use tracker-specific defaults
   - Use `Ref Keyword` from PR Conventions for epic/spec references (default: "Part of")

6. **Find existing issues** (via `run_command` for CLI trackers or connected Antigravity MCP tools if available):
   - **Spec-scoped mode**: Search for issues referencing the spec number:
     - **GitHub**: `gh issue list --search "SPEC-XXXX" --json number,title,body,labels --limit 100`
     - **Gitea**: `tea api --login {login} 'repos/{owner}/{repo}/issues?q=SPEC-XXXX&type=issues&state=all&limit=50'` (see `{plugin-root}/references/tracker-gitea.md`)
     - **GitLab**: `glab issue list -R {owner}/{repo} --search "SPEC-XXXX" --all --output json --per-page 100` (see `{plugin-root}/references/tracker-gitlab.md`). Write the enriched body back with `glab issue update {n} -R {owner}/{repo} --description-file {file}` — a file, not `--description`, so a multi-line body survives the shell.
     - **Jira**: Use connected Jira MCP tools with JQL containing the spec number
     - **Linear**: Use connected Linear MCP tools to search issues containing the spec number
     - **Beads**: Use `bd list` or similar via `run_command` to find tasks referencing the spec
   - **Explicit issue-number mode**: Fetch each named issue directly (GitHub: `gh issue view {n} --json number,title,body,labels`; Gitea/GitLab: `references/tracker-gitea.md` / `references/tracker-gitlab.md`).
   - **Backlog mode (`--backlog`)**: List open issues (GitHub: `gh issue list --state open --json number,title,body,labels --limit 100`; Gitea/GitLab: `references/tracker-gitea.md` / `references/tracker-gitlab.md`), skip issues carrying the `epic` label (do **not** skip on `"Implement ..."` title prefixes — ordinary backlog issues often start with `"Implement"`), and keep issues missing `### Branch`, `### PR Convention`, or a `size/*` label. If the query returns the full limit (e.g., 100 items), warn the user that older unenriched issues may exist beyond the cap and suggest paginating (`gh api --paginate` / `--page`) or re-running `--backlog` after enriching this batch.

7. **For each issue**:

   a. Read the current issue body (via tracker CLI or connected MCP tool).

   b. Check if a `### Branch` section already exists in the body. If yes, skip adding it (idempotent).

   c. Check if a `### PR Convention` section already exists in the body. If yes, skip adding it (idempotent).

   d. Determine the slug from the issue title:
      - Convert to kebab-case (lowercase, spaces and special characters replaced with hyphens)
      - Truncate to max 50 chars (or `Slug Max Length` from `Branch Conventions`)
      - Remove trailing hyphens after truncation

   e. Determine if the issue is an epic:
      - Has an `epic` label → epic
      - In spec-scoped mode only: title starts with `"Implement "` → epic (in `--backlog` and explicit-issue modes, rely on the `epic` label alone so ordinary issues like `"Implement dark mode"` are not misclassified)
      - Otherwise → task

   f. If `### Branch` section is missing and `branches.enabled` is not `false`, append:
      ```
      ### Branch
      `{prefix}/{issue-number}-{slug}`
      ```
      Where `{prefix}` is:
      - For epics: `epic` (or `Branch Conventions > Epic Prefix` or `--branch-prefix`)
      - For tasks: `feature` (or `Branch Conventions > Prefix` or `--branch-prefix`)

   g. If `### PR Convention` section is missing and `pr_conventions.enabled` is not `false`, append the clean section below (never put template comments inside the block):
      ```markdown
      ### PR Convention
      - **Close keyword**: `{close-keyword} #{issue-number}`
      ```
      When a parent epic exists, also add `- **Parent epic**: \`{ref-keyword} #{epic-number}\``. When a governing spec exists and `Include Spec Reference` is not `false`, also add `- **Spec reference**: \`Implements SPEC-XXXX\``. Omit either line whenever absent — never emit placeholder `#{epic-number}` or `SPEC-XXXX` text.
      Tracker-specific close keywords: see `{plugin-root}/references/shared-patterns.md` § "PR Close Keywords".
      Split-host: when the tracker's host differs from the code host's git remote (see that section's "Split-Host"), the first line is `Tracker: {tracker-owner}/{tracker-repo}#{issue-number}` instead of the close keyword — a bare keyword would resolve against the code host's own numbering on merge.

   h. **Auto-create labels** (Governing: SPEC-0011 REQ "Auto-Create Labels"): When applying labels like `epic` or `story` during enrichment, use the try-then-create pattern (see `{plugin-root}/references/shared-patterns.md` § "Try-Then-Create Label Pattern").

   h1. **Size label**: If the issue has no `size/*` label (and `#### Sizing > Enabled` is not `false`), add exactly one per `{plugin-root}/references/shared-patterns.md` § "Size Labels". Never change a size that is already set — enrichment is additive; re-sizing is `sdd-triage`'s job. Show the proposed size in `--dry-run` output.

   i. Update the issue body with the appended sections using the tracker CLI (via `run_command`) or connected MCP tool.

8. **`--dry-run` mode**: If `--dry-run` is set, show what sections would be added to which issues but don't modify anything:
   - For each issue: show the issue number, title, and which sections would be added
   - Show the exact content that would be appended
   - Indicate issues that would be skipped (already have the sections)

9. **Report results**: Provide a summary:
   - Number of issues enriched (had sections added)
   - Number of issues skipped (already had sections)
   - Any failures encountered (with issue numbers and error details)
   - Breakdown: how many got `### Branch`, how many got `### PR Convention`

### Step 10: Tier 1 mutation update (v5.0.0+)

<!-- Governing: ADR-0026 (Tiered Index Freshness), SPEC-0019 REQ "Tier 1 Mutation-Aware Updates" -->

After all issue body updates complete (step 7.i), trigger a narrow re-sync of the `{repo}-issues` collection so the qmd index reflects the appended `### Branch` and `### PR Convention` sections. Use the canonical update pattern from `{plugin-root}/references/qmd-helpers.md` § "Update Patterns" → "Narrow update".

1. Re-fetch the affected issues via the per-tracker fetch+normalize (only the issues that were modified — most trackers expose a list-by-IDs endpoint that's cheaper than a full re-sync).
2. Run `qmd update` via `run_command` per the qmd-helpers pattern.
3. The update is best-effort and silent on success. On failure, append a one-line warning to the report ("Index refresh failed for `{repo}-issues` — run `sdd-index update` manually") but report the enrichment itself as successful.

## Config Reference

This skill reads the `Branch Conventions` and `PR Conventions` subsections of the `### SDD Configuration` section in the active project memory file (`AGENTS.md`, `GEMINI.md`, or `CLAUDE.md`). See `{plugin-root}/references/shared-patterns.md` § "Config Resolution" for the canonical format and defaults, and § "Branch Naming Conventions" and "PR Close Keywords" for conventions.

## Rules

- MUST accept spec-scoped (`SPEC-XXXX` / capability dir), explicit issue numbers (`3 4 5` / `#3 #4`), and `--backlog` target modes — never require a spec when explicit issues or `--backlog` are given
- In `--backlog` and explicit-issue modes, MUST classify epics by the `epic` label only (not `"Implement ..."` title prefixes), and MUST warn when the open-issue query hits its page/item limit (e.g., 100) so older unenriched issues are not missed silently
- MUST omit `Parent epic` and `Spec reference` lines from `### PR Convention` when an issue has no parent epic or governing spec (never emit placeholders or inline template comments)
- MUST NOT overwrite existing `### Branch` or `### PR Convention` sections (idempotent)
- Branch slug MUST be derived from issue title (kebab-case, max 50 chars), not invented
- PR close keywords MUST match the detected tracker
- Use connected Antigravity MCP tools if available for tracker operations; otherwise use the tracker CLI (`gh` / `glab` / `tea`) via `run_command` — never assume specific MCP servers are connected (`{plugin-root}/references/antigravity-runtime.md`)
- Failures on individual issues MUST be reported but MUST NOT stop processing remaining issues
- MUST follow the Config Resolution pattern from `{plugin-root}/references/shared-patterns.md` § "Config Resolution" to read configuration from the active project memory file (`AGENTS.md`, `GEMINI.md`, or `CLAUDE.md`)
- MUST use the try-then-create pattern (see `{plugin-root}/references/shared-patterns.md` § "Try-Then-Create Label Pattern") for all label applications — never fail on missing labels (Governing: SPEC-0011 REQ "Auto-Create Labels")
- No `--review` support (utility skill)
- **v5.0.0+**: MUST trigger Tier 4 issues sync on entry per Step 0a — sync from the configured tracker into `.sdd/issues/` before iterating issues, subject to the 5-minute dedup window. On sync failure, fall back to live tracker queries with a one-line warning (NEVER block) (Governing: ADR-0026, SPEC-0019 REQ "Tier 4 Always-Sync Issues for Sprint Skills")
- **v5.0.0+**: MUST trigger Tier 1 mutation update of `{repo}-issues` after enrichment per Step 10 — best-effort, silent on success, one-line warning on failure (Governing: ADR-0026, SPEC-0019 REQ "Tier 1 Mutation-Aware Updates")
- MUST add a `size/*` label to any processed issue that lacks one, per `{plugin-root}/references/shared-patterns.md` § "Size Labels", and MUST NOT change an existing size
