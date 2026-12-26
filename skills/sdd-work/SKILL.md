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

> **Loop Mode (V1, opt-in).** When scheduled with Antigravity's `schedule` tool (one-shot timer or cron) and invoked with the `--loop` flag, this skill enters autonomous mode and uses the lockfile + budget primitives documented in `{plugin-root}/references/loop-primitives.md` (acquired on entry, released on exit) and the telemetry + resume contract documented in `{plugin-root}/references/loop-telemetry.md` (every iteration appends a `history.jsonl` line and emits a stdout status block; `--resume` reconciles `tracked_prs[]` and `active_worktrees[]` from the last line). The full CLI surface, all 12 stop conditions, and all 6 gates are wired in story #144 (SPEC-0020). Without `--loop`, behavior is unchanged from the rest of this document and no `.sdd/loop/` artifacts are created.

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

   **For Gitea:** Use the `tea` CLI per `{plugin-root}/references/shared-patterns.md` § "Gitea Access". List existing labels with `tea labels ls --login {login} --repo {owner}/{repo}` and create only the missing ones with `tea labels create --login {login} --repo {owner}/{repo} --name queued --color CCCCCC --description "..."` (and likewise for the rest).

   **For GitLab:** Per `{plugin-root}/references/shared-patterns.md` § "GitLab Access", list existing labels once with `glab label list -R {owner}/{repo} --output json --per-page 100` and create only the missing ones with `glab label create -R {owner}/{repo} --name queued --color "#CCCCCC" --description "..."` (and likewise for the rest). Create them before the first transition: GitLab silently auto-creates a missing label on apply, with the default color.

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
   - **Detect dependency ordering**: If issue bodies reference dependencies or logical ordering, respect that order when queuing work. For **Gitea**, query native dependencies via `GET /repos/{owner}/{repo}/issues/{index}/dependencies` through `tea api --login {login}` to find unblocked stories. (Governing: SPEC-0011 REQ "Gitea Native Dependencies") For **GitLab**, read `glab api --hostname {host} projects/{encoded-path}/issues/{n}/links` and treat entries with `link_type` `is_blocked_by` as blockers.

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
   **For Gitea:** `tea issues edit --login {login} --repo {owner}/{repo} --add-labels queued {number}` (see `{plugin-root}/references/shared-patterns.md` § "Gitea Access").
   **For GitLab:** `glab issue update {issue-number} -R {owner}/{repo} --label queued` (see `{plugin-root}/references/shared-patterns.md` § "GitLab Access").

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

   Before dispatching any workers, build a pre-flight awareness manifest so each worker knows what siblings are doing. Follow the **Pre-Flight PR Awareness** pattern in `{plugin-root}/references/shared-patterns.md` § "Pre-Flight PR Awareness".

   1. **Query the tracker for all open PRs** in the current sprint, epic, or spec scope:
      ```bash
      gh pr list --search "SPEC-XXXX" --json number,title,headRefName,body,url,labels --limit 50
      ```
      GitLab: `glab mr list -R {owner}/{repo} --search "SPEC-XXXX" --output json --per-page 100`.
      Include PRs from previous `sdd-work` runs that haven't merged yet.

   2. **For each open PR, extract file ownership:**
      ```bash
      gh pr diff {number} --name-only
      ```
      GitLab: `glab api --hostname {host} projects/{encoded-path}/merge_requests/{number}/diffs --paginate --output ndjson | jq -r .new_path` (`glab mr diff` has no file-list mode).
      Scan the diff for new type/struct/interface/class/function definitions to identify shared artifacts.

   3. **For foundation PRs** (labeled `foundation`), catalog all shared types and helpers with their file paths and merge status (merged = available on main, open = available after merge).

   4. **Assemble the Sibling PR Manifest** with three sections:
      - **Files Currently Being Modified by Siblings** — file paths with owning PR/issue numbers
      - **Shared Types Available** — types, helpers, and their locations (with merge status)
      - **In-Progress Sibling PRs** — table of PR number, issue, branch, files, and status

   This manifest is injected into each worker's context in step 9.4. Workers keep it current via live `send_message` broadcasts (relayed by the lead to sibling `conversationId`s) per the **Worker Communication Protocol** in `{plugin-root}/references/shared-patterns.md` § "Worker Communication Protocol".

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
      For Gitea, `tea issues edit --login {login} --repo {owner}/{repo} --add-assignees {user} {number}`. For GitLab, `glab issue update {issue-number} -R {owner}/{repo} --assignee "+{username}"`, with `{username}` from `glab api --hostname {host} user | jq -r .username`.

   2. **Remove `queued`, apply `in-progress`**: Each transition MUST remove the previous label before applying the new one.
      ```bash
      gh issue edit {issue-number} --remove-label "queued" --add-label "in-progress"
      ```
      GitLab: `glab issue update {issue-number} -R {owner}/{repo} --unlabel queued --label in-progress`.

   **9.3: Track the issue**: Add the issue (with branch name, worktree path, and status) to the lead's live tracking checklist via `update_steps` / `update_focus`.

   **9.4: Dispatch the worker** via `invoke_subagent` (or send a follow-up assignment to an idle worker via `send_message`) with all context needed to implement the issue. Record the worker's `conversationId` for live broadcasts and status messages.

10. **Worker implementation protocol**: Each worker receives and follows this protocol:

    **Worker receives:**
    - Issue number, title, and full body (with acceptance criteria)
    - Branch name (from `### Branch` section)
    - PR convention (from `### PR Convention` section)
    - Spec content (`spec.md`) — if a spec was resolved for this issue; omitted otherwise
    - Design content (`design.md`) — if a spec was resolved; omitted otherwise
    - ADR content (any referenced ADRs) — if a spec was resolved; omitted otherwise
    - **Constitution rules** resolved by the lead in step 0a (`{constitution}`), or nothing when the project has no constitution
    - **Protected paths** list from step 3b
    - **Sibling PR Manifest** (from step 8a) — files being modified by siblings, shared types available, in-progress sibling PRs
    - Worktree absolute path (and lead `conversationId` for `send_message`)
    - Whether to run tests (`--no-tests` flag)
    - PR mode (`draft` or `ready`)

    **Worker steps:**
    1. All file operations use the worktree absolute path (`read_file`, `write_file`, `edit_file`, and `run_command` with `find`/`rg`/`grep`).

    1a. **Worktree and stash safety.** The worktree's stash stack is shared with the main checkout and every other worktree, and other sessions may push or pop it concurrently. Never use bare `git stash` or `git stash pop` in the worktree. If you need to shelve in-flight changes temporarily (for example, to take a clean-tree measurement), prefer a temporary WIP commit on the branch — `git -C {worktree-path} commit -m "WIP #{issue-number}"` — and fold it into your final commit in step 8 (amend or squash). If stashing is truly unavoidable, use `git -C {worktree-path} stash push -u -m "sdd-{issue-number}-{short-tag}"` and restore with `git -C {worktree-path} stash apply <stash-sha>` (never `pop`), dropping the stash only after the working tree is verified.

    2. Read the issue body and understand the acceptance criteria.

    2a. **Standing owner rules come before stopping.**

       <!-- Governing: ADR-0037 (SDD Constitution) -->

       When the acceptance criteria leave a decision open and this worker would otherwise park the issue or ask the owner, consult `{constitution}` before doing either:

       1. A rule whose `Applies to` list covers `work` (or which carries no such list) and whose decision answers that exact question: apply it, and record the citation line from `{plugin-root}/references/constitution.md` § "Citing a rule" for step 10.
       2. A question listed under `## Always ask the owner`: stop and ask, even if another rule appears to cover it.
       3. No matching rule: behave exactly as before, and cite nothing.

       "Close enough" is not a match. A rule read and not applied is never cited, and the absence of a rule never justifies a guess.

    3. Explore existing code in the worktree to understand the codebase structure.

    3a. **qmd-aware code pre-search before writing** (v5.0.0+).

       <!-- Governing: ADR-0024 (qmd as hard dependency), SPEC-0019 REQ "qmd-Smart Sprint Skills" -->

       Before writing any new helper, type, struct, interface, or substantial code block, qmd-search `{repo}-code` for existing patterns. This complements the Sibling PR Manifest (which covers in-flight work) by surfacing patterns already on main that the worker would otherwise re-create. Mitigates the duplicate-implementation drift Foundation Story Detection (per ADR-0017) was designed to catch.

       1. Construct a hybrid query per `{plugin-root}/references/qmd-helpers.md` § "Hybrid Retrieval":
          - `lex`: the planned helper / type / function name AND key terms from its purpose (e.g., for a `parseUserID` helper: "parseUserID parse user id authentication token")
          - `vec`: a one-sentence framing of what the worker is about to implement (e.g., "extract a numeric user ID from an authenticated request context")
          - `intent: "sdd-work — find existing helpers/types/patterns to import rather than recreate"`
          - `collections: ["{repo}-code"]`
          - `limit: 6`, `minScore: 0.4`

       2. For each match above the threshold, the worker MUST:
          - Read the matched file's relevant portion in full with `read_file`
          - If the existing implementation covers the worker's need, IMPORT it rather than create a duplicate
          - Broadcast `TYPE_IMPORTED: #{issue} will import {TypeName} from {file-path}` per the Worker Communication Protocol (in `shared-patterns.md`) so the lead and siblings know

       3. If qmd returns zero matches above the threshold, proceed with the new implementation as planned.

       4. On qmd unreachable / timeout per `qmd-helpers.md` § "Error Handling", surface the error to the lead via `send_message` and stop work on this issue. Per ADR-0024, the pre-v5 fallback ("just write new code") is gone in v5; the failure mode is "fix qmd, retry."

    3b. **Coordinate with sibling workers** (Governing: SPEC-0015 REQ "Pre-Flight PR Awareness"). Follow the "Worker Communication Protocol" in `{plugin-root}/references/shared-patterns.md` § "Worker Communication Protocol". Before modifying any file:
       - **Check the Sibling PR Manifest** for files already claimed by siblings. If the file appears under "Files Currently Being Modified by Siblings", send `CONFLICT_ALERT` to the lead via `send_message` and wait for lead coordination instead of modifying it.
       - **Check for shared types** in the manifest's "Shared Types Available" section. If a needed type, struct, interface, or helper already exists (from a merged foundation PR or an in-progress sibling), import it from the expected location instead of creating a duplicate.
       - **Broadcast live updates** via `send_message` to the lead (who relays to active sibling `conversationId`s) or directly to siblings:
         - `FILE_CLAIM: #{issue} claiming {file-path}` — before modifying any file
         - `TYPE_CREATED: #{issue} created {TypeName} in {file-path}` — after creating new shared types, structs, interfaces, or helpers
         - `AVAILABILITY: #{issue} PR merged — {artifact list} now on main` — when the lead detects a sibling PR has merged
       - **Listen for sibling broadcasts** and update the local manifest accordingly:
         - On `FILE_CLAIM` from a sibling: add the file to the "avoid modifying" list
         - On `TYPE_CREATED` from a sibling: add the type to "Shared Types Available" and import it rather than recreating
         - On `AVAILABILITY` from lead: move artifacts from "in-progress" to "available on main" and lift file avoidance for those files

    4. Implement changes to satisfy the acceptance criteria.
    5. If spec context was provided, leave governing comments in the code per `{plugin-root}/references/shared-patterns.md` § "Governing Comment Format":
       ```
       // Governing: ADR-XXXX (short description), SPEC-XXXX REQ "Requirement Name"
       ```
    6. Run tests (unless `--no-tests`) via `run_command`. If tests fail, attempt to fix (max 2 fix attempts). If still failing after 2 attempts, report blocked with details.

       6a. **Disposable runtime resources**: if satisfying the acceptance criteria requires standing one up — a simulator/emulator, a container, an ephemeral database — follow `shared-patterns.md § "Disposable Runtime Resources"`: tag it with this issue's number, stop it rather than tear it down when your work is done, and never touch a resource that is not tagged with this issue's number.

    7. **Assess PR size before creating.** Run `git -C {worktree-path} diff --stat` to see the scope of changes. Use judgement about whether this warrants a standalone PR:
       - **Comments-only changes** (only comment lines added/changed, no logic): not worth a standalone PR
       - **Trivially small** (fewer than ~30 lines of substantive code across the whole branch): likely not worth a standalone PR
       - **100+ lines of meaningful code changes**: clearly worth a standalone PR
       - The in-between range (30-100 lines) requires judgement — consider whether a reviewer would find it worthwhile to context-switch for

       **If the implementation is too small to justify its own PR**, send the lead a bundle request via `send_message`:
       ```
       BUNDLE_REQUEST: #42 implementation is trivially small (8 lines changed, comments only). Requesting additional issues to bundle into this branch before opening a PR.
       ```
       Wait for the lead to either assign additional issues or confirm proceeding with a small PR (e.g., queue is exhausted). If additional issues are assigned, return to step 2 for each, implementing them in the same worktree, then proceed with a combined commit and PR covering all bundled issues.

    7a. **Validate diff against protected paths** (Governing: SPEC-0015 REQ "Design Document Isolation"):
        Before staging, check for modifications to protected paths defined in step 3b:
        ```bash
        git -C {worktree-path} diff --name-only
        ```
        For each modified file, check if it falls under a protected path (`{spec-dir}`, `{adr-dir}`, `{constitution-path}` when a constitution is configured, root `AGENTS.md`, `GEMINI.md`, `CLAUDE.md`, or `.claude-plugin-design.json`).

        **If protected files are found:**
        1. Revert each protected file:
           ```bash
           git -C {worktree-path} checkout -- {protected-file}
           ```
        2. Record the intended changes as deferred updates. For each reverted file, capture what was changed and why.
        3. Include a `### Deferred Design Doc Updates` section in the PR body listing each deferred change:
           ```markdown
           ### Deferred Design Doc Updates
           - `docs/adrs/ADR-0005.md`: Update status from "proposed" to "accepted"
           - `docs/openspec/specs/auth/spec.md`: Add new requirement for token rotation
           ```

        **Exception:** Governing comments in source code files are NOT protected — they are inline code annotations, not design document modifications. In single-worker `tasks.md` fallback runs, updating completed checkboxes (`- [ ]` → `- [x]`) in `{spec-dir}/{capability-name}/tasks.md` is also permitted per SPEC-0006 (for parallel workers sharing one `tasks.md`, defer checkbox updates to the lead). `spec.md`, `design.md`, and all other protected paths listed in step 3b remain strictly protected.

    8. Stage and commit changes:
       ```bash
       git -C {worktree-path} add .
       git -C {worktree-path} commit -m "{descriptive message}\n\nImplements #{issue-number}\nGoverning: SPEC-XXXX"
       ```
       If multiple issues were bundled, list all of them in the commit message.
       In `tasks.md` fallback mode, reference the synthetic section ID, section heading, task numbers, and spec ID:
       ```bash
       git -C {worktree-path} commit -m "{descriptive message}\n\nImplements tasks-{spec-name}-{N} (Section {N}: {Section Title}; tasks {N}.1, {N}.2)\nGoverning: SPEC-XXXX"
       ```
    9. Push the branch:
       ```bash
       git -C {worktree-path} push -u origin {branch-name}
       ```
    10. Create a PR using connected MCP tools or the code host's CLI (the tracker's, when tracker and code share a host):
        - Title: the issue title (or a combined title if issues were bundled)
        - Body: Include close keywords for all bundled issues, reference the epic, reference the spec
        - Body: When step 2a applied any rule, add a `### Owner Rules Applied` section listing one `Owner rule applied: Rule N — {title}` line per rule actually applied (Governing: ADR-0037). Omit the section when nothing was applied; never write it as empty.
        - Split-host (tracker's host differs from the code host's git remote, per `{plugin-root}/references/shared-patterns.md` § "PR Close Keywords" → "Split-Host"): never put a close keyword with a tracker number in the body — write `Tracker: {tracker-owner}/{tracker-repo}#{issue-number}` for each bundled issue instead
        - Regular (non-draft) by default, draft if `--draft` was set
        - **Local-only / `tasks.md` fallback mode**: When no git remote or tracker is configured (or the user asked to stop after committing locally), skip steps 9, 10, 11, and the post-PR chain, and report success with the branch name, commit SHA, and worktree path.
    11. **Transition to `in-review`** (Governing: SPEC-0015 REQ "Issue Lifecycle Labels"): After the PR is created, update lifecycle labels:
        ```bash
        gh issue edit {issue-number} --remove-label "in-progress" --add-label "in-review"
        ```
        GitLab: `glab issue update {issue-number} -R {owner}/{repo} --unlabel in-progress --label in-review`.
        If multiple issues were bundled into one PR, transition ALL bundled issues to `in-review`.
    12. Report outcome to lead via `send_message`: success (with PR URL and list of bundled issues) or failure (with details).

11. **Monitor, queue, and lifecycle transitions**: The lead tracks worker progress (Governing: SPEC-0015 REQ "Parallelism Limits", SPEC-0015 REQ "Issue Lifecycle Labels"):
    - **Enforce parallelism cap**: Never exceed the resolved `max-parallel-agents` limit from step 7a. Track the count of active subagents at all times.
    - **Transition to `merged` on PR merge**: When a worker reports success and the PR is subsequently merged (either via `sdd-review` or manually), transition the issue:
      ```bash
      gh issue edit {issue-number} --remove-label "in-review" --add-label "merged"
      ```
      GitLab: `glab issue update {issue-number} -R {owner}/{repo} --unlabel in-review --label merged`.
      If the work session itself does not merge PRs, the `merged` transition will be handled by `sdd-review` or the next `sdd-work` invocation that detects merged PRs.
    - **Tier 1 mutation update on merge** (v5.0.0+, Governing: ADR-0026, SPEC-0019 REQ "Tier 1 Mutation-Aware Updates"): After detecting a PR merge, before transitioning to `merged`, trigger a narrow re-sync of `{repo}-code` so the qmd index reflects the newly-merged code. Use the canonical update pattern from `{plugin-root}/references/qmd-helpers.md` § "Update Patterns". Best-effort and silent on success. On failure, append a one-line warning to the run log ("Index refresh failed for `{repo}-code` after merging PR #{N} — run `sdd-index update` manually") but the merged-label transition still proceeds.
    - **Unblock deferred issues**: After any issue transitions to `merged`, re-check the deferred queue from step 4. For each deferred issue, re-query its dependencies. If ALL dependencies now have the `merged` label, move the issue to the ready queue and start it if an agent slot is available.
    - When a worker finishes, check if there are queued issues waiting.
    - If queued issues have dependency requirements, check if dependencies are now satisfied.
    - Assign the next available issue to the freed slot (via `send_message` to an idle worker or a new `invoke_subagent`), maintaining up to `max-parallel-agents` active workers.
    - If a worker reports failure, note it and continue with other issues. The freed slot is available for queued work. The issue retains its `in-progress` label (do NOT transition failed issues to `merged`).
    - **Handle bundle requests**: When a worker sends a `BUNDLE_REQUEST`, check the issue queue for additional issues that could be bundled into the same branch. If available (and not blocked by dependencies), assign them to the same worker via `send_message` with instructions to implement in the same worktree before creating a PR. If the queue is exhausted or all remaining issues are blocked, tell the worker to proceed with the small PR as-is.
    - **Queue status reporting**: After each worker completion or queue change, log the current state: "Active: {N}/{limit}, Queued: {Q}, Completed: {C}, Failed: {F}, Blocked: {B}"

11a. **Compute topological merge order** (Governing: SPEC-0015 REQ "Topological Merge Ordering"):

   After all workers have completed and PRs are in `in-review` state, compute the optimal merge order before merging begins. Follow the **Topological Merge Ordering** pattern in `{plugin-root}/references/shared-patterns.md` § "Topological Merge Ordering".

   1. **Collect file lists for each PR:**
      ```bash
      gh pr diff {number} --name-only
      ```
      GitLab: the `merge_requests/{number}/diffs` call from step 8a above.

   2. **Build file overlap graph.** For each pair of PRs, compute the intersection of modified files. PRs that share files have an ordering dependency.

   3. **Classify PRs into tiers:**
      - **Tier 0 (isolated)**: PRs with zero file overlap with any other PR — merge first, in any order
      - **Tier 1 (foundation)**: PRs labeled `foundation` with dependents — merge after Tier 0
      - **Tier N (dependent)**: PRs overlapping with Tier N-1 PRs — merge after predecessors, rebase first

   4. **Detect circular dependencies.** If the overlap graph contains a cycle, report it to the user and request manual resolution:
      ```
      Circular file dependency detected between PRs #X and #Y (both modify {files}).
      Please specify which should merge first.
      ```
      Do NOT proceed with merging the cycle until the user resolves it.

   5. **Offer PR stacking** when a direct dependency exists (PR B depends on PR A via issue body AND they share files):
      ```
      PR #143 depends on PR #141. Stack #143 on top of #141's branch to avoid rebase conflicts? (Y/n)
      ```

   6. **Report the merge order** to the user before merging:
      ```
      ### Merge Order

      | Order | PR | Issue | Overlapping Files | Action |
      |-------|----|-------|-------------------|--------|
      | 1 | #142 | #42 Isolated feature | (none) | Merge |
      | 1 | #145 | #45 Another isolated | (none) | Merge |
      | 2 | #141 | #41 Foundation types | main.go, sync.go | Merge, then rebase remaining |
      | 3 | #143 | #43 Depends on #141 | sync.go | Rebase, then merge |
      | 4 | #144 | #44 Touches everything | main.go, sync.go, config.go | Rebase, then merge |

      Proceed with this merge order? (Y/n)
      ```

   7. **Execute the merge sequence** (after user approval):
      - Merge all Tier 0 PRs (parallel-safe)
      - After each merge, auto-rebase all remaining open PRs against main:
        ```bash
        git fetch origin main
        git -C {worktree-path} rebase origin/main
        git -C {worktree-path} push --force-with-lease
        ```
      - If a rebase fails, report the failure and preserve the worktree for manual resolution
      - Proceed tier by tier until all PRs are merged
      - **Transition merged issues** to `merged` label per step 11's lifecycle rules

12. **Cleanup and report**: After all issues are processed:

    **12.1: Finish worker subagents.** Terminate remaining idle worker subagents when done via `manage_subagents` (`kill` or `kill_all`) once their worktrees and reports are captured.

    **12.2: Offer worktree cleanup.** If the project memory file's `Worktrees > Auto Cleanup` is `true`, clean up worktrees for successfully-PRed issues automatically. Otherwise, ask the user via `ask_question` (or plain text yes/no):
    - "Remove worktrees for completed issues? (Failed issue worktrees are always preserved.)"
    - Options: "Yes, clean up" / "No, keep them"
    - If yes: for each successful issue, follow the **Worktree Cleanup** pattern in `{plugin-root}/references/shared-patterns.md` § "Worktree Cleanup" — `git worktree remove` alone leaves the branch ref behind permanently, so the branch delete step is not optional. Note that at this point the issue's PR is open and unmerged; the branch is deletable only because `git push -u` in worker step 9 put every commit on the remote, and the pattern's step 3 is what keeps a branch with unpushed work from being lost.

    **12.3: Batch deferred design doc updates** (Governing: SPEC-0015 REQ "Design Document Isolation"):

    After all sprint PRs are merged, collect deferred design document updates from all PR bodies:

    1. Scan each merged PR body for a `### Deferred Design Doc Updates` section.
    2. If any deferred updates exist, create a single batch PR:
       - Branch: `docs/sprint-{N}-design-updates` (or `docs/design-updates-{date}` if no sprint number is available)
       - Apply all deferred changes to the protected files on this branch
       - PR title: "Update design docs for Sprint {N}" (or "Batch design doc updates for {date}")
       - PR body: List all changes grouped by file, with references to the originating PRs
       - Label: `documentation`
    3. If no deferred updates were found across any PRs, skip this step.

    This ensures design documents are updated in a single, reviewable PR rather than risking merge conflicts from parallel modifications.

    **12.4: Final report.**

    ```
    ## Work Complete: [SPEC-0003 | issue batch]

    Implemented {N} of {M} issues using {agent-count} parallel subagents.

    ### Results

    | Issue | Branch | PR | Status |
    |-------|--------|----|--------|
    | #42 JWT Token Generation | feature/42-jwt-token-generation | #101 | in-review |
    | #43 Token Validation | feature/43-token-validation | #102 | in-review |
    | #44 Token Refresh | feature/44-token-refresh | — | Failed (in-progress) |
    | #45 Session Revocation | — | — | Blocked by #44 |

    ### Failed Issues
    - **#44 Token Refresh**: Tests failing after 2 fix attempts. Worktree preserved at `.sdd/worktrees/feature/44-token-refresh` for manual pickup. Error: `TokenRefreshService.refresh() returns expired token in test_refresh_expired`.

    ### Blocked Issues
    - **#45 Session Revocation**: Blocked by #44 (currently: in-progress). Will be unblocked when #44 reaches `merged`.

    ### Worktrees
    - Cleaned up: 2
    - Preserved (failed): 1

    ### Next Steps
    - Run `sdd-review` for automated spec-aware PR review and merge
    - Fix failing issue #44 manually or re-run `sdd-work 44`
    - Run `sdd-check` to verify implementation alignment
    - Run `sdd-audit` for comprehensive drift analysis
    ```

## Why Explicit `git worktree add`

- Deterministic branch names matching `### Branch` conventions from issue bodies.
- The lead agent stays in the main working tree to coordinate, track the Sibling PR Manifest, and manage merges while workers operate strictly inside `.sdd/worktrees/{branch-name}`.
- Full control over branch creation, collision recovery (step 9.1a), and cleanup. (When spawning workers for tasks that do not require checking out a pre-existing deterministic branch, `invoke_subagent` with `Workspace: "share"` or `"branch"` is also supported per `{plugin-root}/references/antigravity-runtime.md` § "Worktrees".)

## Error Handling

| Condition | Behavior |
|-----------|----------|
| Worker can't complete implementation | Reports failure to lead, worktree preserved for manual pickup |
| Tests fail after 2 retries | Worker reports blocked with error details, moves to next issue |
| Subagent orchestration fails or is unavailable | Falls back to single-agent sequential mode with the context-hygiene rules from step 8 (subagent dispatch or `--name-only` + targeted excerpts; never full diffs inline) |
| No workable issues found | Suggest `sdd-plan` (no issues at all) or `sdd-enrich` (issues exist but lack `### Branch`) |
| Uncommitted changes in main tree | Ask user whether to continue or commit first |
| `git worktree add` fails (branch exists) | Resolve per step 9.1a: remote branch → check out without `-b`; local branch with real progress (commits ahead of `main` or uncommitted changes) → resume it through this skill's own dispatch so the label lifecycle applies; no progress → reuse as a fresh start. Never park the issue to backlog over a collision alone |
| Push fails (remote rejection) | Worker reports the error to lead; worktree preserved |
| PR creation fails | Worker reports the error to lead; branch is still pushed, user can create PR manually |
| Tracker not available | Suggest `sdd-plan` to create issues first |
| Issue has no acceptance criteria | Worker uses the issue title and body as guidance, warns in PR description |
| Label creation fails (permissions) | Warn the user that lifecycle labels could not be created, continue without label management |
| Label transition fails | Log the failure but do NOT block work — label management is best-effort, implementation is primary |
| Dependency issue not found in tracker | Treat as unblocked (dependency may have been deleted or moved) with a warning |
| All issues are blocked by dependencies | Report the dependency graph and suggest resolving blocking issues first |
| Circular dependency detected | Report the cycle and refuse to start any issue in the cycle; suggest the user break the cycle manually |
| Sibling PR manifest query fails | Proceed without manifest — workers operate independently with live broadcasting only |
| `gh pr diff` fails for a sibling PR | Omit that PR from the manifest with a warning; continue with available data |
| Rebase fails during merge ordering | Preserve the worktree, report conflicting files, skip that PR, and continue with remaining PRs |
| Circular file dependency in merge order | Report the cycle to the user and request manual merge order specification |
| All PRs have file overlaps (no Tier 0) | Start with foundation PRs, then proceed by overlap count (fewest overlaps first) |
| Worker modifies protected path (design docs) | Revert the protected file, record change in `### Deferred Design Doc Updates` PR body section, continue with implementation |
| No deferred design doc updates after sprint | Skip batch PR creation — nothing to consolidate |
| Batch design doc PR conflicts | Report conflict to user for manual resolution |

## Rules

- A spec is NOT required — `sdd-work` can operate from the backlog alone
- When no arguments are provided, MUST analyze the backlog and propose a batch to the user before starting any work
- MUST read `spec.md` and `design.md` before dispatching workers only when a spec is provided or resolvable from issue bodies
- MUST prefer connected Antigravity MCP tools for the tracker when available, falling back to the tracker CLI (`gh` / `glab` / `tea`) via `run_command` — never assume specific MCP tools are installed
- MUST follow the Config Resolution pattern from `{plugin-root}/references/shared-patterns.md` § "Config Resolution" to read configuration from the active project memory file (`AGENTS.md`, `GEMINI.md`, then `CLAUDE.md`)
- MUST resolve the project constitution once in step 0a via `shared-patterns.md § "Constitution Resolution"`, pass it to every worker, and consult it at every ambiguous stop before parking or asking (worker step 2a, loop gate above). A project with no constitution sees no change in behavior and no mention of one (Governing: ADR-0037)
- MUST NOT let a rule resolve a question listed under the constitution's `## Always ask the owner`, and MUST NOT apply a rule whose `Applies to` list excludes `work` (Governing: ADR-0037)
- MUST cite an applied rule as `Owner rule applied: Rule N — {title}` in the PR body's `### Owner Rules Applied` section, and MUST NOT cite a rule that did not change the outcome (Governing: ADR-0037)
- MUST extract branch names from issue bodies — never invent branch names (in `tasks.md` fallback mode per ADR-0007 and SPEC-0006, derive `{prefix}/{N}-{section-slug}` deterministically from the `## N. {Section Title}` heading and `Branch Conventions`)
- MUST skip epics (labeled `epic` or titled "Implement ...") — only work on implementation issues
- MUST skip issues without `### Branch` sections and suggest `sdd-enrich` (except in `tasks.md` fallback mode per ADR-0007 and SPEC-0006, which derives branch names from numbered task-group headings)
- MUST respect dependency ordering when queuing work
- MUST create regular (non-draft) PRs by default — only create draft PRs with `--draft`
- MUST leave governing comments per `{plugin-root}/references/shared-patterns.md` § "Governing Comment Format" in implemented code when spec context is available; omit when there is no spec
- MUST report all failures with actionable details — never silently skip
- MUST preserve worktrees for failed issues — never auto-clean failures
- Workers MUST use worktree absolute paths for all file operations
- Workers MUST NOT modify files outside their assigned worktree
- Workers MUST NOT use bare `git stash` or `git stash pop` in a worktree — the stash stack is shared with the main checkout and all other worktrees; prefer a temporary WIP commit, or a tagged `git stash push -u -m` restored via `git stash apply <sha>` (worker step 1a)
- Workers MUST push and create PRs before reporting success (except in local-only / `tasks.md` fallback mode with no remote or tracker, or when instructed to stop after local commit)
- Workers MUST assess PR size before opening a PR — do NOT create comments-only PRs or trivially small PRs (<30 lines of substantive code) as standalone PRs; send a `BUNDLE_REQUEST` to the lead instead
- Lead MUST handle `BUNDLE_REQUEST` by checking the queue for additional bundleable issues before telling the worker to proceed
- If no additional issues are available to bundle, worker MAY create a small PR and SHOULD note in the PR body why it is small (no more queued work to combine)
- The lead MUST stay in the main working tree — only workers operate in worktrees
- `--dry-run` MUST NOT create any worktrees, branches, or PRs
- Maximum 2 test-fix attempts per worker before reporting blocked
- When subagent orchestration fails or is unavailable, MUST fall back to single-agent sequential mode — never error out
- Do NOT invoke `swarm` unless the user explicitly requested `/swarm`
- In single-agent sequential mode, MUST NOT pull full diffs or large file dumps into the lead session by default — dispatch read-heavy verification to subagents (compact outcome back only) when subagents exist, otherwise use `--name-only` + targeted excerpts (per `{plugin-root}/references/antigravity-runtime.md` § "Subagent & Sequential Fallback Hygiene")
- For Gitea trackers, MUST query native dependencies via API to determine unblocked stories (Governing: SPEC-0011 REQ "Gitea Native Dependencies"); for GitLab, MUST read the issue's `is_blocked_by` links the same way
- MUST NOT spawn more than `max-parallel-agents` concurrent workers (default: 4); resolve from CLI flag → project memory file → default (Governing: SPEC-0015 REQ "Parallelism Limits", ADR-0017 Layer 1)
- MUST read `## SDD Configuration` from the active project memory file (`AGENTS.md`, `GEMINI.md`, or `CLAUDE.md`) for `max-parallel-agents` setting before falling back to default
- MUST queue excess stories when more are ready than the parallelism limit allows, starting them as active workers complete
- MUST report active worker count and queue depth to the user before starting work ("Starting N of M ready stories (Q queued, max-parallel-agents: limit)")
- Workers MUST announce a `FILE_CLAIM` before modifying any file — via `send_message` when running as coordinated subagents, otherwise by recording the claim in the shared manifest the lead maintains
- Workers MUST announce `TYPE_CREATED` after creating new types, structs, interfaces, or shared helpers — via `send_message`, otherwise in that same shared manifest
- Workers receiving `TYPE_CREATED` MUST import the type rather than creating a duplicate
- Workers receiving `FILE_CLAIM` for a file they also need MUST send `CONFLICT_ALERT` and wait for lead coordination
- MUST ensure lifecycle labels (`queued`, `in-progress`, `in-review`, `merged`) exist before assigning work — using the try-then-create pattern (see `{plugin-root}/references/shared-patterns.md` § "Try-Then-Create Label Pattern") (Governing: SPEC-0015 REQ "Issue Lifecycle Labels")
- MUST apply `queued` label to all workable issues upon discovery
- MUST transition `queued` -> `in-progress` when an agent picks up an issue, removing the previous label first
- MUST transition `in-progress` -> `in-review` when a PR is created, removing the previous label first
- MUST transition `in-review` -> `merged` when a PR is merged, removing the previous label first
- Each label transition MUST remove the outgoing label before applying the incoming label — no issue should have two lifecycle labels simultaneously
- Label management is best-effort — if label operations fail, log the failure but do NOT block implementation work
- MUST set assignee on the issue when an agent picks it up (`gh issue edit --add-assignee "@me"`, `glab issue update --assignee "+{username}"`, or equivalent)
- MUST check dependency status before starting work on any issue — parse issue body for `Depends on #NNN`, `Blocked by #NNN`, and `blocks:` syntax
- MUST refuse to start work on issues whose dependencies have not reached `merged` state
- MUST report blocked issues with the specific blocking dependency and its current state (e.g., "Issue #274 is blocked by #273 (currently: in-progress)")
- MUST place blocked issues in a deferred queue and re-check when dependencies transition to `merged`
- MUST detect circular dependencies and refuse to start any issue in the cycle
- Queue status reporting MUST include blocked count: "Active: {N}/{limit}, Queued: {Q}, Completed: {C}, Failed: {F}, Blocked: {B}"
- MUST build a sibling PR manifest before dispatching workers by querying the tracker for all open PRs in the sprint/epic scope (Governing: SPEC-0015 REQ "Pre-Flight PR Awareness")
- MUST inject the sibling PR manifest into each worker's context when assigning work
- Workers MUST check the sibling PR manifest before modifying files or creating types — if a file or type is already claimed by a sibling, the worker MUST coordinate rather than duplicate
- Workers MUST keep their local manifest current from broadcasts (`FILE_CLAIM`, `TYPE_CREATED`, `AVAILABILITY`) relayed via `send_message`; otherwise the lead refreshes the manifest between steps and each worker re-reads it before touching files
- Lead MUST announce `AVAILABILITY` when foundation or sibling PRs merge so workers can lift file avoidance directives — via `send_message`, otherwise by refreshing the manifest each worker re-reads
- MUST compute topological merge order based on file overlap analysis after all PRs reach `in-review` state (Governing: SPEC-0015 REQ "Topological Merge Ordering")
- PRs with zero file overlap MUST be merged first (Tier 0, any order)
- PRs sharing files with already-merged PRs MUST rebase before merging
- MUST report the computed merge order to the user and await approval before merging begins
- MUST offer PR stacking when two PRs have a direct dependency relationship AND share modified files
- MUST auto-rebase all remaining open PRs after each merge
- MUST detect circular file dependencies in the merge order graph and request manual resolution — do NOT merge PRs in a cycle without user input
- If a rebase fails during merge ordering, MUST preserve the worktree and report the conflict for manual resolution
- Workers MUST NOT modify protected paths (`{spec-dir}`, `{adr-dir}`, `{constitution-path}` when configured, root `AGENTS.md`, `GEMINI.md`, `CLAUDE.md`, `.claude-plugin-design.json`) in feature branches (Governing: SPEC-0015 REQ "Design Document Isolation")
- Workers MUST run `git diff --name-only` before staging and revert any protected files that were modified
- Workers MUST record reverted protected-file changes in a `### Deferred Design Doc Updates` section in the PR body
- Governing comments (per ADR-0020) are inline code annotations and MUST be added in feature PRs — they are NOT subject to design document isolation
- Lead MUST collect all deferred design doc updates after sprint PRs merge and create a single batch PR for them
- If no deferred design doc updates exist across any PRs, the batch PR step MUST be skipped
- **v5.0.0+**: MUST trigger Tier 4 issues sync on entry per Step 3c — sync from tracker before Step 4 issue discovery, subject to 5-min dedup. On failure, fall back to live queries with a warning, never block (Governing: ADR-0026, SPEC-0019 REQ "Tier 4 Always-Sync Issues for Sprint Skills")
- **v5.0.0+**: Workers MUST run qmd-aware code pre-search per worker Step 3a before writing any new helper/type/struct/interface — qmd-search `{repo}-code` for matches; if found above threshold (minScore 0.4), MUST import the existing implementation and broadcast `TYPE_IMPORTED` rather than recreate (Governing: ADR-0024, SPEC-0019 REQ "qmd-Smart Sprint Skills")
- **v5.0.0+**: Lead MUST trigger Tier 1 update of `{repo}-code` after detecting a PR merge per Step 11 — best-effort, silent on success, one-line warning on failure (Governing: ADR-0026, SPEC-0019 REQ "Tier 1 Mutation-Aware Updates")

## Loop Mode (autonomous)

<!-- Governing: ADR-0028 (/loop Autonomous Mode for sdd-work and sdd-review), SPEC-0020 REQ "Loop Mode Opt-In", REQ "CLI Surface for Loop Controls", REQ "Backlog-Empty Stop", REQ "Iteration Budget Stop", REQ "PR-Touch Budget Stop", REQ "Wall-Clock Budget Stop", REQ "Repeated-Failure Stop", REQ "Dependency-Cycle Stop", REQ "User Interrupt Stop", REQ "Lockfile Contention Skip", REQ "Prior-Gate-Stop Honor", REQ "qmd-Unreachable Stop", REQ "Cost Budget Stop", REQ "Concurrency Invariants for sdd-work", REQ "Backlog-Drift Gate", REQ "Ambiguous-Acceptance-Criteria Gate", REQ "Budget-Escalation Gate", REQ "Force-Unlock Gate", REQ "Repeated-Failure Gate", REQ "Gates Are Not Debounced Across Iterations", REQ "Final Report on Stop" -->

When `sdd-work` is scheduled via Antigravity's `schedule` tool (one-shot timer or cron expression) with the `--loop` flag (e.g. `sdd-work --loop`), the skill enters autonomous mode and follows the contract below on every tick. Without `--loop`, the skill behaves exactly as the rest of this document specifies and creates **no** `.sdd/loop/` artifacts (per SPEC-0020 REQ "Loop Mode Opt-In").

`schedule` triggers ticks; everything inside a tick is `sdd-work`'s concern.

### CLI surface

When `--loop` is set, `sdd-work` accepts the following additional flags. All are optional with the documented conservative defaults (per SPEC-0020 REQ "CLI Surface for Loop Controls"). Budgets are inclusive **across the entire loop run**, not per-iteration.

| Flag | Default | Purpose |
|------|---------|---------|
| `--loop` | off | Opt into autonomous mode |
| `--max-iterations N` | 5 | Iteration ceiling across the run |
| `--max-prs N` | 20 | Distinct-PR ceiling across the run |
| `--max-minutes N` | 60 | Wall-clock ceiling across the run |
| `--max-dollars N` | 25 | Dollar-cost ceiling; `0` disables condition #12 (estimate still tracked) |
| `--lock={skip\|wait\|force}` | `skip` | Concurrency mode on lockfile contention |
| `--resume` | off | Recover state from the most recent `history.jsonl` line |
| `--budget-file PATH` | `.sdd/loop/work.budget.json` | Override the budget-file location |
| `--no-chain` | off | Skip the post-PR chain (`sdd-review` + `sdd-respond` / inline CI-fix loop); restores legacy "open PR, stop" behavior. See "Post-PR Chain" below. |

The first write of `budget.json` records the active ceilings (per `{plugin-root}/references/loop-primitives.md` § First-write rule) so a later `--resume` cannot silently widen them.

### Per-tick flow

Each tick follows this canonical flow (control flow diagram in `docs/openspec/specs/loop-autonomous-mode/design.md`):

1. **Acquire lockfile** at `.sdd/loop/work.lock` per `{plugin-root}/references/loop-primitives.md` § Acquisition flow (skip / wait / force per `--lock`).
2. **Read budget** from `.sdd/loop/work.budget.json`; on first write, initialize ceilings, `started_at`, and `rate_table_source` (per `{plugin-root}/references/loop-primitives.md` § First-write rule).
3. **Evaluate stop conditions on entry** (see "Stop conditions" below). Any matching condition halts the loop (cancel any active recurring `schedule` task via `manage_task`), emits the final report, and releases the lockfile.
4. **Run the gate block** (see "Gates" below). Any gate answered `stop` halts the loop.
5. **Run the iteration body** — discover workable issues per Step 4 of the main flow above (skipping issues labeled `in-progress` per "Concurrency invariants"), dispatch workers, open PRs.
6. **For each PR opened in this iteration**, invoke the post-PR chain per "Post-PR Chain" below (unless `--no-chain` or `--dry-run`).
7. **Update budget** — increment `iterations_used`, union `prs_touched`, accumulate `tokens_in`/`tokens_out`/`agents_dispatched`, recompute `dollars_estimate`, evaluate exit-time stop conditions 3 / 4 / 5 / 12.
8. **Emit telemetry** — append a line to `.sdd/loop/work.history.jsonl` (per `{plugin-root}/references/loop-telemetry.md`) and emit the stdout status block.
9. **Release lockfile** and allow `schedule` to trigger the next tick (unless a stop condition halted the loop).

### Stop conditions

The loop halts on any matching condition. The cause is recorded in `stop_conditions_fired[]` of the final history line.

| # | Condition | Behavior |
|---|-----------|----------|
| 1 | Backlog empty (no unblocked, unworked, in-scope issues on entry) | Final report names empty queue; cancel schedule, release lock; do NOT schedule another tick (SPEC-0020 REQ "Backlog-Empty Stop") |
| 3 | `iterations_used >= max_iterations` (entry-time check) | `stop_conditions_fired: ["iteration_budget"]` (SPEC-0020 REQ "Iteration Budget Stop") |
| 4 | `len(prs_touched) >= max_prs` (deduplicated set; entry-time + after each PR open) | `stop_conditions_fired: ["prs_touched_budget"]` (SPEC-0020 REQ "PR-Touch Budget Stop") |
| 5 | `minutes_elapsed >= max_minutes` (clock anchored at `started_at`, persists across `--resume`) | `stop_conditions_fired: ["wall_clock_budget"]` (SPEC-0020 REQ "Wall-Clock Budget Stop") |
| 6 | Same issue/PR failed twice consecutively with the same root cause | Fire the **Repeated-Failure** gate (does NOT silently halt) (SPEC-0020 REQ "Repeated-Failure Stop") |
| 7 | Issue-dependency analysis (per SPEC-0015 Layer 2) detects a cycle | Halt and surface the cycle's edges; do NOT attempt automatic break (SPEC-0020 REQ "Dependency-Cycle Stop") |
| 8 | User interrupt (Ctrl-C / session close / canceling the `schedule` task via `manage_task`) | Drain in-flight workers (no new dispatch), release lock, emit final report, no half-states (SPEC-0020 REQ "User Interrupt Stop") |
| 9 | Lockfile holds a live PID under `--lock=skip` | Emit one-line skip note; do NOT increment counters (SPEC-0020 REQ "Lockfile Contention Skip"). `--lock=wait` blocks bounded by `max_minutes`; `--lock=force` fires the Force-Unlock gate. |
| 10 | Any prior `gates[]` entry recorded `answer == "stop"` | "Loop already stopped at gate {name} in iteration {N}"; release lock; do NOT increment counters (SPEC-0020 REQ "Prior-Gate-Stop Honor") |
| 11 | qmd unreachable for **2 consecutive** iterations | Halt with the ADR-0024 remediation message; the wrapped skill signals via stderr token `qmd-unreachable` OR exit code `EX_QMD_UNREACHABLE=78`; any successful iteration resets `qmd_failures_consecutive` to 0 (SPEC-0020 REQ "qmd-Unreachable Stop") |
| 12 | `dollars_estimate >= max_dollars` (and `max_dollars > 0`) | "Cost budget reached: \$X / \$Y"; `--max-dollars 0` disables the stop but `dollars_estimate` is still tracked (SPEC-0020 REQ "Cost Budget Stop") |

Condition #2 (terminal PR state) does NOT apply to `sdd-work` — it is an `sdd-review --loop --pr <N>` condition.

### qmd-unreachable detection protocol

The wrapped skill signals qmd-unreachable using either of these signals (per SPEC-0020 REQ "qmd-Unreachable Stop"):

1. **Stderr sentinel**: a line on stderr containing the literal token `qmd-unreachable` (per `{plugin-root}/references/qmd-helpers.md` § "Error Handling")
2. **Reserved exit code**: `EX_QMD_UNREACHABLE = 78` (matches BSD `sysexits.h` `EX_CONFIG`)

The loop reads exit status first; on non-zero, scans stderr for the sentinel as a fallback. Either signal is sufficient. On detection, increment `qmd_failures_consecutive`. On any successful iteration, reset to 0. On increment to 2, condition #11 trips.

### Gates

All gates are re-evaluated **on every tick** (per SPEC-0020 REQ "Gates Are Not Debounced Across Iterations") — the skill MUST NOT cache or reuse a prior iteration's answer to suppress a current iteration's gate. Each invocation is captured verbatim in the iteration's `gates[]` array per `{plugin-root}/references/loop-telemetry.md`.

In interactive sessions, prompt via `ask_question` (or plain text for simple yes/no). In non-interactive / unattended `schedule` runs where no user response is available, take the conservative default / stop condition (`continue` / `skip` / `no` / `stop` as documented) and record it in `gates[]` rather than hanging.

| Gate | Trigger | Prompt template | Options |
|------|---------|-----------------|---------|
| **Backlog Drift** | Unblocked-issue snapshot differs from the prior iteration's recorded snapshot | "Backlog changed since last iteration. Re-propose the next batch?" | `re-propose`, `continue`, `stop` |
| **Ambiguous Criteria** | Issue lacks `### Acceptance Criteria` OR section contains TBD/TODO markers | "Issue #{N} has ambiguous criteria. Skip, escalate, or proceed with my best interpretation?" | `skip`, `escalate`, `proceed`, `stop` |
| **Budget Escalation (80%)** | One or more active budgets cross 80% on this tick | "Approaching {budget(s)} ({used}/{total} each). Continue, raise ceiling(s), or stop?" — combined into a single prompt across all simultaneously-tripped budgets | `continue`, `raise`, `stop` |
| **Force-Unlock** | `--lock=force` AND lockfile is present | "Force-unlock previous iteration's lock? This may corrupt in-flight work." | `yes`, `no`, `stop` |
| **Repeated Failure** | Same issue/PR failed in two consecutive iterations with the same root cause | "Issue/PR #{N} failed twice with: {root-cause}. Skip, retry once more, or stop the loop?" | `skip`, `retry`, `stop` |
| **Resume-Divergence** (resume only) | A `tracked_prs[]` entry's `head_sha_at_iteration_end` does not match the live remote HEAD | "PR #{N} has diverged since the prior iteration crashed — re-attach, skip, or stop the loop?" | `re-attach`, `skip`, `stop` |

Note: the **Post-Feedback Merge** gate is an `sdd-review --loop` gate; it does NOT fire on the work side. Backlog-Drift is a work-side-only gate.

#### Constitution pre-emption (Ambiguous Criteria)

<!-- Governing: ADR-0037 (SDD Constitution) -->

The **Ambiguous Criteria** gate fires on a question the owner may already have answered. Before firing it, consult `{constitution}` (resolved in step 0a, and re-resolved on a tick that follows a `--resume`, since the file may have changed between runs):

- A rule whose decision answers the ambiguity, and which covers `work`: the gate does not fire. The worker implements under that rule and cites it in the PR body per worker step 2a and step 10. No `gates[]` entry is recorded, because the gate never fired — the citation, not a gate record, is the audit trail.
- The ambiguity appears under `## Always ask the owner`: the gate fires as documented, whatever else the rules say.
- Nothing matches: the gate fires exactly as SPEC-0020 REQ "Ambiguous-Acceptance-Criteria Gate" requires.

Rules resolve ambiguity. They never resolve a budget, lockfile, dependency-cycle, qmd-unreachable, or interrupt condition: every other gate and stop condition in this section is unaffected by a constitution.

#### Multi-budget batching (gate 80%)

When two or more budgets cross 80% in the same tick, the gate fires **once** with a combined message listing every tripped budget (per SPEC-0020 REQ "Budget-Escalation Gate"). When any budget reaches 100% in the same tick that another crosses 80%, the **100%-stop wins** (conditions 3 / 4 / 5 / 12 take precedence) and the gate is suppressed. Pseudocode in `docs/openspec/specs/loop-autonomous-mode/design.md` § Multi-budget 80% gate batching.

### Concurrency invariants

`sdd-work --loop` MUST NOT pick up an issue already labeled `in-progress` by a sibling iteration's worktree (per SPEC-0020 REQ "Concurrency Invariants for sdd-work"). The check happens during workable-issue discovery in each iteration, before dispatch. The iteration MUST NOT clear or contest the label — it skips the issue and picks the next one.

This invariant is independent of the lockfile (which scopes "is another *iteration* running?"). The label invariant scopes "is this *issue* already being implemented somewhere?".

### Final report

When the loop halts for any reason, the wrapped skill MUST emit a final report **before** lockfile release (per SPEC-0020 REQ "Final Report on Stop"). The report covers:

- The stop cause (single line, machine-readable name + human prose)
- Total iterations used / max
- Total PRs touched (deduplicated count) / max
- Total minutes elapsed / max
- Total dollars estimated / max
- List of every gate fired with its answer (across all iterations)
- Path to `.sdd/loop/work.budget.json` and `.sdd/loop/work.history.jsonl` for further inspection

The lockfile is released **after** the report is emitted so a stale-lock reaper on a subsequent tick sees a complete telemetry trail.

### Post-PR Chain

<!-- Governing: ADR-0030 (Post-PR Chain Pattern in sdd-work), ADR-0010 (bounded one-round invariant), ADR-0024 (qmd as Hard Dependency), SPEC-0020 REQ "Post-PR Chain Invocation", SPEC-0020 REQ "Chain Outcome Telemetry" -->

After each PR opened in an iteration, `sdd-work` invokes the post-PR chain — a bounded architectural review pass (`sdd-review`, exactly one round per ADR-0010) followed by a CI / conflict / review-comment maintenance pass via `sdd-respond` (or an inline CI-fix loop in the worker's worktree). The chain is unconditional within an iteration unless `--no-chain` or `--dry-run` is set (per SPEC-0020 REQ "Post-PR Chain Invocation"). It also runs on single-shot `sdd-work` invocations — not just under `--loop` — so single-PR sessions get the same autonomy benefit (per ADR-0030 sub-decision 1).

**This contract applies to both `--loop` and non-loop invocations** of `sdd-work`. In non-loop mode, the worker that opens a PR follows the same chain — and the per-PR `history.jsonl` line still records the chain outcome fields (per SPEC-0020 REQ "Chain Outcome Telemetry"; the file is single-line in non-loop mode rather than appended).

#### Chain sequence (per PR)

For each PR a worker opens in an iteration:

1. **Check `--no-chain`**. If set: log "Chain skipped for PR #{N} (--no-chain)"; record `chain_invoked: false` in the iteration's `history.jsonl` line; **omit** `review_outcome`, `respond_invoked`, and `respond_invocation_status` (per SPEC-0020 REQ "Chain Outcome Telemetry"); proceed to next PR (or exit iteration body).
2. **Check `--dry-run`**. If set: log "Would invoke sdd-review on PR #{N}, then sdd-respond / inline CI-fix loop"; record `chain_invoked: false`; omit the per-stage fields; proceed.
3. **Invoke `sdd-review`** on PR #{N} (reading `{plugin-root}/skills/sdd-review/SKILL.md` or delegating via `invoke_subagent`), scoped to exactly one architectural round (ADR-0010 invariant):
   - Reviewer evaluates the PR diff against acceptance criteria
   - If `REQUEST_CHANGES`: responder addresses, reviewer re-evaluates within the same round
   - Round closes with one of four outcomes: `"approve"`, `"changes-requested"` (resolved in round), `"needs-human"`, or `"errored"` (qmd / infrastructure failure)
4. **Branch on review outcome**:

   | Outcome | Behavior |
   |---------|----------|
   | `"approve"` | Proceed to step 5 (`sdd-respond` / inline CI-fix stage) |
   | `"changes-requested"` (resolved in round) | Proceed to step 5 |
   | `"needs-human"` | Apply the `needs-human-follow-up` label to PR #{N}; proceed to step 5 (CI flakes and merge conflicts can still be addressed independently of the architectural concern) |
   | `"errored"` | Apply the `chain-failed-pre-autofix` label to PR #{N}; **skip** step 5; record `respond_invoked: false`; **omit** `respond_invocation_status` (per SPEC-0020 REQ "Post-PR Chain Invocation"); proceed to next PR. The user can rerun `sdd-review` after fixing the infrastructure issue (e.g., qmd unreachable per ADR-0024). |

5. **Run `sdd-respond` / inline CI-fix loop** on PR #{N}:
   - Check CI status, merge conflicts, and any remaining review comments using the tracker CLI (`gh`, `glab`, `tea`) or connected MCP tools.
   - If the PR is clean (green CI, no unresolved comments, no merge conflicts): record `respond_invoked: false`, `respond_invocation_status: "skipped"` and proceed to the next PR.
   - Otherwise, invoke `sdd-respond` (reading `{plugin-root}/skills/sdd-respond/SKILL.md` or running an inline CI-fix loop directly inside the PR's existing worktree under `.sdd/worktrees/{branch-name}`) to address failing checks, rebase/resolve conflicts, or reply to comments — bounded so it does not spin indefinitely.
   - On accepted/completed invocation: record `respond_invoked: true`, `respond_invocation_status: "accepted"` (or `"completed"` when finished synchronously).
   - On invocation error: record `respond_invoked: true`, `respond_invocation_status: "errored"`; emit a one-line warning. PR creation is NOT blocked.
   - If CI checks are still pending after fixes are pushed, do NOT spin on `sleep`: offer or use Antigravity's `schedule` tool for a follow-up check if `--loop` is active, otherwise report that CI is re-running.

6. **Telemetry**. The iteration's `history.jsonl` line records the four chain fields per the canonical schema in `{plugin-root}/references/loop-telemetry.md`:

   ```json
   {
     "chain_invoked": true,
     "review_outcome": "approve",
     "respond_invoked": true,
     "respond_invocation_status": "accepted"
   }
   ```

   In non-loop mode, the same fields are still emitted (a non-loop `sdd-work` writes a single-line `history.jsonl` for that invocation; this is the trade documented in ADR-0030 sub-decision 6 to keep telemetry shape uniform).

#### Failure modes (summary)

| Failure | Behavior |
|---------|----------|
| User passed `--no-chain` | Skip both stages; record `chain_invoked: false` and omit per-stage fields. Legacy "open PR, stop" behavior. |
| User passed `--dry-run` | Log "would invoke" for both; skip both stages; record `chain_invoked: false`. |
| `sdd-review` returns `"approve"`, `"changes-requested"` (resolved in round), or `"needs-human"` | Proceed to `sdd-respond` / inline CI-fix loop |
| `sdd-review` returns `"errored"` (qmd unreachable per ADR-0024 sub-decision 2, or other infrastructure failure) | Apply `chain-failed-pre-autofix` label; skip `sdd-respond`; record `respond_invoked: false`; omit `respond_invocation_status` |
| PR has no failing checks, conflicts, or unresolved comments | Skip fix edits; record `respond_invoked: false`, `respond_invocation_status: "skipped"` |
| `sdd-respond` / inline CI-fix loop errors | Record `respond_invocation_status: "errored"`; one-line warning; PR NOT blocked. |

#### Concurrency under `--loop`

Each loop iteration's per-PR chain is a self-contained unit (per ADR-0030 sub-decision 5). When a worker opens N PRs in parallel within a single iteration, the chain runs once per PR, in parallel across workers (one chain per PR). The chain invocations are NOT serialized across the workers in a single iteration.

ADR-0028's gates (backlog drift, ambiguous criteria, budget escalation, force-unlock, repeated failure) fire **before** the chain — they decide whether to *start* the iteration. Once an iteration runs and a PR is opened, the chain is unconditional within that iteration unless `--no-chain` is set. There is no per-PR gate that interposes between PR creation and `sdd-review`; the architectural review is the bounded round (ADR-0010), and the post-feedback-merge gate (`sdd-review --loop` only) is the only human-mediated checkpoint that can pause the chain's eventual merge path.

#### Cost accounting

Each chain stage is tracked separately when delegated (per ADR-0030 sub-decision 6). `sdd-work` does **not** double-count `sdd-review`'s or `sdd-respond`'s tokens against its own budget; those costs accrue under the invoked skill's accounting. What `sdd-work` records in `history.jsonl` is the *event* of invocation (`chain_invoked`, `review_outcome`, `respond_invoked`) so users correlating cost spikes after the fact can map them back to the iteration that opened the PR. The chain is therefore visible in telemetry as an event but not as a token line item.

#### Why this preserves ADR-0010

`sdd-review` is invoked **exactly once** by `sdd-work` per PR (per chain invocation). The chain does NOT loop `sdd-review`. A second architectural round on the same PR is forbidden by ADR-0010 and forbidden here. If the user wants another round, they invoke `sdd-review` directly (or, under `--loop`, the next scheduled `sdd-review --loop` tick does its own one round on that PR).

### Resume

`--resume` recovers state from the most recent `history.jsonl` line per `{plugin-root}/references/loop-telemetry.md` § Resume Contract. Counters are restored; gate evaluations are recomputed; the lockfile is treated as stale per the PID-liveness rule; `tracked_prs[]` and `active_worktrees[]` are reconciled by SHA equality with no external probing substituted.

### Telemetry

Every iteration appends a line to `.sdd/loop/work.history.jsonl` and emits the stdout status block. Skipped ticks (lockfile contention) MUST also append a line with `outcome: "skipped_lock"` and MUST NOT increment `iterations_used`. Schema details in `{plugin-root}/references/loop-telemetry.md`.

### Loop Mode Rules

- Pair `sdd-work --loop` with Antigravity's `schedule` tool for tick cadence — the skill enforces only intra-iteration semantics
- MUST acquire the lockfile on entry, before any other work, per `{plugin-root}/references/loop-primitives.md` § Acquisition flow
- MUST evaluate PID liveness as the **sole** staleness signal; worktree presence and subagent state MUST NOT be consulted
- MUST persist the budget atomically (write-temp + rename) on every tick
- MUST record active ceilings on first write so `--resume` cannot silently widen them
- MUST deduplicate `prs_touched` (a PR re-touched across iterations counts once)
- MUST emit the stdout status block on every iteration including skipped ticks
- MUST append a `history.jsonl` line on every iteration including skipped ticks
- MUST NOT increment `iterations_used` for a skipped tick
- MUST NOT cache or reuse a prior iteration's gate answer; every gate is re-evaluated on every tick
- MUST refuse to start an iteration when any prior `gates[]` entry recorded `answer == "stop"` (condition #10)
- MUST NOT pick up issues labeled `in-progress` by a sibling iteration's worktree (concurrency invariant)
- MUST signal qmd unreachability via stderr token `qmd-unreachable` OR exit code `EX_QMD_UNREACHABLE=78` (the wrapped skill emits; the loop layer detects)
- MUST emit the final report **before** releasing the lockfile on any halt path
- MUST invoke the post-PR chain (per "Post-PR Chain" above) for every PR opened in an iteration unless `--no-chain` or `--dry-run` is set
- The post-PR chain MUST also run on **non-loop** `sdd-work` invocations (single-shot mode); the chain is not gated by `--loop` (per ADR-0030 sub-decision 1)
- The chain MUST invoke `sdd-review` exactly once per PR per chain invocation (preserves ADR-0010's bounded one-round invariant)
- WHEN `sdd-review` exits with `review_outcome: "errored"` THEN MUST apply the `chain-failed-pre-autofix` label, MUST NOT invoke `sdd-respond`, and MUST omit `respond_invocation_status` from the per-iteration telemetry
- WHEN `sdd-review` exits with `"needs-human"` THEN MUST apply the `needs-human-follow-up` label AND proceed to `sdd-respond` / inline CI-fix loop (CI / conflicts may be resolved independently)
- The `sdd-respond` / inline CI-fix stage MUST be bounded and non-blocking on pending CI — do NOT spin on `sleep`; use Antigravity's `schedule` tool for follow-up checks when needed
- The chain MUST NOT be double-counted in `sdd-work`'s budget — costs of `sdd-review` and `sdd-respond` accrue under their own skill accounting; `sdd-work` records only the invocation events in `history.jsonl`
