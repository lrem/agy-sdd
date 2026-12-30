<!-- Governing: ADR-0017 (Parallel Agent Coordination), SPEC-0015 -->

# Parallel Coordination Reference

Load individual sections of this reference on demand from `sdd-plan`, `sdd-work`, and `sdd-review` when planning multi-story sprints, building sibling PR manifests, or computing topological merge order. Single-issue or read-only sessions do not need to load this file.

## Foundation Story Detection

<!-- Governing: ADR-0017 (Parallel Agent Coordination), SPEC-0015 REQ "Foundation Story Detection" -->

Algorithm for identifying shared code across stories during `sdd-plan` requirement grouping. This pattern prevents duplicate implementations by extracting shared types, packages, and helpers into dedicated foundation stories that merge before feature work begins.

### When to Apply

Run this analysis after grouping requirements into stories (step 5.2 of `sdd-plan`) and before creating issue bodies. It applies to any sprint with 2+ stories.

### Algorithm

1. **Extract planned artifacts per story.** For each story, list the types, structs, interfaces, helper functions, config fields, and packages it will need to create or modify. Derive these from:
   - The spec requirements assigned to the story
   - The existing codebase (use `run_command` with `rg` / `grep` to find current definitions)
   - The design.md architecture description (file paths, component references)

2. **Build a cross-reference matrix.** Create a mapping of `artifact → [stories that need it]`. Any artifact needed by 2+ stories is a **shared dependency**.

3. **Cluster shared dependencies into foundation stories.** Group related shared artifacts into coherent foundation stories:
   - **Type cluster**: Shared structs, interfaces, and their associated methods → one foundation story (e.g., "Extract PublicLink type and store interface")
   - **Helper cluster**: Shared utility functions and HTTP clients → one foundation story (e.g., "Extract shared LLM client package")
   - **Config/wiring cluster**: When multiple features need new config fields in the same struct or new route registrations in the same file → one "wiring story" that stubs all fields and routes (e.g., "Stub config fields and route registration for sprint N")

4. **Label and order.** Each foundation story gets:
   - The `foundation` label (color: `#D4A017`, using try-then-create pattern)
   - Dependency declarations: `blocks: #X, #Y, #Z` for each feature story that depends on it
   - Schedule position: foundation stories are placed first in the sprint backlog

5. **Output the dependency graph.** Show the user which feature stories depend on which foundation stories, using a visual format:
   ```
   Foundation → Feature dependencies:
     #281 [foundation] Extract shared types → blocks #283, #284, #285
     #282 [foundation] Stub config + routes → blocks #283, #286
   ```

### Edge Cases

- **Single-story sprints**: Skip foundation detection (no cross-story sharing possible).
- **No shared artifacts detected**: Report "No shared dependencies found — all stories are independent." and proceed without foundation stories.
- **Circular dependencies among shared artifacts**: Merge related artifacts into a single foundation story rather than creating circular foundation dependencies.

## Hotspot Analysis

<!-- Governing: ADR-0017 (Parallel Agent Coordination), SPEC-0015 REQ "Hotspot Analysis" -->

Algorithm for analyzing recent git history to identify files that are frequent sources of merge conflicts. Files modified by a high percentage of recent PRs are classified as "hotspots," and stories touching them are serialized to prevent parallel modification.

### When to Apply

Run this analysis during `sdd-plan` after requirement grouping and foundation story detection, before making parallelization decisions. It is most valuable for projects with active parallel development.

### Algorithm

1. **Gather recent merge history.** Use two windows and take the larger result set:
   ```bash
   # Last 50 merge commits
   git log --name-only --pretty=format:"---COMMIT---" --merges -50
   # Last 30 days of merge commits
   git log --name-only --pretty=format:"---COMMIT---" --merges --since="30 days ago"
   ```

2. **Parse PR file modifications.** Split the output by `---COMMIT---` delimiter. For each merge commit, collect the list of modified files. Ignore empty entries and the delimiter line itself.

3. **Calculate per-file frequency.** For each file that appears in any merge commit:
   - Count the number of distinct merge commits (PRs) that modified it
   - Calculate: `frequency = count / total_merge_commits * 100`

4. **Apply hotspot threshold.** The default threshold is **50%**. Check for an override:
   - Read the active project memory file (`AGENTS.md`, `GEMINI.md`, or `CLAUDE.md`) `## SDD Configuration` section for `hotspot-threshold: N%`
   - If present, use that value instead of 50%

   Files with `frequency > threshold` are classified as **hotspot files**.

5. **Report hotspots.** Display findings to the user:
   ```
   ### Hotspot Analysis (threshold: 50%)
   - `cmd/server/main.go` — 7/10 PRs (70%) — HOTSPOT
   - `internal/config/config.go` — 6/10 PRs (60%) — HOTSPOT
   - `internal/store/store.go` — 3/10 PRs (30%) — below threshold
   ```

6. **Apply serialization constraints.** For each story that modifies a hotspot file:
   - Mark the story with a serialization constraint
   - Add a `### Serialization Constraint` section to the issue body:
     ```markdown
     ### Serialization Constraint
     This story modifies hotspot file(s) and MUST NOT run in parallel with other stories touching the same file(s):
     - `cmd/server/main.go` (70% of recent PRs)
     ```
   - In the dependency graph, chain hotspot-touching stories sequentially rather than scheduling them for parallel execution

7. **Handle no-hotspot case.** If no files exceed the threshold, report: "No hotspots detected — stories will be parallelized based on dependency analysis alone." and apply no serialization constraints.

### Configuration

The following settings can be placed in the project memory file (`AGENTS.md`, `GEMINI.md`, or `CLAUDE.md`) under `## SDD Configuration`:

```markdown
## SDD Configuration

- **Hotspot threshold**: 40%
- **Max parallel agents**: 4
```

The hotspot threshold accepts integer values from 1-100 representing the percentage of recent PRs that must touch a file for it to be classified as a hotspot. Lower values are more conservative (more files flagged); higher values are more permissive.

## Pre-Flight PR Awareness

<!-- Governing: ADR-0017 (Parallel Agent Coordination), SPEC-0015 REQ "Pre-Flight PR Awareness" -->

Algorithm for building a sibling PR manifest and maintaining live awareness across parallel worker agents. This pattern prevents duplicate types, overlapping file modifications, and wasted rebases by giving each agent visibility into what siblings are doing.

### When to Apply

Run this before dispatching worker agents in `sdd-work` (after spawning subagents, before worktree assignment). The manifest is built once by the lead, injected into each worker's context, and then kept current via live `send_message` updates.

### Algorithm

1. **Query the tracker for open PRs and pre-PR sibling work.** Use the PR Search by Spec pattern (or `gh pr list --state open --json number,title,headRefName,body,url,labels --limit 50`) to find open PRs from current and prior `sdd-work` runs. Also check concurrent `in-progress` issues (`gh issue list --label in-progress --json number,title,body --limit 50`) and `git worktree list` entries so pre-PR sibling edits are surfaced before a PR exists.

2. **For each open PR or pre-PR sibling, extract:**
   - PR number (or `in-progress (no PR yet)`) and associated issue number
   - Files modified (`gh pr diff {number} --name-only`; GitLab: `glab api --hostname {host} projects/{encoded-path}/merge_requests/{number}/diffs --paginate --output ndjson | jq -r .new_path`, per `references/tracker-gitlab.md`). For `in-progress` issues without an open PR, extract likely/claimed paths from the issue body (`### Serialization Constraint`, file lists) and, when a linked sibling worktree is readable locally, `git -C {sibling-worktree} diff --name-only`.
   - New types, structs, interfaces, or shared helpers introduced (scan the diff for type/struct/interface/class/function definitions)
   - Current status (in-progress (no PR yet), draft, ready for review, approved, merged)

3. **For each foundation PR (labeled `foundation`), extract shared artifacts:**
   - Types and interfaces defined
   - Helper functions and utilities
   - The file paths where they live
   - Whether the PR is merged (artifacts available on main) or in-progress (artifacts available on the branch)

4. **Build the Sibling PR Manifest.** Structure the manifest as three sections:

   ```
   ### Sibling PR Manifest

   #### Files Currently Being Modified by Siblings — AVOID modifying
   - `internal/handlers/params.go` — PR #283 (issue #42)
   - `internal/store/link_store.go` — PR #281 (issue #40, foundation)

   #### Shared Types Available — IMPORT, do NOT recreate
   - `PublicLink` struct in `internal/store/link_store.go` — from PR #281 (merged, on main)
   - `ParseIntParam()` in `internal/handlers/params.go` — from PR #283 (in-progress, import after merge)

   #### In-Progress Sibling PRs
   | PR | Issue | Branch | Files Modified | Status |
   |----|-------|--------|---------------|--------|
   | #283 | #42 | feature/42-param-helpers | params.go, errors.go | in-progress |
   | #284 | #43 | feature/43-link-api | link_handler.go | in-progress |
   ```

5. **Inject the manifest into each worker's context** when dispatching work (step 9.4 of `sdd-work`).

### Live Updates via `send_message`

The static manifest is a snapshot. Workers keep it current by broadcasting updates per the **Worker Communication Protocol** (above):

- **FILE_CLAIM**: Before modifying any file, broadcast `FILE_CLAIM: #{issue} claiming {file-path}`. Siblings receiving this update their local manifest's "Files Currently Being Modified" section.
- **TYPE_CREATED**: After creating a new type, struct, interface, or shared helper, broadcast `TYPE_CREATED: #{issue} created {TypeName} in {file-path}`. Siblings receiving this add it to their "Shared Types Available" section and MUST import rather than recreate.
- **AVAILABILITY**: When a foundation or sibling PR merges, the lead broadcasts `AVAILABILITY: PR #{number} merged — {artifact list} now on main`. Workers receiving this know the types are available directly from main and file avoidance directives for those files are lifted.
- **CONFLICT_ALERT**: If a worker needs a file already claimed by a sibling, it sends `CONFLICT_ALERT: #{issue} also needs {file-path}` and waits for lead coordination.

### Edge Cases

- **No open sibling PRs**: If there are also no other `in-progress` issues or active sibling worktrees, the manifest is empty and workers operate independently. Live broadcasting still applies for new claims during the session.
- **Pre-PR `in-progress` sibling**: List its issue/branch/worktree and any declared or modified paths under "Files Currently Being Modified" with status `in-progress (no PR yet)` so collisions are caught before either branch opens a PR.
- **Foundation PR not yet merged**: Types are listed as "in-progress" — workers should plan to import from the expected location once merged, and avoid recreating.
- **Stale manifest**: If a worker detects that a claimed file has been merged and released, it should treat the file as available for modification (file avoidance is lifted).

## Topological Merge Ordering

<!-- Governing: ADR-0017 (Parallel Agent Coordination), SPEC-0015 REQ "Topological Merge Ordering" -->

Algorithm for computing the optimal merge order for a batch of sprint PRs based on file overlap analysis. Merging in the right order minimizes rebase churn, merge conflicts, and wasted reviewer effort.

### When to Apply

Run this after all PRs in a `sdd-work` batch are ready (status `in-review`), before merging begins. Also applicable in `sdd-review` when processing a batch of sprint PRs.

### Algorithm

1. **Collect PR file lists.** For each open PR in the batch:
   ```bash
   gh pr diff {number} --name-only
   # GitLab (`references/tracker-gitlab.md`):
   # glab api --hostname {host} projects/{encoded-path}/merge_requests/{number}/diffs --paginate --output ndjson | jq -r .new_path
   ```
   Store as `PR#{number} → Set<file-path>`.

2. **Build a file overlap graph.** For each pair of PRs (A, B):
   - Compute `overlap = files(A) ∩ files(B)`
   - If `overlap` is non-empty, record an edge `A ↔ B` with the overlapping files as the edge weight

3. **Classify PRs into tiers:**

   - **Tier 0 (isolated)**: PRs with zero overlap with any other PR. These can merge in any order, or in parallel.
   - **Tier 1 (foundation)**: PRs labeled `foundation` that have dependents. These merge after Tier 0.
   - **Tier N (dependent)**: PRs that overlap with Tier N-1 PRs. These merge after their overlap predecessors and rebase first.

4. **Within each tier, apply secondary ordering:**
   - Fewer modified files first (smaller PRs merge earlier — less rebase surface)
   - Foundation PRs before feature PRs at the same tier
   - If two PRs overlap only with each other, the one with fewer total files goes first

5. **Detect circular dependencies.** If the overlap graph contains a cycle (A overlaps B, B overlaps C, C overlaps A, and ordering constraints create a cycle):
   - Report the cycle to the user: "Circular file dependency detected between PRs #X, #Y, #Z (all modify {files}). Please specify merge order."
   - Do NOT proceed with merging the cycle until the user resolves it

6. **Report the merge order to the user before merging:**

   ```
   ### Merge Order

   | Order | PR | Issue | Overlapping Files | Action |
   |-------|----|-------|-------------------|--------|
   | 1 | #142 | #42 Isolated feature | (none) | Merge |
   | 1 | #145 | #45 Another isolated | (none) | Merge |
   | 2 | #141 | #41 Foundation types | main.go, sync.go | Merge (dependent PRs rebase once at their own turn) |
   | 3 | #143 | #43 Depends on #141 | sync.go | Rebase, then merge |
   | 4 | #144 | #44 Touches everything | main.go, sync.go, generator.go, config.go | Rebase, then merge |

   Proceed with this merge order? (Y/n)
   ```

   In unattended `sdd-work --loop` runs, skip the interactive confirmation (`Proceed with this merge order? (Y/n)`) and PR stacking prompts — execute tier-ordered merges automatically and hold only file-overlap cycles with `needs-human-follow-up` (updating their `tracked_prs[].review_outcome` to `"needs-human"`, `respond_invoked: false`, `respond_invocation_status: "skipped"`, and never recording an unregistered `gates[]` entry).

7. **Execute the merge sequence:**

   1. Merge all **clean** `APPROVE` + green-CI non-draft **Tier 0** (isolated) PRs in parallel using **head-SHA-guarded merges** against `{reviewed_head_sha}` (`--match-head-commit` / `.head.sha` / `--sha`; skip draft/`isDraft`, `BLOCKED`, and non-`APPROVE` PRs; on a race push, abort unmerged without retrying unguarded and record `review_outcome: "interrupted"`). Route any **base-conflicted** Tier 0 PR (conflicted against `origin/{default-branch}`) through Step 7.2's single explicit-lease rebase + cold `sdd-review --no-merge` + head-SHA-guarded merge flow. **Do not rebase remaining non-conflicted PRs after Tier 0 merges.**
   2. Walk all remaining non-Tier-0 `APPROVE` + green-CI non-draft PRs **sequentially** in topological tier + Step 4 secondary order. Immediately before each PR's own merge turn:
      - If `>= 1` earlier overlapping PR in the batch merged since `{reviewed_head_sha}` **OR** the PR is conflicted against `origin/{default-branch}` (Step 4/5 defers base-branch conflict rebasing to Step 11a whenever Step 11a is active so each PR rebases at most once per tick), rebase **at most once** onto `origin/{default-branch}`:
        - Under `--loop`, pre-check wall-clock/dollar ceilings (`"interrupted"` if exhausted) and reserve/settle a fresh unshared share if `max_dollars > 0`.
        - **Pre-rebase guard**: verify `{worktree-path}` has empty `git status --porcelain -unormal`, no active sequencer operation, and `HEAD == {reviewed_head_sha}` (if dirty, mid-sequencer, or wrong local HEAD, do NOT rebase — preserve untouched and hold as `"needs-human"` + `needs-human-follow-up`).
        - Run:
          ```bash
          git -C {worktree-path} fetch origin {default-branch}
          git -C {worktree-path} rebase origin/{default-branch}
          ```
        - On rebase conflict: run `git -C {worktree-path} rebase --abort`, preserve the worktree, apply `needs-human-follow-up`, update `tracked_prs[].review_outcome` to `"needs-human"` (`respond_invoked: false`, `respond_invocation_status: "skipped"`), and continue to the next PR.
        - Force-push with an **explicit lease pinned to `{reviewed_head_sha}`** and detached-safe refspec (in Step 6a Cases 2–4, refresh `sdd-last-synced-sha` and `<git-common-dir>/sdd-last-synced/<sha256>` for `new_head_sha`):
          ```bash
          git -C {worktree-path} push --force-with-lease=refs/heads/{branch-name}:{reviewed_head_sha} origin HEAD:refs/heads/{branch-name}
          ```
          If the lease fails because remote HEAD moved, rewind `{worktree-path}` via `git -C {worktree-path} reset --hard {reviewed_head_sha}` (safe because clean `HEAD == {reviewed_head_sha}` was verified pre-rebase) and keep `head_sha_at_iteration_end = {reviewed_head_sha}` before recording `review_outcome: "interrupted"` so `unpushed_count` remains `0` for next-tick Step 6a sync.
        - Wait for CI and invoke cold two-stage `sdd-review --no-merge` on `new_head_sha` (passing `--no-merge` preserves Step 4 sequential order; never merge an unreviewed rebased SHA). If that post-rebase review returns red-CI `"blocked-ci"`, convert directly to `review_outcome: "needs-human"` + `needs-human-follow-up` (ineligible for a pre-review CI-fix pass per the same-tick post-rebase predicate).
      - Once `APPROVE` + green CI holds on `{current_reviewed_head_sha}`, execute the **head-SHA-guarded merge** against `{current_reviewed_head_sha}` (race push → `"interrupted"`).

### PR Stacking

Interactive-only — unattended `sdd-work --loop` runs skip stacking prompts and follow sequential tier-ordered merge/rebase/re-review.

When two PRs have a direct dependency (PR B requires types or changes introduced by PR A), offer PR stacking instead of sequential merge-then-rebase:

- **Detection**: PR B's issue body declares `Depends on #{A's issue}`, AND they share modified files
- **Offer**: "PR #B depends on PR #A. Stack #B on top of #A's branch to avoid rebase conflicts? (Y/n)"
- **If accepted**: Create B's branch from A's branch instead of main. When A merges, B only needs a rebase onto main (not a conflict resolution).
- **If declined**: Proceed with normal sequential merge ordering

### Edge Cases

- **Single PR in batch**: Skip ordering — merge directly.
- **All PRs are isolated**: Report "All PRs are independent — merging in parallel is safe." Merge all.
- **Rebase failure**: Preserve the worktree, report the conflicting files, and continue with other PRs. The failed PR can be fixed manually.
- **PR already merged**: Skip it in the ordering and treat its files as part of main for overlap analysis of remaining PRs.
