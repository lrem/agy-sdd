---
name: sdd-work
description: Pick up tracker issues and implement them in parallel using git worktrees and worker subagents, opening PRs with automatic post-PR review and fix chaining, or running autonomous --loop backlog execution with --resume crash recovery. Use when the user asks to work on issues, implement a spec, start coding from the backlog, dispatch parallel agents against planned issues, open a PR and automatically chain review/fix steps, grind through the backlog autonomously, or resume an interrupted loop with --resume (unless it is a PR review loop). Do NOT use for questions explaining how sdd-work, its flags, or its output work.
---

<!-- Governing: ADR-0017 (Parallel Agent Coordination), ADR-0020 (Governing Comments), SPEC-0015 REQ "Issue Lifecycle Labels", SPEC-0015 REQ "Pre-Flight PR Awareness", SPEC-0015 REQ "Topological Merge Ordering", SPEC-0015 REQ "Design Document Isolation" -->
<!-- Governing: ADR-0015 (Markdown-Native Configuration), SPEC-0014 REQ "Config Resolution Pattern" -->
<!-- Governing: ADR-0007 (tasks.md Fallback), SPEC-0006 (Tasks.md Fallback for Trackerless Projects) -->

# Work on Issues

> **Antigravity Runtime.** Resolve `{plugin-root}` as two directories up from this `SKILL.md` (`{plugin-root}/skills/sdd-work/SKILL.md`). Tool conventions, project memory resolution (`AGENTS.md`, `GEMINI.md`, then `CLAUDE.md`), and subagent/worktree rules live in `{plugin-root}/references/antigravity-runtime.md`. Citations of the form `shared-patterns.md § "Section"` refer to a single `##` heading in `{plugin-root}/references/shared-patterns.md` — read only that section, not the entire file. Extract targets and flags directly from the user's request.

You are picking up tracker issues and implementing them in parallel using git worktrees. Each issue gets its own worktree and worker subagent.

<!-- Governing: ADR-0028 (/loop Autonomous Mode), SPEC-0020 REQ "Lockfile Schema and Acquisition", SPEC-0020 REQ "Budget Schema and Persistence", SPEC-0020 REQ "Telemetry Schema", SPEC-0020 REQ "Resume Contract", SPEC-0020 REQ "Resume Contract Reconciliation" -->

> **Loop Mode (opt-in).** Load `{plugin-root}/references/loop-mode-work.md` (plus `loop-primitives.md` and `loop-telemetry.md`) **only** when `--loop`, `--resume`, `--status`, or `--cancel` is passed. Without those flags, do not load them and create no `.sdd/loop/` lock or budget files.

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

   **1a. Backlog proposal (no arguments):** After discovering workable issues in step 4, analyze the backlog with a bias toward **unblocking work and feature development**:
   - Prefer issues that are blocking other issues over isolated work.
   - Prefer feature/enhancement issues over maintenance or chore issues when all else is equal.
   - Prefer issues with no dependencies (immediately startable) over blocked ones.
   - Group by epic or project when available to cluster related work.
   - Select up to `--max-agents` issues (default 4) as the proposed batch.

   Present the proposed batch to the user using `ask_question` (or plain text yes/no):
   > "Here are the issues I'd like to work on. Approve or adjust before I start."

   Show a table:
   ```
   | # | Issue | Project/Epic | Rationale |
   |---|-------|-------------|-----------|
   | 1 | #42 JWT Token Generation | Auth Module | Unblocks #43 and #44 |
   | 2 | #47 Setup DB Schema | Core | No dependencies, foundational |
   | 3 | #51 User Registration API | Auth Module | High priority feature |
   ```

   Options: "Approve this batch" / "Let me pick manually" (if chosen, present full backlog and ask for issue numbers).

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

3a. **Ensure lifecycle labels exist** (Governing: SPEC-0015 REQ "Issue Lifecycle Labels"):

   Create the lifecycle labels using the try-then-create pattern (see `{plugin-root}/references/shared-patterns.md` § "Try-Then-Create Label Pattern") — attempt to use each label, and only create it if it doesn't exist. This avoids failures on repeated runs.

   | Label | Color | Meaning |
   |-------|-------|---------|
   | `queued` | `#CCCCCC` | Issue is in the work queue, not yet started |
   | `in-progress` | `#FBCA04` | An agent is actively working on this issue |
   | `in-review` | `#0E8A16` | A PR has been created and is awaiting review |
   | `merged` | `#6E40C9` | The PR has been merged |

   **For GitHub:**
   ```bash
   gh label create "queued" --color "CCCCCC" --description "Issue is queued for work" --force
   gh label create "in-progress" --color "FBCA04" --description "Agent is actively working" --force
   gh label create "in-review" --color "0E8A16" --description "PR created, awaiting review" --force
   gh label create "merged" --color "6E40C9" --description "PR has been merged" --force
   ```

   **For Gitea / GitLab:** Load `{plugin-root}/references/tracker-gitea.md` or `{plugin-root}/references/tracker-gitlab.md` (GitLab requires creating missing labels before first apply so default colors land).

   **For `tasks.md` fallback:** Skip label creation (labels are not applicable to file-based tracking).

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

   Before discovering workable issues (Step 4), sync the `{repo}-issues` qmd collection from the tracker so the lead and all workers see current issue state. This also feeds the Sibling PR Manifest (Step 8a) with fresh data. Subject to the 5-min dedup window per `{plugin-root}/references/tracker-sync.md` § "Cursor Management".

   1. Read `.sdd/issues/_meta.json` with `read_file`. If `last_sync` is within the last 5 minutes, skip the sync silently.
   2. Otherwise, invoke per-tracker fetch+normalize per `{plugin-root}/references/tracker-sync.md`. Print: "Syncing N issues from {tracker}…".
   3. On sync failure, surface a one-line warning per `tracker-sync.md` § "Failure Modes and Degradation" and proceed with live tracker queries (the pre-v5 path) for this run. Do NOT block; work dispatch is the user's primary intent.

4. **Discover workable issues**: Search the tracker for open issues via `run_command` (or connected MCP tools):
   - If a **spec** was provided: find all open issues referencing that spec.
   - If **issue numbers** were provided: fetch those specific issues.
   - If **no arguments** were provided: fetch all open, non-epic issues across the tracker (or the configured project/milestone scope in the project memory file's `Projects` section if present).

   **Filtering rules:**
   - **Skip epics**: Issues labeled `epic` or titled "Implement ..." are grouping issues, not implementation work.
   - **Skip issues without `### Branch` sections**: These lack branch naming conventions. If any are found, suggest `sdd-enrich` to add them and report which issues were skipped.
   - **Extract branch names**: Parse the `### Branch` section from each issue body to get the deterministic branch name (e.g., `feature/42-jwt-token-generation`).
   - **Extract PR conventions**: Parse the `### PR Convention` section for close keywords and epic references.
   - **Detect dependency ordering**: Respect issue dependencies when queuing. For **Gitea** / **GitLab** native dependency APIs, see `references/tracker-gitea.md` / `references/tracker-gitlab.md`. (Governing: SPEC-0011 REQ "Gitea Native Dependencies")

   - **Enforce dependency readiness** (Governing: SPEC-0015 REQ "Issue Lifecycle Labels"): Before marking any issue as ready to work, check its dependencies:
     1. Parse the issue body for dependency references: `Depends on #NNN`, `Blocked by #NNN`, `blocks:` syntax, or any `#NNN` reference in a dependencies section.
     2. For each dependency, query the tracker for that issue's labels.
     3. If **any** dependency does NOT have the `merged` label, the issue is **blocked** and MUST NOT be started.
     4. Report blocked issues clearly:
        ```
        Issue #274 is blocked by #273 (currently: in-progress)
        ```
     5. Place blocked issues in a **deferred queue**. When a dependency reaches `merged` state (detected during monitoring in step 11), automatically move newly-unblocked issues to the ready queue.
     6. For Gitea and GitLab trackers, also check native dependencies via the API in addition to body parsing.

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

   Determine the maximum number of concurrent workers using this precedence order (highest to lowest):
   1. `--max-agents N` CLI flag (if provided)
   2. Active project memory file `## SDD Configuration` section, key `max-parallel-agents` (if present)
   3. Default: **4**

   **Reading from project memory file:** Scan the active memory file (`AGENTS.md`, `GEMINI.md`, or `CLAUDE.md`) for a `## SDD Configuration` section. Look for a line matching `- **Max parallel agents**: N` or `max-parallel-agents: N`. Parse the integer value. Example:
   ```markdown
   ## SDD Configuration

   - **Max parallel agents**: 2
   - **Hotspot threshold**: 40%
   ```

   **Enforce the cap:** The resolved limit MUST NOT be exceeded. When more stories are ready for parallel execution than the limit allows:
   - Start up to `max-parallel-agents` stories immediately
   - Queue excess stories in dependency-respecting order
   - As active workers complete (transition to `in-review` or `merged`), start the next queued story

   **Report before starting:** Before spawning any subagents, report the parallelism plan to the user:
   ```
   Starting {N} of {M} ready stories ({Q} queued, max-parallel-agents: {limit})
   ```
   Example: "Starting 4 of 8 ready stories (4 queued, max-parallel-agents: 4)"

8. **Prepare parallel orchestration**: Coordinate up to the resolved parallelism limit (from step 7a) using Antigravity's native subagent tools (following `{plugin-root}/references/shared-patterns.md` § "Multi-Agent Team Protocols"):
   - For small/dynamic queues (with live `FILE_CLAIM`, `TYPE_CREATED`, `BUNDLE_REQUEST`, and dependency unblocking), spawn worker subagents with `invoke_subagent` (using `.sdd/worktrees/{branch-name}` — or `Workspace: "share"` / `"branch"` when isolated copies suit the repo), communicate via `send_message` by `conversationId`, and track lifecycle via `manage_subagents`.
   - For large batches of independent issues with no inter-worker coupling, you may fan out using `run_workflow`.
   - Do **not** invoke `swarm` unless the user explicitly requested `/swarm`.
   - Maintain the ordered queue and live phase status in the lead session with `update_steps` / `update_focus`.

   If subagent spawning fails or is unavailable, fall back to single-agent sequential mode: work through each issue one at a time in the main session using `git worktree add` for each.

   **Context hygiene in sequential mode** (per `{plugin-root}/references/antigravity-runtime.md` § "Subagent & Sequential Fallback Hygiene"): everything read in the lead session is resent on every later turn, and a multi-issue epic worked in one continuous session compounds fast. If subagents are available, dispatch each issue's implementation (and any post-PR diff verification) to a subagent that reports back a compact outcome — PR URL, verdict, few-line summary — never raw diffs or full file dumps. Without subagents, read diffs via `--name-only` + targeted excerpts, and after each issue carry forward only its outcome summary.

8a. **Build sibling PR manifest** (Governing: SPEC-0015 REQ "Pre-Flight PR Awareness"):

   Follow `{plugin-root}/references/parallel-coordination.md` § "Pre-Flight PR Awareness" (GitHub: `gh pr list --search "SPEC-XXXX" --json number,title,headRefName,body,url,labels --limit 50` and `gh pr diff {number} --name-only`; Gitea/GitLab: see `references/tracker-gitea.md` / `references/tracker-gitlab.md`). Assemble the three-section manifest (**Files Currently Being Modified by Siblings**, **Shared Types Available**, **In-Progress Sibling PRs**) including `foundation` PRs and unmerged PRs from prior runs. Inject into each worker in step 9.4 and keep current via `send_message` broadcasts (`shared-patterns.md` § "Worker Communication Protocol").

9. **Create worktrees and assign work**: For each workable issue (respecting dependency order and max-agents concurrency):

   **9.1: Create the worktree.**
   ```bash
   git worktree add .sdd/worktrees/{branch-name} -b {branch-name}
   ```
   Use the base directory from the project memory file's `Worktrees > Base Dir` if set, otherwise `.sdd/worktrees/`.

   **9.1a: Resolve a worktree collision (branch already exists).** If the `git worktree add` above fails because `{branch-name}` exists — the usual mark of a prior invocation that was interrupted after starting work but before opening its PR — do NOT park the issue to backlog and do not dispatch a raw subagent outside this skill: the resume must go through this same path so it keeps the label lifecycle handling below (step 9.2) and on PR open. Decide from the branch's state:

   ```bash
   git rev-list --count main..{branch-name}
   git status --porcelain   # inside the existing worktree, if one is present
   ```

   - **Real progress** — the branch is ahead of `main`, or the worktree holds uncommitted changes: **resume it.** Check out the existing branch into the worktree (`git worktree add .sdd/worktrees/{branch-name} {branch-name}`, no `-b`; if the worktree is already present, reuse it as-is). Dispatch the worker exactly as in a fresh run, with one addition in the prompt: *a prior attempt on this issue was interrupted; the worktree holds its progress — inspect `git log main..HEAD` and the working tree, then continue the existing work to completion (tests, PR), never restarting from scratch.* The issue's label lifecycle then runs unchanged: `in-progress` now, `in-review` when the worker opens the PR.
   - **No progress** — zero commits ahead of `main` and a clean tree: reuse the branch as an empty start (check it out without `-b` and proceed as a fresh run).
   - **Branch exists remotely** (pushed by a sibling machine): check it out without `-b`, as above, and proceed as a fresh run — the lead's Sibling PR Manifest (step 8a) already covers in-flight sibling PRs.

   **9.2: Transition to `in-progress`** (Governing: SPEC-0015 REQ "Issue Lifecycle Labels"): When assigning an issue to a worker, update its lifecycle state:

   1. **Set assignee**: Assign the current user (or a worker identifier) to the issue.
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
    1a. **Worktree and stash safety**: The stash stack is shared across all worktrees. Never use bare `git stash` or `git stash pop`. Prefer a temporary WIP commit (`git -C {worktree-path} commit -m "WIP #{issue-number}"`) folded into the final commit; if stashing is unavoidable, use `git -C {worktree-path} stash push -u -m "sdd-{issue-number}-{short-tag}"` and restore via `git -C {worktree-path} stash apply <stash-sha>` (never `pop`).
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
   5. After approval, merge Tier 0 first, auto-rebase remaining PRs (`git fetch origin main && git -C {worktree-path} rebase origin/main && git -C {worktree-path} push --force-with-lease`), preserve worktrees on rebase conflict, and transition merged issues to `merged`.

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

## Why Explicit `git worktree add`

- Deterministic branch names matching `### Branch` conventions from issue bodies.
- The lead agent stays in the main working tree to coordinate, track the Sibling PR Manifest, and manage merges while workers operate strictly inside `.sdd/worktrees/{branch-name}`.
- Full control over branch creation, collision recovery (step 9.1a), and cleanup. (When spawning workers for tasks that do not require checking out a pre-existing deterministic branch, `invoke_subagent` with `Workspace: "share"` or `"branch"` is also supported per `{plugin-root}/references/antigravity-runtime.md` § "Worktrees".)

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
- Extract branch names from `### Branch` sections — never invent them (except `tasks.md` fallback per ADR-0007/SPEC-0006: `{prefix}/{N}-{section-slug}`). Skip epics and issues missing `### Branch` (suggest `sdd-enrich`).
- Enforce dependency readiness: check `Depends on #NNN`, `Blocked by #NNN`, `blocks:`, and native Gitea/GitLab links. Refuse to start issues whose dependencies lack `merged`; defer them and report the blocker and state. Detect circular dependencies and refuse to start the cycle.
- Enforce `max-parallel-agents` (CLI `--max-agents` → memory file → default `4`). Queue excess stories and report `Starting N of M ready stories (Q queued, max-parallel-agents: limit)` before dispatch and `Active: {N}/{limit}, Queued: {Q}, Completed: {C}, Failed: {F}, Blocked: {B}` on updates.
- Lifecycle labels (`queued`, `in-progress`, `in-review`, `merged`) are best-effort: ensure they exist (try-then-create; GitLab create-first), remove the outgoing label before applying the incoming one, and set assignee on pickup. Label/assignee errors never block implementation.
- Build and inject the Sibling PR Manifest before dispatching workers; coordinate live via `send_message` (`FILE_CLAIM`, `TYPE_CREATED`, `TYPE_IMPORTED`, `AVAILABILITY`, `CONFLICT_ALERT`). Workers MUST check the manifest and run qmd code pre-search (`{repo}-code`, `minScore: 0.4`, ADR-0024 fail-loud) before writing new shared helpers/types.
- Trigger Tier 4 issues sync on entry (5-min dedup, warn-and-fallback on failure) and Tier 1 `{repo}-code` update on PR merge (best-effort) (ADR-0026, SPEC-0019).
- Workers operate strictly inside their assigned worktree using absolute paths; never use bare `git stash` or `git stash pop` (use a WIP commit or tagged `stash push -u -m` + `stash apply <sha>`). Lead stays in the main checkout.
- Resolve worktree collisions per step 9.1a (resume local branches with progress through `sdd-work` keeping commits and label lifecycle; never park to backlog over a collision alone).
- Protect `{spec-dir}`, `{adr-dir}`, `{constitution-path}`, root `AGENTS.md`, `GEMINI.md`, `CLAUDE.md`, and `.claude-plugin-design.json`: run `git diff --name-only` before staging, revert protected edits, and record them in `### Deferred Design Doc Updates` (batch PR after merges). Inline governing comments (ADR-0020) and single-worker `tasks.md` checkboxes are allowed.
- Open regular (non-draft) PRs by default (`--draft` for drafts). On split-host setups, write `Tracker: {tracker-owner}/{tracker-repo}#{issue-number}` instead of bare close keywords. Skip push/PR/labels in local-only or `tasks.md` fallback mode.
- Assess PR size before opening (<30 substantive lines or comments-only → send `BUNDLE_REQUEST` to lead; proceed small only when queue is empty and note why).
- Run `--dry-run` with zero side effects (no worktrees, branches, PRs, or labels). Preserve worktrees for failed issues (max 2 test-fix attempts per worker).
- Compute topological merge order (`references/parallel-coordination.md`) after PRs reach `in-review`: merge Tier 0 first, detect cycles, offer PR stacking when dependent PRs share files, ask approval before merging, and auto-rebase remaining PRs after each merge.
- Do NOT invoke `swarm` unless the user explicitly requested `/swarm`. If subagents are unavailable, fall back sequentially following `antigravity-runtime.md` § "Subagent & Sequential Fallback Hygiene".
- Post-PR chain runs unconditionally in both non-loop and `--loop` mode unless `--no-chain` or `--dry-run` is set (ADR-0030, ADR-0010: exactly one `sdd-review` round per PR; `errored` applies `chain-failed-pre-autofix` and skips `sdd-respond`; `needs-human` applies `needs-human-follow-up` and proceeds).

## Post-PR Chain

<!-- Governing: ADR-0030 (Post-PR Chain Pattern in sdd-work), ADR-0010 (bounded one-round invariant), ADR-0024 (qmd as Hard Dependency), SPEC-0020 REQ "Post-PR Chain Invocation", SPEC-0020 REQ "Chain Outcome Telemetry" -->

Applies to **both** standard single-shot and `--loop` invocations of `sdd-work`. For each PR opened:

1. **`--no-chain` or `--dry-run`**: Skip both stages; record `chain_invoked: false` in `history.jsonl` and omit `review_outcome`, `respond_invoked`, and `respond_invocation_status`.
2. **Invoke `sdd-review`** on PR #{N} (one bounded architectural round per ADR-0010). Branch on outcome:
   - `"approve"` or `"changes-requested"` (resolved in round) → proceed to step 3.
   - `"needs-human"` → apply `needs-human-follow-up` label to PR #{N}; proceed to step 3.
   - `"errored"` (e.g., qmd unreachable) → apply `chain-failed-pre-autofix` label to PR #{N}; **skip** step 3; record `respond_invoked: false` and omit `respond_invocation_status`.
3. **Run `sdd-respond` / inline CI-fix loop** on PR #{N}: if CI is green with no conflicts or unresolved comments, record `respond_invoked: false`, `respond_invocation_status: "skipped"`. Otherwise fix failing checks/conflicts/comments inside the existing worktree (bounded, never spin on `sleep`; record `"accepted"`, `"completed"`, or `"errored"`).
4. **Telemetry**: Record `chain_invoked`, `review_outcome`, `respond_invoked`, and `respond_invocation_status` in `.sdd/loop/work.history.jsonl` (single-line in non-loop mode). Full failure-mode table, concurrency, and cost-accounting details live in `{plugin-root}/references/loop-mode-work.md` § "Post-PR Chain".

## Loop Mode (autonomous)

<!-- Governing: ADR-0028 (/loop Autonomous Mode for sdd-work and sdd-review), SPEC-0020 -->

On-demand autonomous loop support paired with Antigravity's `schedule` tool.

- **When `--loop`, `--resume`, `--status`, or `--cancel` is passed**: Read `{plugin-root}/references/loop-mode-work.md` (along with `{plugin-root}/references/loop-primitives.md` and `{plugin-root}/references/loop-telemetry.md`) before executing. That reference defines the full CLI surface (`--max-iterations`, `--max-prs`, `--max-minutes`, `--max-dollars`, `--lock`, `--resume`, `--budget-file`, `--no-chain`), per-tick flow, stop conditions, gates (including constitution pre-emption on Ambiguous Criteria and multi-budget batching), concurrency invariants, final report, resume reconciliation, and Loop Mode Rules.
- **Without those flags**: Do **not** load `loop-mode-work.md`, `loop-primitives.md`, or `loop-telemetry.md`, and create no `.sdd/loop/` lock or budget files (only the single-line Post-PR Chain telemetry above applies).
