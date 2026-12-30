---
name: sdd-work
description: Pick up tracker issues and implement them in parallel using git worktrees and worker subagents, opening PRs with automatic post-PR review and fix chaining, or running autonomous --loop backlog execution with --resume crash recovery. Use when the user asks to work on issues, implement a spec, start coding from the backlog, dispatch parallel agents against planned issues, open a PR and automatically chain review/fix steps, grind through the backlog autonomously, or resume an interrupted loop with --resume (unless it is a PR review loop). Do NOT use for questions explaining how sdd-work, its flags, or its output work.
---

<!-- Governing: ADR-0017 (Parallel Agent Coordination), ADR-0020 (Governing Comments), SPEC-0015 REQ "Issue Lifecycle Labels", SPEC-0015 REQ "Pre-Flight PR Awareness", SPEC-0015 REQ "Topological Merge Ordering", SPEC-0015 REQ "Design Document Isolation" -->
<!-- Governing: ADR-0015 (Markdown-Native Configuration), SPEC-0014 REQ "Config Resolution Pattern" -->
<!-- Governing: ADR-0007 (tasks.md Fallback), SPEC-0006 (Tasks.md Fallback for Trackerless Projects) -->

# Work on Issues

> **Antigravity Runtime.** Resolve `{plugin-root}` as two directories up from this `SKILL.md` (`{plugin-root}/skills/sdd-work/SKILL.md`). Tool conventions, project memory resolution (`AGENTS.md`, `GEMINI.md`, then `CLAUDE.md`), and subagent/worktree rules live in `{plugin-root}/references/antigravity-runtime.md`. Citations of the form `shared-patterns.md § "Section"` refer to a single `##` heading in `{plugin-root}/references/shared-patterns.md` — read only that section, not the entire file. Extract targets and flags directly from the user's request.

You are picking up tracker issues and implementing them in git worktrees. For `N >= 2` issues, each gets its own worktree and worker subagent; for `N == 1`, execute directly in-session and reuse an isolated linked worktree when already inside one.

<!-- Governing: ADR-0028 (/loop Autonomous Mode), ADR-0039 (Two-Stage Cold-Context Review Pipeline), SPEC-0020 REQ "Lockfile Schema and Acquisition", SPEC-0020 REQ "Budget Schema and Persistence", SPEC-0020 REQ "Telemetry Schema", SPEC-0020 REQ "Resume Contract", SPEC-0020 REQ "Resume Contract Reconciliation" -->

> **Loop Mode (opt-in).** Load `{plugin-root}/references/loop-mode-work.md` (plus `loop-primitives.md` and `loop-telemetry.md`) when `--loop`, `--resume`, `--status`, or `--cancel` is passed. Single-shot runs without those flags may read only `loop-mode-work.md § "Post-PR Chain"` and `loop-telemetry.md` for Post-PR Chain telemetry and MUST create no `.sdd/loop/` lock or budget files (`--dry-run` writes zero files).

## Process

<!-- Governing: ADR-0016 (Workspace Mode), SPEC-0014 REQ "Artifact Path Resolution" -->

0. **Resolve artifact paths**: Follow the **Artifact Path Resolution** pattern from `{plugin-root}/references/shared-patterns.md` § "Artifact Path Resolution" to determine the ADR and spec directories. If the user's request contains `--module <name>`, resolve paths relative to that module. The resolved spec directory is `{spec-dir}` and the resolved ADR directory is `{adr-dir}`.

   <!-- Governing: ADR-0037 (SDD Constitution), ADR-0015 (Markdown-Native Configuration) -->

   0a. **Resolve the project constitution**: Follow `{plugin-root}/references/shared-patterns.md` § "Constitution Resolution" once for the run. Resolved rules become `{constitution}`, passed to every worker in step 10 and consulted at every stop this skill would otherwise make on ambiguous scope. No constitution means every constitution step below is skipped silently, with no prompt and no mention in output.

1. **Parse arguments**: Extract targets and flags from the user's request.

   **Target resolution:**
   - If a SPEC number is provided (e.g., `SPEC-0003`), find all open tracker issues referencing that spec.
   - If issue numbers are provided (e.g., `42 43 47`), work on those specific issues.
   - If no target is provided (ignoring flags), **review the backlog** (see step 4) and propose a work plan (see step 1a below) — do NOT require a spec.
   - In `tasks.md` fallback mode (no tracker configured), a target may be a SPEC number (resolving `{spec-dir}/{capability-name}/tasks.md`), a section number or synthetic task-group ID (`1`, `## 1.`, or `tasks-{spec-name}-1`), or omitted (scan `{spec-dir}/*/tasks.md`).

   **1a. Backlog proposal (no arguments):** After step 4, rank workable issues favoring blockers of other issues, features over chores, no-dependency starts, and epic/project clusters. Select up to `--max-agents` (default 4) and ask via `ask_question` (or plain yes/no):
   > "Here are the issues I'd like to work on. Approve or adjust before I start."
   ```
   | # | Issue | Project/Epic | Rationale |
   |---|-------|-------------|-----------|
   | 1 | #42 JWT Token Generation | Auth Module | Unblocks #43 and #44 |
   | 2 | #47 Setup DB Schema | Core | No dependencies, foundational |
   ```
   Options: "Approve this batch" / "Let me pick manually" (if chosen, show full backlog and ask for issue numbers).

   **Flag parsing:**
   - `--max-agents N`: Maximum concurrent worker subagents. Default: 4 (or project memory file `Worktrees > Max Agents`).
   - `--draft`: Create draft PRs instead of regular PRs. Default: off (or project memory file `Worktrees > PR Mode`).
   - `--dry-run`: Preview what would happen without creating worktrees or doing any work. Default: off.
   - `--no-tests`: Skip test execution in workers. Default: off.
   - `--module <name>`: Resolve artifact paths relative to the named module. Default: none.
   - `--no-chain`: Skip the post-PR chain (`sdd-review` + `sdd-respond` / inline CI-fix loop). Default: off.

2. **Load architecture context** (when a spec is provided or issues reference a spec): Read the spec's `spec.md` and `design.md` with `read_file`. Validate spec pairing per `{plugin-root}/references/shared-patterns.md` § "Spec Pairing Validation". Scan for referenced ADRs (e.g., `ADR-0001`) and read those too. This context will be sent to every worker. If no spec is associated with the selected issues, skip this step — workers will rely on issue body and codebase context alone.

3. **Detect tracker**: Follow the "Tracker Detection" flow in `{plugin-root}/references/shared-patterns.md` § "Tracker Detection". Fallback to `tasks.md` parsing at `{spec-dir}/*/tasks.md` (per ADR-0007 and SPEC-0006) if no tracker is found.

   Use connected Antigravity MCP tools for the tracker if available; otherwise use the tracker CLI (`gh`, `glab`, or `tea`) via `run_command`.

3a. **Batched pre-flight & lazy lifecycle labels** (Governing: SPEC-0015 REQ "Issue Lifecycle Labels"):

   Run one batched pre-flight read (reused in Steps 4 and 8a) and create **only** missing lifecycle labels (`shared-patterns.md` § "Try-Then-Create Label Pattern") — never unconditional `gh label create --force`:

   | Label | Color | Meaning |
   |-------|-------|---------|
   | `queued` | `#CCCCCC` | Queued, not started |
   | `in-progress` | `#FBCA04` | Agent actively working |
   | `in-review` | `#0E8A16` | PR awaiting review |
   | `merged` | `#6E40C9` | PR merged |

   ```bash
   gh label list --json name --limit 200
   gh pr list --state open --json number,title,headRefName,body,url,labels --limit 50
   gh issue list --label in-progress --json number,title,body --limit 50
   git worktree list
   # Explicit targets: gh issue view {issue-number} --json number,title,body,state,stateReason,labels
   # Create ONLY labels absent from `gh label list`:
   gh label create "{missing-name}" --color "{hex}" --description "{desc}"
   ```
   Gitea/GitLab: `references/tracker-gitea.md` / `tracker-gitlab.md` (GitLab: create missing labels before first apply). `tasks.md` fallback: skip labels.

3b. **Define protected paths** (Governing: ADR-0017, ADR-0020, SPEC-0015 REQ "Design Document Isolation"):

   The following paths are **protected** and MUST NOT be modified by worker subagents in feature branches:

   | Protected Path | Reason |
   |---------------|--------|
   | `{spec-dir}` | Spec changes require coordinated review |
   | `{adr-dir}` | ADR changes require coordinated review |
   | `{constitution-path}` (when configured) | Standing owner rules require coordinated review |
   | `AGENTS.md` (project root) | Shared Antigravity/project memory — concurrent edits cause conflicts |
   | `GEMINI.md` (project root) | Shared Gemini/project memory — concurrent edits cause conflicts |
   | `CLAUDE.md` (project root) | Shared project memory — concurrent edits cause conflicts |
   | `.claude-plugin-design.json` | Plugin configuration — concurrent edits cause conflicts |

   **Exception:** Governing comments (per ADR-0020) MUST be added in feature PRs, not deferred. These are inline code comments (e.g., `// Governing: ADR-XXXX, SPEC-XXXX REQ "..."`) and are NOT considered design document modifications.

   This list is passed to every worker in step 9.4 and enforced in worker step 7a.

3c. **Tier 4 issues sync** (v5.0.0+):

   <!-- Governing: ADR-0026 (Tiered Index Freshness), SPEC-0019 REQ "Tier 4 Always-Sync Issues for Sprint Skills" -->

   Before step 4, sync `{repo}-issues` from the tracker (5-min dedup per `tracker-sync.md` § "Cursor Management"), resolving `.sdd/issues/` and `.sdd/loop/` against primary repo root `{sdd-root}` so linked worktrees share one Tier 4 cache and telemetry history:
   ```bash
   COMMON_DIR="$(git rev-parse --path-format=absolute --git-common-dir 2>/dev/null)"
   SDD_ROOT="$(if [ -n "$COMMON_DIR" ]; then cd "$COMMON_DIR/.." && pwd; else git rev-parse --show-toplevel; fi)"
   ```
   1. Run `python3 {plugin-root}/scripts/sdd-tracker-sync.py --check-freshness` (checks `{sdd-root}/.sdd/issues/_meta.json`; exit `0` = fresh <5 min, skip silently).
   2. Otherwise fetch tracker issue JSON and normalize via `python3 {plugin-root}/scripts/sdd-tracker-sync.py --tracker {tracker} --input -` per `tracker-sync.md`; print: "Syncing N issues from {tracker}…".
   3. On failure, warn once per `tracker-sync.md` § "Failure Modes and Degradation" and fall back to live tracker queries (never block).

4. **Discover workable issues**: Search the tracker for open issues via `run_command` (or connected MCP tools):
   - If a **spec** was provided: find all open issues referencing that spec.
   - If **issue numbers** were provided: fetch those specific issues.
   - If **no arguments** were provided: fetch all open, non-epic issues across the tracker (or the configured project/milestone scope in the project memory file's `Projects` section if present).

   **Filtering rules:**
   - **Skip epics**: Issues labeled `epic` or titled "Implement ..." are grouping issues, not implementation work.
   - **Missing `### Branch` sections**: When **explicitly targeting issue(s) by number** (e.g., `sdd-work 42` or `sdd-work #3 #4`, whether spec-less or referencing a spec/epic) and `Branch Conventions > Enabled` is `true` (default), derive `{prefix}/{N}-{slug}` and `### PR Convention` (`{close-keyword} #{N}`, or split-host `Tracker: {tracker-owner}/{tracker-repo}#{N}`, adding `Parent epic` / `Spec reference` lines when present in the issue body and omitting them when absent) from `Branch Conventions` / `PR Conventions` in the active project memory file, append missing sections inline (preview only under `--dry-run`), and proceed. For spec-scoped (`sdd-work SPEC-XXXX`) or unfiltered backlog scans (or when `Branch Conventions > Enabled` is `false`), skip unenriched issues and suggest `sdd-enrich` (`SPEC-XXXX`, `#N`, or `--backlog`).
   - **Extract branch names**: Parse the `### Branch` section from each issue body to get the deterministic branch name (e.g., `feature/42-jwt-token-generation`).
   - **Extract PR conventions**: Parse the `### PR Convention` section for close keywords and epic references.
   - **Detect dependency ordering**: Respect issue dependencies when queuing. For **Gitea** / **GitLab** native dependency APIs, see `references/tracker-gitea.md` / `references/tracker-gitlab.md`. (Governing: SPEC-0011 REQ "Gitea Native Dependencies")

   - **Enforce dependency readiness** (Governing: SPEC-0015 REQ "Issue Lifecycle Labels"):
     1. Parse `Depends on #NNN`, `Blocked by #NNN`, `blocks:`, or `#NNN` in dependency sections.
     2. Query each dependency's state, `stateReason`, linked PRs, and labels (`gh issue view {dep} --json state,stateReason,labels,closedByPullRequestsReferences`).
     3. **Satisfied** if labeled `merged` **OR** `CLOSED` (`stateReason == "COMPLETED"` or linked merged PR), even with stale `in-review` from a human UI merge — opportunistically run `gh issue edit {dep} --remove-label "in-review" --add-label "merged"` (best-effort). Otherwise **blocked** (MUST NOT start).
     4. Report blockers: `Issue #274 is blocked by #273 (currently: in-progress)`.
     5. Queue blocked issues in a **deferred queue**; re-check when deps reach `merged` (step 11).
     6. Gitea/GitLab: also check native dependency APIs.

   If no workable issues are found after filtering, report why and suggest `sdd-plan` (no issues at all) or `sdd-enrich` (issues exist but lack branch sections).

   **`tasks.md` fallback discovery (when no tracker is configured)** (Governing: ADR-0007, SPEC-0006):
   - **Location**: Read `{spec-dir}/{capability-name}/tasks.md` (when a spec is specified or only one exists) or scan `{spec-dir}/*/tasks.md` (when no spec is specified). Do NOT look for a repo-root `tasks.md`.
   - **Task groups**: Parse each numbered `## N. {Section Title}` heading as a workable task group with synthetic ID `tasks-{spec-name}-N` (matching `{plugin-root}/references/tracker-sync.md` § "tasks.md fallback") and its `- [ ] N.Y ...` checkboxes as the acceptance criteria.
   - **Workability & ordering**: Sections with at least one unchecked `- [ ]` item are workable; sections with all items checked `- [x]` are skipped. Order sections by ascending section number (`1`, `2`, ...) since SPEC-0006 orders prerequisite/foundation tasks earlier (`## 1.` is the foundation / first group).
   - **Spec context**: Extract `Spec: SPEC-XXXX` from the `tasks.md` header and load co-located `spec.md` and `design.md` from the same directory.
   - **Branch derivation**: Because `tasks.md` has no `### Branch` or `### PR Convention` sections, do NOT skip task groups for lacking `### Branch` and do NOT suggest `sdd-enrich`. Derive the deterministic branch name from `Branch Conventions` in the active project memory file (`Prefix`, default `feature`, stripped of any trailing `/`; `Slug Max Length` or `Slug length`, default `50`): `{prefix}/{N}-{section-slug}` where `{section-slug}` is the kebab-case slug of `{Section Title}` truncated to the max slug length with trailing hyphens stripped (e.g., `feature/1-setup-and-configuration`).
   - **Tracker-only steps skipped**: Skip lifecycle label operations (Steps 5a, 9.2, 10.11, 11), assignee updates, and remote PR queries in Step 8a (use an empty sibling PR manifest).

5. **Dry-run gate**: If `--dry-run` is set, output a preview table and stop:

   ```
   ## Dry Run: sdd-work [SPEC-0003 | issue batch]

   Would create {N} worktrees with up to {max-agents} parallel agents.

   | # | Issue | Branch | Status |
   |---|-------|--------|--------|
   | 1 | #42 JWT Token Generation | feature/42-jwt-token-generation | Ready |
   | 2 | #43 Token Validation | feature/43-token-validation | Ready |
   | 3 | #44 Token Refresh | feature/44-token-refresh | Blocked (depends on #42) |
   | 4 | #47 Setup Auth Module | feature/47-setup-auth-module | Skipped (no ### Branch) |

   ### Skipped Issues
   - #45 Implement Auth Service (epic — skipped)
   - #47 Setup Auth Module (no ### Branch section — run `sdd-enrich`)

   No changes were made.
   ```

5a. **Apply `queued` labels** (Governing: SPEC-0015 REQ "Issue Lifecycle Labels"): For all workable issues that passed filtering, apply the `queued` label to indicate they are in the work queue. This provides visibility into the batch before agents start.

   **For GitHub:**
   ```bash
   gh issue edit {issue-number} --add-label "queued"
   ```
   **For Gitea / GitLab:** See `references/tracker-gitea.md` / `references/tracker-gitlab.md`.

6. **Verify git state**:
   - Run `git status` via `run_command` to check for uncommitted changes. If there are uncommitted changes, ask the user via `ask_question` (or plain text yes/no):
     - "You have uncommitted changes. Continue anyway, or commit first?"
     - Options: "Continue anyway" / "Stop so I can commit"
     - If the user says stop, halt and report.
   - Run `git fetch` when a git remote (e.g., `origin`) is configured; skip silently in local-only repositories with no remotes.

7. **Read worktree config from project memory file**: Follow the "Config Resolution" pattern in `{plugin-root}/references/shared-patterns.md` § "Config Resolution". Resolve the active project memory file (`AGENTS.md`, `GEMINI.md`, then `CLAUDE.md`) per `{plugin-root}/references/antigravity-runtime.md` § "Project Memory File", and read the `#### Worktrees` subsection from `### SDD Configuration`. Defaults: `Base Dir`=`.sdd/worktrees/`, `Max Agents`=3, `Auto Cleanup`=false, `PR Mode`="ready". CLI flags override config values.

7a. **Resolve parallelism limit** (Governing: SPEC-0015 REQ "Parallelism Limits", ADR-0017 Layer 1):

   Precedence: (1) `--max-agents N`, (2) active memory file `## SDD Configuration` key `max-parallel-agents` / `- **Max parallel agents**: N`, (3) default `4`. Never exceed the cap: start up to `max-parallel-agents` stories, queue excess in dependency order, and refill slots as workers reach `in-review`/`merged`. Report before dispatch:
   ```
   Starting {N} of {M} ready stories ({Q} queued, max-parallel-agents: {limit})
   ```

8. **Execution / parallel orchestration**: Coordinate up to the resolved limit (`{plugin-root}/references/shared-patterns.md` § "Multi-Agent Team Protocols"):
   - **`N == 1` (direct Executor path):** Run step 10 **directly in-session** (no worker subagent; avoids cold-start overhead). Post-PR Chain MUST still invoke `sdd-review`'s separate cold-context Stage 1 (`flash`) and Stage 2 Adversarial Bug Catcher subagents/processes — never inline self-review.
   - **`N >= 2`:** Spawn workers with `invoke_subagent` (`.sdd/worktrees/{branch-name}` or `Workspace: "share"`/`"branch"`), message via `send_message`, track via `manage_subagents` (or `run_workflow` for large independent batches).
   - Never invoke `swarm` unless `/swarm` was requested. Track queue/status with `update_steps` / `update_focus`.
   - If subagents are unavailable for `N >= 2`, fall back sequentially per `antigravity-runtime.md` § "Subagent & Sequential Fallback Hygiene" (read diffs via `--name-only` + excerpts; carry forward compact outcome summaries only).

8a. **Build sibling PR & worktree manifest** (Governing: SPEC-0015 REQ "Pre-Flight PR Awareness"):

   Per `references/parallel-coordination.md` § "Pre-Flight PR Awareness", reuse Step 3a's reads (`gh pr list --state open`, `gh issue list --label in-progress --json number,title,body`, `git worktree list`; run `gh pr diff {number} --name-only` per open PR; Gitea/GitLab: `references/tracker-*.md`). Check concurrent `in-progress` issues and linked worktrees without open PRs (body file lists, `### Serialization Constraint`, or `git -C {sibling-wt} diff --name-only`) for pre-PR overlap. Build the three-section manifest (**Files Currently Being Modified by Siblings**, **Shared Types Available**, **In-Progress Sibling PRs** incl. `in-progress (no PR yet)` and `foundation` PRs). Inject into workers (step 9.4) or hold directly in `N == 1`; update live via `send_message`.

9. **Create/reuse worktrees and assign work** (respecting deps and max-agents):

   **9.1: Reuse or create the worktree.** Always `git fetch origin` first (skip fetch and omit `origin/` in local-only repos).
   - **`N == 1` in-place linked worktree reuse:** If already inside an isolated clean linked worktree on a non-default branch:
     ```bash
     [ "$(git rev-parse --path-format=absolute --git-dir)" != "$(git rev-parse --path-format=absolute --git-common-dir)" ] \
       && [ "$(git branch --show-current)" != "{default-branch}" ] \
       && [ -z "$(git status --porcelain)" ] \
       && git fetch origin && git checkout -b {branch-name} origin/{default-branch}
     ```
     Reuse in place rather than nesting `.sdd/worktrees/{branch-name}`.
   - **Main checkout or `N >= 2`:** Explicitly base on `origin/{default-branch}` (using `Worktrees > Base Dir` if set, default `.sdd/worktrees/`):
     ```bash
     git fetch origin && git worktree add .sdd/worktrees/{branch-name} -b {branch-name} origin/{default-branch}
     ```

   **9.1a: Worktree collision (branch already exists).** If `git worktree add`/`checkout -b` fails because `{branch-name}` exists (interrupted prior run), do NOT park the issue to backlog or dispatch a raw subagent outside this skill — resume through this path to keep step 9.2 and PR-open labels:
   ```bash
   git rev-list --count main..{branch-name}
   git status --porcelain   # inside existing worktree, if present
   ```
   - **Ahead of `main` or dirty tree:** check out without `-b` (or reuse existing worktree) and instruct: *prior attempt interrupted; inspect `git log main..HEAD` and working tree, continue to completion (tests, PR), never restart from scratch.*
   - **Clean, zero commits ahead, or remote-only:** check out without `-b` as a fresh start (Step 8a already tracks sibling PRs).

   **9.2: Transition to `in-progress`** (Governing: SPEC-0015 REQ "Issue Lifecycle Labels"): When assigning an issue to a worker, update its lifecycle state:

   1. **Set assignee**: Honor `Worktrees > Assign Issues` (default `true`; if `false`, skip silently). Resolve viewer identity once per run (`gh api user --jq .login` on GitHub). Under a GitHub App installation token, `gh api user` returns `HTTP 403` (`Resource not accessible by integration`) — treat that `403`, a login matching `*[bot]` or `app/*`, or `is_bot == true` as a GitHub App / bot identity and **skip** `--add-assignee "@me"` cleanly with a brief one-line note instead of issuing a failing call. Otherwise:
      ```bash
      gh issue edit {issue-number} --add-assignee "@me"
      ```
      (Gitea / GitLab: see `references/tracker-gitea.md` / `references/tracker-gitlab.md`.)

   2. **Remove `queued`, apply `in-progress`**:
      ```bash
      gh issue edit {issue-number} --remove-label "queued" --add-label "in-progress"
      ```

   **9.3: Track the issue**: Add the issue (with branch name, worktree path, and status) to the lead's live tracking checklist via `update_steps` / `update_focus`.

   **9.4: Dispatch the worker** via `invoke_subagent` (or send a follow-up assignment to an idle worker via `send_message`) with all context needed to implement the issue. Record the worker's `conversationId` for live broadcasts and status messages.

10. **Worker implementation protocol**: Each worker receives: issue number/title/body, branch name, PR convention, resolved `spec.md`/`design.md`/ADRs (if any), `{constitution}` (if configured), protected paths (step 3b), Sibling PR Manifest (step 8a), worktree absolute path + lead `conversationId`, `--no-tests`, and PR mode (`draft`/`ready`).

    1. **Worktree paths only**: Perform all file operations using absolute paths inside the assigned worktree.
    1a. **Worktree and stash safety**: The stash stack is shared across all worktrees. Never use bare `git stash` or `git stash pop` (optional `PreToolUse` guardrail: `scripts/sdd-stash-guard.py`). Prefer a temporary WIP commit (`git -C {worktree-path} commit -m "WIP #{issue-number}"`) folded into the final commit; if stashing is unavoidable, use `git -C {worktree-path} stash push -u -m "sdd-{issue-number}-{short-tag}"` and restore via `git -C {worktree-path} stash apply <stash-sha>` (never `pop`).
    2. **Read acceptance criteria** from the issue body.
    2a. **Standing owner rules** (ADR-0037): Before parking or asking on ambiguous criteria, check `{constitution}`: (a) rule covering `work` that answers the exact question → apply it and record the citation line per `references/constitution.md` § "Citing a rule"; (b) question under `## Always ask the owner` → stop and ask; (c) no exact match → proceed normally and cite nothing.
    3. **Explore existing code** inside the worktree.
    3a. **qmd code pre-search** (ADR-0024, SPEC-0019): Before writing any new helper/type/struct/interface, hybrid-search `{repo}-code` (`limit: 6`, `minScore: 0.4`, per `references/qmd-helpers.md`). Read matches in full; if an existing implementation fits, import it and broadcast `TYPE_IMPORTED: #{issue} will import {TypeName} from {file-path}`. If qmd is unreachable, notify the lead via `send_message` and stop (do not fall back silently).
    3b. **Sibling coordination** (SPEC-0015, `shared-patterns.md` § "Worker Communication Protocol"): Before modifying any file, check the Sibling PR Manifest — if claimed by a sibling, send `CONFLICT_ALERT` and wait; if a needed type exists in "Shared Types Available", import it. Broadcast `FILE_CLAIM: #{issue} claiming {file-path}` before editing, `TYPE_CREATED: #{issue} created {TypeName} in {file-path}` after creating shared artifacts, and handle lead `AVAILABILITY` updates.
    4. **Implement changes** satisfying the acceptance criteria.
    5. **Governing comments** (ADR-0020): When spec context exists, add comments per `shared-patterns.md` § "Governing Comment Format" (`// Governing: ADR-XXXX (short description), SPEC-XXXX REQ "Requirement Name"`).
    6. **Run tests** (unless `--no-tests`). Max 2 fix attempts before reporting blocked.
    6a. **Disposable runtime resources**: If booting simulators/containers/DBs, follow `shared-patterns.md` § "Disposable Runtime Resources" (tag with issue number, stop rather than tear down, never touch untagged or sibling resources).
    7. **Assess PR size** (`git -C {worktree-path} diff --stat`). If comments-only or trivially small (<30 substantive lines), send `BUNDLE_REQUEST: #{issue} implementation is trivially small ({summary}). Requesting additional issues to bundle.` to the lead and wait before opening a PR (proceed small only if the lead confirms the queue is empty, noting why in the PR body).
    7a. **Validate protected paths** (SPEC-0015): Run `git -C {worktree-path} diff --name-only`. For any file under step 3b protected paths, revert it (`git -C {worktree-path} checkout -- {protected-file}`) and record the intended change under `### Deferred Design Doc Updates` in the PR body. Exceptions: inline governing comments (ADR-0020), and completed checkboxes (`- [ ]` → `- [x]`) in single-worker `tasks.md` fallback runs (SPEC-0006).
    8. **Commit**:
       ```bash
       git -C {worktree-path} add .
       git -C {worktree-path} commit -m "{descriptive message}\n\nImplements #{issue-number}\nGoverning: SPEC-XXXX"
       ```
       (In `tasks.md` fallback mode: `Implements tasks-{spec-name}-{N} (Section {N}: {Section Title}; tasks {N}.1, {N}.2)`.)
    9. **Push**: `git -C {worktree-path} push -u origin {branch-name}` (skip 9–11 and Post-PR Chain in local-only / `tasks.md` fallback mode; report branch, SHA, and worktree path).
    10. **Create PR** (regular by default; `--draft` if set): Include close keywords for all bundled issues, parent epic, and spec. If step 2a applied any owner rule, include `### Owner Rules Applied` with `Owner rule applied: Rule N — {title}` lines (omit if empty; ADR-0037). On **split-host** repos (`shared-patterns.md` § "PR Close Keywords" → "Split-Host"), write `Tracker: {tracker-owner}/{tracker-repo}#{issue-number}` instead of bare close keywords.
    11. **Transition to `in-review`** (for all bundled issues): `gh issue edit {issue-number} --remove-label "in-progress" --add-label "in-review"` (Gitea/GitLab: `references/tracker-*.md`).
    12. **Report outcome** to lead via `send_message` (PR URL + bundled issues, or failure details).

11. **Monitor, queue, and lifecycle transitions** (SPEC-0015):
    - Enforce `max-parallel-agents` cap at all times; refill freed slots from the ready queue.
    - When a PR merges, trigger a best-effort Tier 1 re-sync of `{repo}-code` (`references/qmd-helpers.md` § "Update Patterns"; warn on failure, never block), transition the issue `gh issue edit {issue-number} --remove-label "in-review" --add-label "merged"`, and re-check the deferred queue to unblock newly-satisfied issues.
    - Failed workers keep `in-progress` (never transition failed issues to `merged`).
    - On `BUNDLE_REQUEST`, assign additional unblocked queued issues to the same worktree if available, or tell the worker to open the small PR as-is.
    - Log queue status after each change: `Active: {N}/{limit}, Queued: {Q}, Completed: {C}, Failed: {F}, Blocked: {B}`.

11a. **Compute topological merge order** (Governing: SPEC-0015 REQ "Topological Merge Ordering"):

   After PRs reach `in-review`, follow `{plugin-root}/references/parallel-coordination.md` § "Topological Merge Ordering":
   1. Collect modified files per PR (`gh pr diff {number} --name-only`; GitLab/Gitea: `references/tracker-*.md`), build the overlap graph, and classify into **Tier 0 (isolated)**, **Tier 1 (foundation)**, and **Tier N (dependent)**.
   2. On any cycle, halt merging the cycle and ask the user which PR merges first.
   3. When PR B depends on PR A AND shares files, offer PR stacking (`Y/n`).
   4. Present the `### Merge Order` table (`Order | PR | Issue | Overlapping Files | Action`) and ask `Proceed with this merge order? (Y/n)`.
   5. After approval, merge Tier 0 first, auto-rebase remaining PRs (`git fetch origin main && git -C {worktree-path} rebase origin/main && git -C {worktree-path} push --force-with-lease`), re-invoke cold two-stage `sdd-review` on each rebased `new_head_sha` before merging (never merge unreviewed commits), preserve worktrees on rebase conflict, and transition merged issues to `merged`. (In multi-PR batches without `--no-chain`, run Post-PR Chain `sdd-review --no-merge` before presenting `### Merge Order`, or review in tier order.)

12. **Cleanup and report**:

   - **12.1 Finish subagents**: Terminate idle worker subagents via `manage_subagents` (`kill` or `kill_all`) once reports are captured.
   - **12.2 Worktree cleanup**: If `Worktrees > Auto Cleanup` is `true`, clean up completed issues' worktrees automatically; otherwise ask via `ask_question` (`"Yes, clean up"` / `"No, keep them"`). Follow `shared-patterns.md` § "Worktree Cleanup" (never delete failed issues' worktrees).
   - **12.3 Batch deferred design doc updates** (SPEC-0015): After sprint PRs merge, scan PR bodies for `### Deferred Design Doc Updates`. If any exist, open one batch PR (`docs/sprint-{N}-design-updates` or `docs/design-updates-{date}`, label `documentation`) applying them; otherwise skip.
   - **12.4 Final report.**

   ```text
   ## Work Complete: [SPEC-0003 | issue batch]

   Implemented {N} of {M} issues using {agent-count} parallel subagents.

   ### Results

   | Issue | Branch | PR | Status |
   |-------|--------|----|--------|
   | #42 JWT Token Generation | feature/42-jwt-token-generation | #101 | in-review |
   | #44 Token Refresh | feature/44-token-refresh | — | Failed (in-progress) |
   | #45 Session Revocation | — | — | Blocked by #44 |

   ### Failed / Blocked Issues
   - **#44**: {error and preserved worktree path}
   - **#45**: Blocked by #44 (currently: in-progress)

   ### Worktrees
   - Cleaned up: {C} | Preserved (failed): {F}

   ### Next Steps
   - Run `sdd-review` for spec-aware PR review and merge, then `sdd-check` / `sdd-audit`
   ```

## Why Explicit Worktrees

- Deterministic branch names matching `### Branch` conventions from issue bodies, with collision recovery (step 9.1a) and cleanup control.
- On `N >= 2`, the lead stays in the main checkout while workers operate inside `.sdd/worktrees/{branch-name}` (or `Workspace: "share"`/`"branch"` per `antigravity-runtime.md` § "Worktrees"). On `N == 1`, an already-isolated clean linked worktree is reused in place to avoid nested installs.

## Error Handling

| Condition | Behavior |
|-----------|----------|
| Worker fails or tests fail after 2 retries | Retain `in-progress`, preserve worktree, report actionable error, continue queue |
| Subagent orchestration unavailable | Fall back sequentially (`antigravity-runtime.md` § "Subagent & Sequential Fallback Hygiene") |
| No workable issues found | Suggest `sdd-plan` (no issues) or `sdd-enrich` (missing `### Branch`) |
| Uncommitted changes in main tree | Ask user to continue or stop and commit |
| `git worktree add` fails (branch exists) | Resolve per step 9.1a — never park to backlog over a collision |
| Push or PR creation fails | Preserve worktree and report error |
| Label/assignee API fails | Log warning and continue — never block implementation |
| Dependency not found / cycle | Missing → treat unblocked with warning; cycle → halt cycle and report edges |
| Sibling PR manifest / diff query fails | Omit failing PR or proceed with live broadcasts only |
| Rebase conflict / merge-order cycle | Preserve worktree and ask user to resolve |
| Protected file edited by worker | Revert and record in `### Deferred Design Doc Updates` (batch PR after merges) |

## Rules

- A spec is NOT required; when invoked with no arguments, propose a backlog batch via `ask_question` and wait for approval before starting work.
- Read `spec.md` and `design.md` only when a spec is provided or referenced by the selected issues.
- Prefer connected Antigravity MCP tools for the tracker when available, falling back to `gh` / `glab` / `tea` via `run_command` — never assume specific MCP servers are installed.
- Follow `shared-patterns.md` § "Config Resolution" for the active project memory file (`AGENTS.md` → `GEMINI.md` → `CLAUDE.md`) and reuse `<user_rules>` root config when `--module` is unset.
- Resolve the constitution once in step 0a (`shared-patterns.md` § "Constitution Resolution"), pass it to every worker, and consult it before stopping on ambiguous scope (step 10.2a). Never override `## Always ask the owner` or apply a rule whose `Applies to` excludes `work`. Cite applied rules as `Owner rule applied: Rule N — {title}` in `### Owner Rules Applied` (omit if none applied). Silent no-op when no constitution exists (ADR-0037).
- Extract branch names from `### Branch` sections — never invent them. Exceptions: `tasks.md` fallback (`{prefix}/{N}-{section-slug}`, ADR-0007/SPEC-0006) and explicitly targeted issue numbers (spec-less or spec/epic-linked) when `Branch Conventions > Enabled` is `true` (derive `{prefix}/{N}-{slug}` and append missing sections inline, preserving any epic/spec ref; preview only under `--dry-run`). Skip epics; in spec-scoped/unfiltered backlog scans, skip issues missing `### Branch` and suggest `sdd-enrich` (`SPEC-XXXX`, `#N`, or `--backlog`).
- Enforce dependency readiness: check `Depends on #NNN`, `Blocked by #NNN`, `blocks:`, and native Gitea/GitLab links. Treat dependencies as satisfied when labeled `merged` OR `CLOSED` (`stateReason == "COMPLETED"` or linked merged PR), opportunistically transitioning stale `in-review` → `merged`. Otherwise defer and report blocker/state; halt dependency cycles.
- Enforce `max-parallel-agents` (CLI `--max-agents` → memory file → default `4`). Queue excess stories and report `Starting N of M ready stories (Q queued, max-parallel-agents: limit)` before dispatch and `Active: {N}/{limit}, Queued: {Q}, Completed: {C}, Failed: {F}, Blocked: {B}` on updates.
- Batched pre-flight & lazy labels: run one pre-flight read (`gh label list`, `gh pr list --state open`, `gh issue list --label in-progress`, `git worktree list`, plus `gh issue view` for explicit targets) and create only missing lifecycle labels (`queued`, `in-progress`, `in-review`, `merged`); never run unconditional `--force`. Remove outgoing label before applying incoming. Skip `--add-assignee "@me"` when `Worktrees > Assign Issues` is `false`, `gh api user` returns `HTTP 403` (GitHub App installation token), or viewer login matches `*[bot]` / `app/*` (`is_bot == true`). Label/assignee errors never block work.
- Build the Sibling PR & worktree manifest (including pre-PR `in-progress` issues and linked worktrees) before editing/dispatch; coordinate live via `send_message` (`FILE_CLAIM`, `TYPE_CREATED`, `TYPE_IMPORTED`, `AVAILABILITY`, `CONFLICT_ALERT`). Run qmd code pre-search (`{repo}-code`, `minScore: 0.4`, ADR-0024 fail-loud) before writing new shared helpers/types.
- Resolve `.sdd/issues/` and `.sdd/loop/` against `{sdd-root}` (`$(git rev-parse --path-format=absolute --git-common-dir)/..`, fallback `--show-toplevel`) so linked worktrees share Tier 4 cache (5-min dedup, warn-and-fallback) and telemetry; trigger best-effort Tier 1 `{repo}-code` update on PR merge (ADR-0026, SPEC-0019).
- For `N == 1`, execute directly in-session without spawning a worker subagent (keep clean-context read-only review subagents in `sdd-review`); reserve `invoke_subagent` / `run_workflow` for `N >= 2`. In `N == 1` inside an already-isolated clean linked worktree on a non-default branch, checkout `-b {branch-name} origin/{default-branch}` in place instead of nesting `.sdd/worktrees/`; whenever `git worktree add` is used, fetch first and pass `origin/{default-branch}` (omit `origin/` only in local-only repos).
- Workers operate strictly inside their assigned worktree using absolute paths; never use bare `git stash` or `git stash pop` (use a WIP commit or tagged `stash push -u -m` + `stash apply <sha>`). Lead stays in the main checkout on `N >= 2`.
- Resolve worktree collisions per step 9.1a (resume local branches with progress through `sdd-work` keeping commits and label lifecycle; never park to backlog over a collision alone).
- Protect `{spec-dir}`, `{adr-dir}`, `{constitution-path}`, root `AGENTS.md`, `GEMINI.md`, `CLAUDE.md`, and `.claude-plugin-design.json`: run `git diff --name-only` before staging, revert protected edits, and record them in `### Deferred Design Doc Updates` (batch PR after merges). Inline governing comments (ADR-0020) and single-worker `tasks.md` checkboxes are allowed.
- Open regular (non-draft) PRs by default (`--draft` for drafts). On split-host setups, write `Tracker: {tracker-owner}/{tracker-repo}#{issue-number}` instead of bare close keywords. Skip push/PR/labels in local-only or `tasks.md` fallback mode.
- Assess PR size before opening (<30 substantive lines or comments-only → send `BUNDLE_REQUEST` to lead; proceed small only when queue is empty and note why).
- Run `--dry-run` with zero side effects (no worktrees, branches, PRs, or labels). Preserve worktrees for failed issues (max 2 test-fix attempts per worker).
- Compute topological merge order (`references/parallel-coordination.md`) after PRs reach `in-review` (using `sdd-review --no-merge` beforehand when chaining): merge Tier 0 first, detect cycles, offer PR stacking, ask approval before merging, auto-rebase remaining PRs, and re-run cold two-stage `sdd-review` on any rebased `new_head_sha` before merging.
- Do NOT invoke `swarm` unless the user explicitly requested `/swarm`. If subagents are unavailable, fall back sequentially following `antigravity-runtime.md` § "Subagent & Sequential Fallback Hygiene".
- Post-PR chain runs unconditionally (incl. `N == 1`) unless `--no-chain` or `--dry-run` is set (ADR-0030, ADR-0039): cold two-stage `sdd-review` (never inline self-review), prior-tick `"blocked-ci"`/`"interrupted"` drain before `Backlog-Empty Stop` under `--loop`, single-lead `work.lock`/`work.budget.json` ownership, and `sdd-respond` skipped on `"errored"`, `"needs-human"`, and `"interrupted"`. Details: `references/loop-mode-work.md`.

## Post-PR Chain

<!-- Governing: ADR-0030 (Post-PR Chain Pattern in sdd-work), ADR-0010, ADR-0039 (Two-Stage Cold-Context Review Pipeline), ADR-0024 (qmd as Hard Dependency), SPEC-0020 REQ "Post-PR Chain Invocation", SPEC-0020 REQ "Chain Outcome Telemetry", SPEC-0020 REQ "Bounded Review Pipeline Preservation per Loop Iteration" -->

Applies to single-shot (incl. `N == 1`) and `--loop` runs. Record each newly opened PR's initial HEAD SHA as `head_sha_at_iteration_start` *before* chain commits.

1. **`--no-chain` / `--dry-run`**: Skip new-PR chains and prior-tick drains. Single-shot/`--loop` `--dry-run` exits at Step 5 with zero `.sdd/loop/` writes; `--no-chain` records `chain_invoked: false`, omits top-level/per-PR `review_outcome` and `respond_*` (carried-forward PRs keep 6 ADR-0039 fields), and lists pending `"blocked-ci"`/`"interrupted"` PRs in the final report.
2. **Prior-tick drain (`--loop`)**: Unless `--no-chain`/`--dry-run`, drain open prior-tick PRs whose latest `tracked_prs[].review_outcome` is `"blocked-ci"` or `"interrupted"` before `Backlog-Empty Stop`.
3. **Cold two-stage `sdd-review`**: Never inline self-review (incl. `N == 1`); invoke separate cold Stage 1 (`flash`) + Stage 2 subagents/processes (waiting up to `CI Wait Minutes`; pass `--no-merge` when Step 11a orders multi-PR merges). Treat `COMMENTED` headers (`## SDD Review Verdict: APPROVE` / `REQUEST_CHANGES`) like native states. Under `--loop`, `sdd-work` lead owns `work.lock`/`work.budget.json` (no `review.budget.json`); when `max_dollars > 0`, reserve `available_dollars / M` (`spent_dollars = dollars_estimate ?? 0.0`), pass `--max-budget-usd <round_budget_usd>` (`min(effective_max_round_usd, remaining_share_usd)`, default `5.00`), fold `claude -p` / conservative `round_budget_usd` deltas, and drain siblings on `"interrupted"` before report/unlock (`max_dollars == 0` skips share reservation and passes `effective_max_round_usd` only if `> 0`).
4. **Branch on outcome**:
   - `"approve"` / `"changes-requested"` → clean: `respond_invoked: false`, `respond_invocation_status: "skipped"`. Conflicted/unresolved: max `1` post-review `sdd-respond` rebase/conflict push per PR per tick (pre-check `--loop` ceilings → `"interrupted"` if blocked), and **always** re-invoke `sdd-review` on `new_head_sha` in the same tick (never merge unreviewed).
   - `"blocked-ci"` → pending timeout: skip `sdd-respond` (`false`, `"skipped"`), stay open `in-review`. Initial red CI eligible per persisted `work.history.jsonl` predicate (`references/loop-mode-work.md` § "Post-PR Chain"): max `1` CI-fix pass + `1` `sdd-review` if green within `CI Wait Minutes` (else stay `"blocked-ci"`, `respond_invoked: true`, actual non-`"skipped"` status; label `needs-human-follow-up` if red). Non-eligible red CI: ensure `needs-human-follow-up`, skip `sdd-respond`, record `"needs-human"`, `false`, `"skipped"`.
   - `"needs-human"` → ensure `needs-human-follow-up`, **skip `sdd-respond`** (no unreviewed push after Stage 2 halt), `false`, `"skipped"`.
   - `"interrupted"` → skip `sdd-respond`, `false`, `"skipped"`, leave open `in-review` for next-tick drain (or bounded `k > 1` solo retry).
   - `"errored"` → ensure `chain-failed-pre-autofix`, **skip `sdd-respond`**, `false`, omit `respond_invocation_status`.
5. **Telemetry**: Pipe complete JSON (`mode: "loop"` or `"single-shot"`) to `python3 {plugin-root}/scripts/sdd-telemetry.py append --skill work --record-json -` (writes `{sdd-root}/.sdd/loop/work.history.jsonl`): 6 ADR-0039 per-PR fields in `tracked_prs[]`, multi-PR worst-outcome rollup, and zero-PR-entered-chain omission. Full schema/predicate: `references/loop-mode-work.md § "Post-PR Chain"` and `references/loop-telemetry.md`.

## Loop Mode (autonomous)

<!-- Governing: ADR-0028 (/loop Autonomous Mode for sdd-work and sdd-review), SPEC-0020 -->

On-demand autonomous loop support paired with Antigravity's `schedule` tool.

- **When `--loop`, `--resume`, `--status`, or `--cancel` is passed**: Read `{plugin-root}/references/loop-mode-work.md` (along with `{plugin-root}/references/loop-primitives.md` and `{plugin-root}/references/loop-telemetry.md`) before executing. That reference defines the full CLI surface (`--max-iterations`, `--max-prs`, `--max-minutes`, `--max-dollars`, `--lock`, `--resume`, `--budget-file`, `--no-chain`), per-tick flow, stop conditions, gates (including constitution pre-emption on Ambiguous Criteria and multi-budget batching), concurrency invariants, final report, resume reconciliation, and Loop Mode Rules.
- **Without those flags**: Read only `references/loop-mode-work.md § "Post-PR Chain"` and `references/loop-telemetry.md` during Post-PR Chain execution (skipping all other loop sections); create no `.sdd/loop/` lock or budget files (and zero files on `--dry-run`).
