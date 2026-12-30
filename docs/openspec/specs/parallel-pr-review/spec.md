---
status: approved
date: 2026-12-28
implements: [ADR-0010, ADR-0037, ADR-0038, ADR-0039]
requires: [SPEC-0007, SPEC-0014, SPEC-0015, SPEC-0019]
---

# SPEC-0009: Parallel PR Review and Response

## Graph Edges

- **Implements:** ADR-0010 — Parallel PR review and response pair orchestration, worktree reuse, and epic closure
- **Implements:** ADR-0037 — Constitution rule-citation verification during PR review
- **Implements:** ADR-0038 — Antigravity-native tool, subagent, and project memory conventions
- **Implements:** ADR-0039 — Two-stage PR review separating a cheap SDD ritual gate from an iterative cold-context adversarial bug catcher
- **Requires:** [SPEC-0007](../sprint-planning/spec.md) — Tracker detection flow and epic/story structure
- **Requires:** [SPEC-0014](../markdown-native-config-and-workspace/spec.md) — Markdown-native configuration and workspace artifact path resolution
- **Requires:** [SPEC-0015](../parallel-agent-coordination/spec.md) — Zero-tolerance conflict-marker CI gate
- **Requires:** [SPEC-0019](../qmd-native-skills/spec.md) — Tier 4 issues sync, `qmd` missing-reference retrieval, and Tier 1 merge updates

## Overview

`sdd-review` automates the PR review-and-merge cycle for PRs produced by `sdd-work` (or targeted explicitly by PR number) using adaptive reviewer-responder pairs. Building on ADR-0010 and updated by ADR-0039, each PR passes through two separate cold-context reviewer roles:

1. **Stage 1 — SDD Ritual Reviewer** (cheap model tier, default `flash`): handles CI verification, spec acceptance criteria, governing ADR compliance, `qmd` missing-reference checks, constitution citation verification (ADR-0037), and cross-artifact ripple analysis, gating Stage 2 until `CLEAN` (up to `Max Rounds`, default `10`).
2. **Stage 2 — Adversarial Bug Catcher** (SDD-free frontier tier, system-scope defect analysis — defaulting to **`carbon-then-claude-code`**: Phase 2a `Gemini Carbon (High)` convergence up to `Max Rounds`, followed by Phase 2b headless Claude Code Opus with High effort via bundled `{plugin-root}/scripts/sdd-bug-catcher.py run` up to `Bug Catcher Opus Max Rounds`, default `3`; single-backend `claude-code`, `carbon`, and `inherit` remain selectable): starts from the PR diff and judges the *resulting system* (including unchanged lines that conflict with or defeat the change), iterating with the Responder until zero defects remain, followed by a conditional cheap Stage 1 ripple check when Stage 2 pushed fix commits.

All tracker review submissions, Responder dispatches, merges, Tier 1 index updates, and parent epic closures are owned by the `sdd-review` lead. See ADR-0010, ADR-0037, ADR-0038, and ADR-0039.

## Requirements

### Requirement: PR Discovery and CLI Flags

`sdd-review` SHALL accept a `SPEC-XXXX` identifier, explicit PR numbers, or no target argument to select open PRs for review. Artifact paths SHALL be resolved using the Artifact Path Resolution pattern from SPEC-0014 (honoring `--module <name>`). During discovery, `sdd-review` SHALL fetch each PR's head commit SHA, base branch name (`baseRefName` on GitHub; `.base.ref` on Gitea; `.target_branch` on GitLab), and cross-repository fork status alongside branch metadata (`headRefOid` and `isCrossRepository` on GitHub; `.head.sha`, `.head.ref`, and `.head.repo == null or .head.repo.id != .base.repo.id` on Gitea; `.sha // .diff_refs.head_sha` [synchronous `.sha` primary since `diff_refs` is absent on `mr list` and async-null right after MR creation/push], `.source_branch`, and `.source_project_id != .target_project_id` on GitLab).

When invoked with the following flags, `sdd-review` SHALL override project memory file configuration for that run:

| Flag | Default / Source | Purpose |
|------|------------------|---------|
| `--pairs N` | `Review > Max Pairs` (default `2`) | Maximum concurrent reviewer-responder pairs |
| `--backend {carbon-then-claude-code\|claude-code\|carbon\|inherit}` | `Review > Bug Catcher Backend` (default `carbon-then-claude-code`) | Stage 2 Adversarial Bug Catcher backend |
| `--max-rounds N` | `Review > Max Rounds` (default `10`) | Per-stage round cap before prompting the user |
| `--opus-max-rounds N` | `Review > Bug Catcher Opus Max Rounds` (default `3`) | Phase 2b Opus round cap under `carbon-then-claude-code` (`>= 1`; ignored on single-phase backends) |
| `--max-round-usd X` | `Review > Bug Catcher Max Round USD` (default `5.00`) | Per-round `--max-budget-usd` cap under `--loop` (`min(cap, remaining_share_usd)`; `0` disables) |
| `--bug-catcher-timeout N` | `Review > Bug Catcher Timeout Minutes` (default `15`) | Per-invocation wall-clock timeout for `claude -p` |
| `--ci-wait-minutes N` | `Review > CI Wait Minutes` (default `10`) | Bounded wait for pending CI checks before returning `blocked-ci` |
| `--no-merge` | off | Approve PRs without merging |
| `--dry-run` | off | Preview target PRs and pair assignments with zero side effects |
| `--module <name>` | none | Resolve artifact paths relative to the named workspace module |

Autonomous `--loop` flags (`--loop`, `--pr`, `--max-iterations`, `--max-prs`, `--max-minutes`, `--max-dollars`, `--lock`, `--resume`, `--budget-file`) are governed by [SPEC-0020](../loop-autonomous-mode/spec.md).

#### Scenario: Discovery by spec number

- **WHEN** a user runs `sdd-review SPEC-0003`
- **THEN** the skill SHALL search for open PRs whose branch names match the spec's issue branch patterns (e.g., `feature/{N}-{slug}`) or whose bodies reference `SPEC-0003`, and SHALL include all matching PRs in the review queue

#### Scenario: Discovery by explicit PR numbers and CLI overrides

- **WHEN** a user runs `sdd-review 101 102 --backend carbon --max-rounds 6 --no-merge`
- **THEN** the skill SHALL fetch exactly PRs `#101` and `#102`, override the Stage 2 backend to `carbon`, cap each review stage at `6` rounds, and refrain from merging approved PRs

#### Scenario: No target argument provided

- **WHEN** a user runs `sdd-review` with no target argument (ignoring flags)
- **THEN** the skill SHALL enumerate available specs under `{spec-dir}/*/spec.md`, read each title, and use `ask_question` to let the user pick which spec's PRs to review

#### Scenario: No open PRs found

- **WHEN** no open PRs match the target
- **THEN** the skill SHALL inform the user and suggest running `sdd-work` to create PRs from planned issues

### Requirement: Tracker Detection

`sdd-review` SHALL detect the tracker using the Tracker Detection flow from SPEC-0007 and SPEC-0014, reading configuration from the active project memory file (`AGENTS.md`, then `GEMINI.md`, then `CLAUDE.md`) and MUST NOT read `.claude-plugin-design.json`. Only GitHub, GitLab, and Gitea are supported because PR/MR review APIs are required. `sdd-review` SHOULD prefer connected Antigravity MCP tools for the tracker when available and MUST fall back to `gh`, `glab`, or `tea` via `run_command`.

#### Scenario: Saved tracker in project memory file

- **WHEN** the active project memory file defines `### SDD Configuration` → `#### Tracker` for GitHub, GitLab, or Gitea and the tracker is reachable
- **THEN** the skill SHALL use that tracker without prompting

#### Scenario: Tracker lacks PR/MR support or is unavailable

- **WHEN** the configured tracker is Beads, Jira, or Linear, or no tracker is detected
- **THEN** the skill SHALL report that `sdd-review` requires a tracker with PR/MR support and exit without taking action

### Requirement: Pre-Review Gates and Context Loading

Before any Stage 1 or Stage 2 review runs, `sdd-review` SHALL execute the following gates and context loads:

1. **Zero-tolerance conflict-marker gate (SPEC-0015, lead-owned)**: When a pair begins **that PR's own** Pre-Review Gates, capture/refresh `{expected-head-sha}` from the tracker immediately before running this gate and Step 2 (so pushes made while queued behind earlier PRs are reviewed normally rather than falsely held as post-CI pushes). Fetch each target PR's full diff and run `python3 {plugin-root}/scripts/sdd-check-conflicts.py --diff -`. This gate MUST run first, before entry CI checks, architecture context loading, and Stage 1 dispatch, across every file in the diff — AND MUST be re-run after **every Responder push** before launching the next Stage 1, Stage 2, or ripple round or merging. Exit code `0` means clean; exit code `1` means conflict markers detected (flagging `<<<<<<<` and `>>>>>>>` unconditionally, and `=======` only when between a pair in the same file) — on entry, reject immediately with `review_outcome: "changes-requested"`, skipping Stage 1, Stage 2, and Responder; after a Responder push, route back to the Responder (within the 2-attempt post-push fix cap) and block approval/merge; exit code `2` MUST be treated as an input/diff error (`review_outcome: "errored"`, applying `chain-failed-pre-autofix` when the tracker API is reachable) and MUST NOT be treated as clean.
2. **Entry CI gate (lead-owned)**: Check status checks (`gh pr checks` / `statusCheckRollup`, Gitea commit status, or GitLab `head_pipeline.status`) **before** resolving the worktree or spawning Stage 1.
   - If checks are empty, inspect whether CI workflow files (`.github/workflows/*.{yml,yaml}`, `.gitlab-ci.yml`, `.gitea/workflows/*.{yml,yaml}`) or required branch-protection checks exist. If **none** exist, treat entry CI as passing immediately. If they **do** exist, poll every ~5s up to a **30-second check-registration grace window** (bounded within `CI Wait Minutes`); once checks register, wait up to `CI Wait Minutes`, or if zero checks register after the 30s grace window (e.g., path-filtered workflows not triggered by the diff), treat as non-triggered / passing.
   - If checks are pending/queued/in-progress, perform a bounded wait up to `Review > CI Wait Minutes` (default `10`, overridable via `--ci-wait-minutes N`; no unbounded sleep loops).
   - If checks remain pending past `CI Wait Minutes` OR fail on entry (before `sdd-review` pushes any commits), stop without spawning Stage 1, Stage 2, or `sdd-review`'s internal Responder and record `review_outcome: "blocked-ci"` (`ritual_rounds: 0`, `bug_catcher_rounds: 0`, `bug_catcher_backend: "skipped"`, `post_stage2_ripple_checked: false`).
3. **Tier 4 issues sync (SPEC-0019)**: Sync the `{repo}-issues` `qmd` collection subject to the 5-minute freshness window. On sync failure, the skill MUST emit a one-line warning and continue using live tracker queries rather than blocking review.
4. **Architecture context loading**: If a governing spec is specified or inferable from PR metadata, read `spec.md`, `design.md` (running Spec Pairing Validation per SPEC-0014), and referenced ADRs. If no spec can be inferred, proceed with general review and note in the report that spec compliance could not be verified.
5. **Constitution resolution (ADR-0037)**: Resolve `{constitution}` once per run per `shared-patterns.md` § "Constitution Resolution" and pass it only to Stage 1. If no constitution file exists, all constitution checks MUST be skipped silently with no prompt or mention in review output.
6. **Pre-Stage-1 worktree resolution (`{pr-worktree-path}`)**: Canonicalize `{lead-workspace}` and validate `{Base Dir}` **top-down** without bottom-up `isdir && !islink` ancestor guessing (so neither intermediate symlinked directories nor `..` segments in `{Base Dir}` can escape `{lead-workspace}`):
   - For a **relative** `Worktrees > Base Dir` (default `.sdd/worktrees/`): canonicalize only `{lead-workspace}` via `realpath`, strip at most one trailing `/` from `{Base Dir}` (keeping `{branch-name}` unstripped), reject empty, `.`, or `..` segments in both `{Base Dir}` and `{branch-name}`, and walk **top-down** from `<canonical-lead-workspace>` verifying every component of `{Base Dir}` and `{branch-name}` is not a symlink via `os.path.islink` / `[ -L ]` (never calling `realpath` on any path below `<canonical-lead-workspace>`).
   - For an **absolute** `Worktrees > Base Dir`: strip the leading `/` and at most one trailing `/` from `{Base Dir}` (keeping `{branch-name}` unstripped), reject empty, `.`, and `..` segments in both, and walk existing directory prefixes **top-down** from `/`, resolving via `realpath` only while searching for `<canonical-lead-workspace>`: as soon as any prefix's `realpath` equals `<canonical-lead-workspace>` OR the first non-existent component is reached, stop calling `realpath` and verify every remaining `{Base Dir}` component and every `{branch-name}` component up to `{target_path}` is not a symlink via `os.path.islink` / `[ -L ]` (handling OS/home symlinks such as `/tmp -> /private/tmp` and `/var/folders -> /private/var/folders` while **never calling `realpath` on `{target_path}` itself or on symlinked subdirectories inside `{lead-workspace}`**).
   Set `{target_path} = <canonical-base-dir>/{branch-name}` and use `lstat` / `os.path.lexists` (`[ -e "$p" ] || [ -L "$p" ]`) for all disk-existence and added-path collision checks so dangling symlinks are never missed. **Aliasing guard**: if `{target_path} == <canonical-lead-workspace>` (or is an ancestor of `<canonical-lead-workspace>`), **MUST NOT** enter `prunable` cleanup or Cases 2–4 — handle strictly as Case 1 if `{lead-workspace}` has `refs/heads/{branch-name}` checked out, else (detached or different branch) hold untouched as `needs-human` (and guard `Auto Cleanup` and post-Stage-2 `reset`/`clean` by `<canonical-pr-worktree-path> != <canonical-lead-workspace>` rather than `{pr-worktree-path} == {target_path}`):
   - **Cross-repository fork guard (before `git fetch origin`)**: Reject cross-repository fork PRs (`isCrossRepository == true` on GitHub, `.head.repo == null or .head.repo.id != .base.repo.id` on Gitea [guarding deleted-fork null `.head.repo`], `.source_project_id != .target_project_id` on GitLab) before fetching from `origin` or touching any worktree/ref (preventing fork branch-name collisions on `origin`, such as a fork's `main` matching `origin/main`). Apply `needs-human-follow-up` (when reachable), halt review on **that PR** with `review_outcome: "needs-human"` (`ritual_rounds: 0`, `bug_catcher_rounds: 0`, `bug_catcher_backend: "skipped"`, `post_stage2_ripple_checked: false`) noting fork PRs are unsupported on `origin`, and continue remaining PRs.
   - **Pre-fetch `prev_remote_sha`, non-clobbering SHA guard & fetch**: Serialize lead-owned Step 6 fetches in `{lead-workspace}` across concurrent pairs (preventing shared `.git/FETCH_HEAD` races and `refs/remotes/origin/{base-branch}.lock` contention). Before fetching, snapshot `prev_remote_sha = git -C {lead-workspace} rev-parse --verify --quiet refs/remotes/origin/{branch-name}` (empty if absent). `{expected-head-sha}` is initialized when starting that PR's own Step 1/2 Pre-Review Gates; after each successful Responder push in the pipeline, advance `{expected-head-sha}` to the pushed commit SHA (e.g., `git -C {pr-worktree-path} rev-parse HEAD` captured at push time) before any subsequent step 6 sync. Check `remote_head_sha` via `git -C {lead-workspace} ls-remote --heads origin refs/heads/{branch-name}` (exact ref bare first-field SHA) **before** updating `refs/remotes/origin/{branch-name}`. If `ls-remote` fails, returns empty/ambiguous output, OR `remote_head_sha != {expected-head-sha}` (catching post-CI pushes or missing refs), touch no worktree or local/remote-tracking ref (preserving `prev_remote_sha`), apply `needs-human-follow-up` (when reachable), halt review on **that PR** with `review_outcome: "needs-human"` (zeroed counters and `bug_catcher_backend: "skipped"` on initial pre-Stage-1 resolution; preserve cumulative `ritual_rounds`, `bug_catcher_rounds`, `bug_catcher_backend`, `fallback_reason`, and `post_stage2_ripple_checked` on mid-pipeline re-syncs), citing the failure or expected vs. fetched SHA, and continue remaining PRs. Once verified equal, run `git -C {lead-workspace} fetch --refmap="" origin refs/heads/{branch-name} +refs/heads/{base-branch}:refs/sdd/review-base/{pr-number}` (`--refmap=""` suppresses opportunistic `remote.origin.fetch` updates to `refs/remotes/origin/{branch-name}` so an aborted Case 1–4 guard never clobbers `prev_remote_sha`, and storing the base ref at per-PR integer ref `refs/sdd/review-base/{pr-number}` under shared `<git-common-dir>/refs/` lets linked worktrees read `{base-ref}...HEAD` directly without D/F conflicts, concurrent-pair races, or ever overwriting a stacked parent PR's `refs/remotes/origin/{base-branch}` tracking ref); verify `FETCH_HEAD == {expected-head-sha}` (re-holding untouched on race mismatch). Promote `git -C {lead-workspace} update-ref refs/remotes/origin/{branch-name} {remote_head_sha}` **only after** the Case 1–4 pre-sync guards and sync/worktree-add succeed (and write/refresh `{remote_head_sha}` in `{target_path}`'s per-worktree gitdir file `$(git -C {target_path} rev-parse --path-format=absolute --git-dir)/sdd-last-synced-sha` AND append/deduplicate `{remote_head_sha}` into a bounded newline-delimited list [last `64` SHAs] in the common gitdir per-branch file `$(git -C {lead-workspace} rev-parse --path-format=absolute --git-common-dir)/sdd-last-synced/<sha256("refs/heads/" + branch-name)>` [64-hex SHA-256 digest of `"refs/heads/" + {branch-name}` — immune to `/` path collisions, case-folding, sibling-workspace overwrites, and `worktree remove --force`] on every successful Case 2–4 Step 6 resolution — including Case 2's `HEAD == {remote_head_sha}` clean no-op path — and whenever a Responder pushes from `{target_path}`). Define `unpushed_count == 0` for a commit `<sha>` by running `git -C {lead-workspace} rev-list --count <sha> ^{remote_head_sha}` with optional negative exclusions appended independently whenever available (decoupled from one another so a pruned remote branch never suppresses `sdd-last-synced-sha`): append `^{prev_remote_sha}` when `prev_remote_sha` is non-empty (permitted in Cases 2–4 and stale `prunable` cleanup so clean force-pushed/rebased PR branches do not permanently wedge `rev-list`), and append `^{last_synced_sha}` (**in Cases 2, 3, and 4 AND stale `prunable` `{target_path}` cleanup — NEVER in Case 1**) for every non-empty SHA read from `{target_path}`'s per-worktree `sdd-last-synced-sha` (in Case 2 via `$(git -C {target_path} rev-parse --path-format=absolute --git-dir)/sdd-last-synced-sha`, or in `prunable` cleanup by matching `<git-common-dir>/worktrees/<id>/gitdir` — after stripping trailing whitespace/newlines and resolving relative contents against that `<git-common-dir>/worktrees/<id>` directory via lexical `normpath(join(entry_dir, raw_gitdir))` (handling Git 2.48+ `worktree.useRelativePaths=true`) — against `<porcelain-worktree-path>/.git`) **and** every SHA line in `<git-common-dir>/sdd-last-synced/<sha256("refs/heads/" + branch-name)>` (in Cases 2–4 and `prunable` cleanup) for which `git -C {lead-workspace} cat-file -e "${last_synced_sha}^{commit}"` exits `0` (preventing `git rev-list` exit `128` on GC-pruned SHAs, while untouched Case 4 → Case 2 / `prunable` → Case 3 review worktrees advance or clean up cleanly after a sibling linked worktree `W` force-pushes a rebase or remote branch deletion/prune, and genuine unpushed commits still yield `!= 0`). Also verify `remote_head_sha == {expected-head-sha}` before post-push Stage 1 or ripple rounds.
   - **Targeted single-worktree stale cleanup & broken/unregistered path guard**: Inspect `git -C {lead-workspace} worktree list --porcelain` (matching entries by canonicalized path) and **MUST NOT run global `git worktree prune`** (preserving unrelated temporarily-missing worktrees).
     - If `{target_path}` is registered `prunable` (and not `locked`), **either `detached` or attached to `refs/heads/{branch-name}`** (never attached to a different branch), missing on disk (`! lexists(target_path)`, i.e., `[ ! -e "$p" ] && [ ! -L "$p" ]`), AND `unpushed_count == 0` for `<registered-head-sha>`, first read any per-worktree `sdd-last-synced-sha` and unconditionally merge/append it (deduplicated, keeping last `64` SHAs) into `<git-common-dir>/sdd-last-synced/<sha256("refs/heads/" + branch-name)>` so `worktree remove` never destroys the last-synced record before entering Case 3, then remove only that entry via `git -C {lead-workspace} worktree remove --force <porcelain-worktree-path>` (passing the exact porcelain `worktree <path>` string).
     - Otherwise if `{target_path}` is registered `prunable` (still existing on disk per `lexists`, e.g., missing `.git` link file or dangling symlink where `git -C {target_path}` would walk up into `{lead-workspace}`, attached to a different branch than `refs/heads/{branch-name}`, OR missing/unreadable `HEAD`, OR non-zero/failed unpushed check), OR registered `locked` while missing on disk (`! lexists(target_path)`), OR unregistered while existing on disk (`lexists(target_path)`), preserve `{target_path}` untouched, apply `needs-human-follow-up` (when reachable), halt review on **that PR** with `review_outcome: "needs-human"` (zeroed counters on initial resolution; cumulative counters on mid-pipeline re-syncs), and continue remaining PRs.
   - If `{lead-workspace}` has `refs/heads/{branch-name}` checked out (e.g., `sdd-work` `N == 1` in-place linked worktree) — Case 1: **always** check `git -C {lead-workspace} status --porcelain -unormal` first (so `status.showUntrackedFiles=no` cannot hide untracked files) and verify no in-progress git operation (`rebase-merge`, `rebase-apply`, `MERGE_HEAD`, `CHERRY_PICK_HEAD`, `REVERT_HEAD`, or `BISECT_LOG` under `git -C {lead-workspace} rev-parse --path-format=absolute --git-dir`) is active, even when `HEAD` already equals `{remote_head_sha}`; if it exits non-zero, is non-empty, or a sequencer operation is active, MUST NOT run `merge --ff-only`, `reset --hard`, `checkout -B`, `checkout --detach`, or `clean`, preserve `{lead-workspace}` untouched, report the failure or dirty files, apply `needs-human-follow-up` (when tracker API is reachable), and halt review on that PR with `review_outcome: "needs-human"` (zeroed counters on initial resolution; cumulative counters on mid-pipeline re-syncs). Once clean: if `git -C {lead-workspace} rev-parse HEAD` already equals `{remote_head_sha}`, skip `rev-list`, added-path collision check, and sync command (no-op). Otherwise (`HEAD != {remote_head_sha}`), Case 1 remains **strictly fast-forward only**: check `git -C {lead-workspace} rev-list --count HEAD ^{remote_head_sha}` (must exit `0` with `0` — a pre-force-push diverged local `HEAD` yields `!= 0` and is preserved untouched and held as `needs-human`) AND newly-added tracked paths (`git -C {lead-workspace} diff --name-only --no-renames --diff-filter=A HEAD {remote_head_sha}`) for any untracked/ignored path (or existing file blocking a parent directory component, checked via `lexists`, ignoring `HEAD`'s own tracked files being replaced) that already exists on disk in `{lead-workspace}` (protecting locally ignored files such as `.env` or `config/local.json`), then run `git -C {lead-workspace} merge --ff-only --no-overwrite-ignore {remote_head_sha}` (no `reset --hard` or `checkout -B` fallback). If any guard command or `merge --ff-only --no-overwrite-ignore` itself exits non-zero, `rev-list --count != 0`, OR an added-path collision exists, MUST NOT run `reset --hard`, `checkout -B`, `checkout --detach`, or `clean`; preserve `{lead-workspace}` untouched, emit an actionable error naming `{lead-workspace}` and the failure, colliding path, or unpushed/diverged commit count/SHAs, apply `needs-human-follow-up` (when tracker API is reachable), and halt review on that PR with `review_outcome: "needs-human"` (zeroed counters on initial resolution; cumulative counters on mid-pipeline re-syncs); never call `git worktree add`.
   - If `target_path` already exists in `git worktree list --porcelain` (matching canonicalized path — any registered entry, regardless of branch) — Case 2: **check wrong-branch attachment first**: if neither attached to `refs/heads/{branch-name}` nor `detached`, preserve `{target_path}` untouched, apply `needs-human-follow-up` (when reachable), and halt review on that PR with `review_outcome: "needs-human"` (zeroed counters on initial resolution; cumulative counters on mid-pipeline re-syncs). Next verify `git -C {target_path} rev-parse --show-toplevel` equals the resolved `{target_path}` (preventing parent-repository walk-up). **Always** check `git -C {target_path} status --porcelain -unormal` (must exit `0` with empty output) and verify no in-progress git operation (`rebase-merge`, `rebase-apply`, `MERGE_HEAD`, `CHERRY_PICK_HEAD`, `REVERT_HEAD`, or `BISECT_LOG` under `git -C {target_path} rev-parse --path-format=absolute --git-dir`) is active, even when `HEAD` already equals `{remote_head_sha}`; if any check exits non-zero, the toplevel mismatches, `status --porcelain -unormal` is non-empty, or a sequencer operation is active, preserve `{target_path}` untouched, apply `needs-human-follow-up` (when reachable), and halt review on that PR with `review_outcome: "needs-human"` (zeroed counters initially; cumulative counters on mid-pipeline re-syncs). Once clean: if `git -C {target_path} rev-parse HEAD` already equals `{remote_head_sha}`, refresh `{target_path}`'s `sdd-last-synced-sha` to `{remote_head_sha}` and skip `rev-list`, added-path collision check, and sync command (no-op). Otherwise (`HEAD != {remote_head_sha}`), verify `unpushed_count == 0` for `{target_path}`'s own `HEAD` (against `remote_head_sha`, non-empty `prev_remote_sha`, and non-empty commit-verified per-worktree `sdd-last-synced-sha` — truly diverged local commits still yield `!= 0` and hold untouched as `needs-human`) AND newly-added tracked paths (`git -C {target_path} diff --name-only --no-renames --diff-filter=A HEAD {remote_head_sha}`) for any untracked/ignored path (or existing file blocking a parent directory component, checked via `lexists`, ignoring `HEAD`'s own tracked files being replaced) that already exists on disk (protecting locally ignored files), then sync with **no `reset --hard` fallback** (and never re-run `git worktree add` on an existing `target_path`): if `detached`, run `git -C {target_path} checkout --detach --no-overwrite-ignore {remote_head_sha}`; if attached and `HEAD` is an ancestor of `{remote_head_sha}`, run `git -C {target_path} merge --ff-only --no-overwrite-ignore {remote_head_sha}`; if attached and `HEAD` is not an ancestor of `{remote_head_sha}` (clean force-pushed PR branch verified via `prev_remote_sha`), run `git -C {target_path} checkout -B {branch-name} --no-overwrite-ignore {remote_head_sha}`. If any guard command or sync command itself exits non-zero, `unpushed_count != 0`, OR an added-path collision exists, MUST NOT run `reset --hard` or `clean`; preserve `{target_path}` untouched, emit an actionable error naming `{target_path}` and the failure, colliding path, or unpushed/diverged commit count/SHAs, apply `needs-human-follow-up` (when tracker API is reachable), and halt review on that PR with `review_outcome: "needs-human"` (zeroed counters on initial resolution; cumulative counters on mid-pipeline re-syncs).
   - If `refs/heads/{branch-name}` is not checked out in any worktree and `target_path` is absent — Case 3: if local `refs/heads/{branch-name}` exists (`git show-ref --verify --quiet refs/heads/{branch-name}`) and `unpushed_count != 0` (or the check exits non-zero), MUST NOT run `git worktree add -B`; preserve the local branch ref untouched, emit an actionable error naming `refs/heads/{branch-name}` and the failure or unpushed commit count/SHAs, apply `needs-human-follow-up` (when tracker API is reachable), and halt review on that PR with `review_outcome: "needs-human"` (zeroed counters on initial resolution; cumulative counters on mid-pipeline re-syncs). Otherwise run `git worktree add -B {branch-name} {target_path} {remote_head_sha}` (`-B` advances only stale local branch refs that have zero unpushed commits); if `git worktree add` exits non-zero (e.g., branch mid-rebase in another detached worktree, permissions, or disk error), MUST NOT retry with `--force`, leave refs and any existing path untouched, report the error, apply `needs-human-follow-up` (when reachable), and halt review on that PR with `review_outcome: "needs-human"` (zeroed counters on initial resolution; cumulative counters on mid-pipeline re-syncs).
   - If `refs/heads/{branch-name}` is checked out in any other worktree `W` (`W != {lead-workspace}` and `W != {target_path}`) and `target_path` is absent — Case 4: external worktree `W`'s working-tree status is NOT inspected because `W` is never modified by `worktree add --detach` (and may lie outside the workspace sandbox); check only `unpushed_count` for `refs/heads/{branch-name}`. If it exits non-zero or is `!= 0`, preserve the branch ref untouched, emit an actionable error naming `W`/branch and the failure or unpushed commit count/SHAs, apply `needs-human-follow-up` (when tracker API is reachable), and halt review on that PR with `review_outcome: "needs-human"` (zeroed counters on initial resolution; cumulative counters on mid-pipeline re-syncs). Otherwise run `git worktree add --detach {target_path} {remote_head_sha}` (avoids git's `"already used by worktree"` error while keeping `{pr-worktree-path}` inside the lead's workspace; Responder pushes via `git -C {pr-worktree-path} push origin HEAD:refs/heads/{branch-name}`); if `git worktree add` exits non-zero, MUST NOT retry with `--force`, leave refs and any existing path untouched, report the error, apply `needs-human-follow-up` (when reachable), and halt review on that PR with `review_outcome: "needs-human"` (zeroed counters on initial resolution; cumulative counters on mid-pipeline re-syncs).

#### Scenario: Conflict markers detected in PR diff

- **WHEN** `sdd-check-conflicts.py --diff -` exits `1` for PR `#104`
- **THEN** the lead SHALL immediately submit a `REQUEST_CHANGES` review (or `event=COMMENT` with `## SDD Review Verdict: REQUEST_CHANGES` on same-author / bot PRs) listing every offending file path and line number, record `review_outcome: "changes-requested"`, skip Stage 1, Stage 2, and Responder for `#104` even if CI is green, and report it as `"Rejected: conflict markers"`

#### Scenario: Entry CI pending past timeout or failing on entry

- **WHEN** PR `#106` has failing CI on entry, OR checks remain pending after `CI Wait Minutes` (default `10`)
- **THEN** the lead SHALL stop without spawning Stage 1, Stage 2, or its internal Responder and record `review_outcome: "blocked-ci"` (`ritual_rounds: 0`, `bug_catcher_rounds: 0`, `bug_catcher_backend: "skipped"`, `post_stage2_ripple_checked: false`)

#### Scenario: Cross-repository fork PR or head-SHA mismatch is held without touching worktrees

- **WHEN** `sdd-review` discovers a cross-repository fork PR (e.g., `isCrossRepository == true`, even when the fork branch shares a name with `origin/main`), OR `git ls-remote --heads origin refs/heads/{branch-name}` / `git fetch --refmap="" origin refs/heads/{branch-name} +refs/heads/{base-branch}:refs/sdd/review-base/{pr-number}` fails, OR `remote_head_sha` / `FETCH_HEAD` differs from `{expected-head-sha}` (the gate-time head SHA initially; the pushed commit SHA after each Responder push)
- **THEN** the lead SHALL skip fetching for forks and touch no worktree or local/remote-tracking ref (preserving `prev_remote_sha`) in all three cases, apply `needs-human-follow-up` (when reachable), halt review on that PR with `review_outcome: "needs-human"` (zeroed counters on initial resolution; cumulative counters on mid-pipeline re-syncs), and continue remaining PRs (a mid-pipeline re-sync where `remote_head_sha` equals the pushed SHA MUST NOT be held)

#### Scenario: Stacked child PR base fetch preserves parent PR tracking ref

- **WHEN** child PR `#102` (branch `feature/b` targeting parent PR `#101`'s branch `feature/a`) runs Step 6 before `#101` after `feature/a` was rebased remotely (and before `sdd-review` ever wrote `sdd-last-synced-sha` for `feature/a`)
- **THEN** Step 6 SHALL fetch `+refs/heads/feature/a:refs/sdd/review-base/102` leaving `refs/remotes/origin/feature/a` untouched, so when `#101` reaches Step 6 its `prev_remote_sha` still holds the pre-rebase commit and `#101` syncs cleanly instead of halting as `needs-human`

#### Scenario: Stale prunable worktree removed selectively without global prune while broken or unregistered paths are held

- **WHEN** `git worktree list --porcelain` shows `{target_path}` is `prunable` (not `locked`), `detached` or attached to `refs/heads/{branch-name}`, and missing on disk (`! lexists(target_path)`) while another unrelated worktree is also temporarily missing
- **THEN** the lead SHALL verify `unpushed_count == 0` for `<registered-head-sha>` (against `{remote_head_sha}`, non-empty `prev_remote_sha`, and commit-verified `sdd-last-synced-sha` from the matching `<git-common-dir>/worktrees/*/sdd-last-synced-sha`) and remove only `{target_path}` via `git -C {lead-workspace} worktree remove --force <porcelain-worktree-path>` without running global `git worktree prune`; if `{target_path}` is `prunable` while still existing on disk per `lexists` (including a dangling symlink or missing `.git` link file), has a missing/unreadable `HEAD` or unpushed/failed check, is `locked` while missing on disk, is unregistered while existing on disk per `lexists`, traverses a symlink component under `<canonical-base-dir>`, or is attached to a different branch than `refs/heads/{branch-name}` (whether missing or on disk), the lead SHALL preserve it untouched, apply `needs-human-follow-up`, and halt review on that PR with `review_outcome: "needs-human"`

#### Scenario: PR branch already checked out in N == 1 or another worktree

- **WHEN** `sdd-review` inspects PR `#107` whose branch is already checked out at `{lead-workspace}` (in-place `sdd-work` `N == 1`, Case 1) with clean `status --porcelain -unormal` and zero unpushed `HEAD` commits, OR in any other worktree `W` (`W != {lead-workspace}` and `W != {target_path}`, Case 4) whose `refs/heads/{branch-name}` has `unpushed_count == 0` (without inspecting `W`'s working-tree status)
- **THEN** the lead SHALL reuse `{lead-workspace}` in the first case and run `git worktree add --detach {target_path} {remote_head_sha}` (`{target_path} = <canonical-base-dir>/{branch-name}`, default `.sdd/worktrees/{branch-name}`) in the second case, never failing with git's `"already used by worktree"` error

#### Scenario: Dirty worktree, ignored-file collision, or unpushed local commits are preserved and held

- **WHEN** `sdd-review` resolves `{pr-worktree-path}` and hits a guard failure: in Case 1 (`{lead-workspace}`) or Case 2 (`{target_path}`), `status --porcelain -unormal` exits non-zero or is non-empty OR an in-progress git operation (`rebase-merge`, `rebase-apply`, `MERGE_HEAD`, `CHERRY_PICK_HEAD`, `REVERT_HEAD`, or `BISECT_LOG` under `rev-parse --path-format=absolute --git-dir`) is active **at any `HEAD` (including `HEAD == {remote_head_sha}`)**, OR when `HEAD != {remote_head_sha}`, Case 1 fails strict fast-forward (`rev-list --count HEAD ^{remote_head_sha}` exits non-zero or is `!= 0`, including pre-force-push diverged `HEAD`) or Case 2 fails `unpushed_count == 0` (against `{remote_head_sha}`, non-empty `prev_remote_sha`, and commit-verified `sdd-last-synced-sha` / `<git-common-dir>/sdd-last-synced/<sha256>`, checking `{target_path}`'s own `HEAD` — clean force-pushed PR branches sync via `checkout -B {branch-name} --no-overwrite-ignore` when attached or `checkout --detach --no-overwrite-ignore` when detached), `diff --name-only --no-renames --diff-filter=A HEAD {remote_head_sha}` fails or matches an untracked/ignored local file or parent-directory conflict via `lexists`, OR the sync command (`merge --ff-only --no-overwrite-ignore` / `checkout -B --no-overwrite-ignore` / `checkout --detach --no-overwrite-ignore`) exits non-zero; OR in Case 3 (when local `refs/heads/{branch-name}` exists) or Case 4 (without inspecting external `W`'s working-tree status), `unpushed_count` for `refs/heads/{branch-name}` exits non-zero or is `!= 0` OR `git worktree add` exits non-zero (never retried with `--force`)
- **THEN** the lead SHALL NOT run `merge --ff-only`, `reset --hard`, `checkout -B`, `checkout --detach`, `git worktree add -B`, or `clean`; it SHALL preserve the worktree and branch ref untouched, emit an actionable error naming the path and dirty files, colliding ignored path, or unpushed/diverged commit count/SHAs, apply `needs-human-follow-up` (when reachable), and halt review on that PR with `review_outcome: "needs-human"` (zeroed counters on initial resolution; cumulative counters on mid-pipeline re-syncs)

#### Scenario: Empty or malformed diff stream passed to conflict gate

- **WHEN** `sdd-check-conflicts.py --diff -` exits `2` because stdin was empty or lacked unified diff headers
- **THEN** the skill SHALL report a diff-fetch/input error for that PR and SHALL NOT treat the PR as passing the conflict-marker gate

#### Scenario: Tier 4 sync fails on entry

- **WHEN** syncing `{repo}-issues` fails due to a transient tracker API error
- **THEN** the skill SHALL emit a one-line warning and proceed with live tracker queries for the run

#### Scenario: Missing constitution is silent

- **WHEN** no file exists at the resolved constitution path
- **THEN** the skill SHALL skip constitution verification with no warning, prompt, or comment mentioning constitutions

### Requirement: Pair Orchestration, PR Distribution, and Cold-Context Isolation

`sdd-review` SHALL form adaptive reviewer-responder pairs with count `min(PR count, configured Max Pairs)` (default `Max Pairs` is `2`) and assign PRs round-robin (`PR 1 → Pair 1`, `PR 2 → Pair 2`, `PR 3 → Pair 1`, ...). Up to `Max Pairs` PR pipelines MAY execute concurrently across pairs, including concurrent Stage 2 `claude -p` (or fallback) runs isolated in their respective per-PR worktrees. When concurrent pairs run under an active `--loop` budget, only the top-level loop lead SHALL write `budget.json` or manage `.sdd/loop/*.lock`, reserving an equal dollar share (`reserved_share_usd = available_dollars / k`) per concurrent Stage 2 run so overlapping runs cannot overspend the remaining ceiling.

Both Stage 1 (SDD Ritual Reviewer) and Stage 2 (Adversarial Bug Catcher) SHALL execute as separate subagents or processes with fresh cold context — they MUST NOT run inline inside an `sdd-work` worker or lead turn (including `N == 1` single-issue runs) — **except** when subagent spawning fails at the harness level, triggering degraded **comment-only sequential fallback**. Both reviewers MUST receive only cold diff, absolute `{pr-worktree-path}`, and artifact pointers with zero author narrative or happy-path summaries.

When subagent spawning fails or is unavailable, `sdd-review` SHALL enter degraded comment-only sequential fallback: emit a visible warning that cold-context isolation was unavailable, obey context-hygiene rules (`--name-only` plus targeted excerpts instead of full inline diffs), post findings strictly as `COMMENT` reviews (never `APPROVE`), MUST NOT auto-fix or merge, and exit with `review_outcome: "needs-human"` (`needs-human-follow-up`, `bug_catcher_backend: "skipped"`).

#### Scenario: Adaptive pair count and round-robin assignment

- **WHEN** 5 open PRs are queued with default `Max Pairs = 2`
- **THEN** Pair 1 SHALL receive PRs 1, 3, and 5, and Pair 2 SHALL receive PRs 2 and 4

#### Scenario: Single PR uses one pair with cold reviewer isolation

- **WHEN** only 1 open PR is queued
- **THEN** `sdd-review` SHALL use 1 pair (avoiding idle second-pair agents) and SHALL still dispatch Stage 1 and Stage 2 in separate cold-context subagents/processes with no author summary

#### Scenario: Concurrent Stage 2 runs isolated per PR worktree

- **WHEN** 2 PRs pass Stage 1 simultaneously with `Max Pairs = 2`
- **THEN** `sdd-review` MAY run both Stage 2 Bug Catcher processes concurrently, each scoped to its own `.sdd/worktrees/{branch-name}` directory

#### Scenario: Subagent orchestration unavailable

- **WHEN** spawning reviewer or responder subagents fails
- **THEN** the skill SHALL enter degraded comment-only sequential fallback with a visible warning, using `--name-only` plus targeted excerpts, posting `COMMENT` findings only (never `APPROVE`), skipping auto-fix and merge, and exiting with `review_outcome: "needs-human"` (`bug_catcher_backend: "skipped"`)

### Requirement: Stage 1 — SDD Ritual Reviewer Protocol

For each PR, the lead SHALL spawn a cold, read-only Stage 1 subagent via `invoke_subagent` (`Workspace: "inherit"`, cheap model tier `Model: "flash"` by default or configured `Review > Ritual Model`), explicitly passing the absolute `{pr-worktree-path}` because Antigravity `Workspace: "inherit"` starts with `pwd == {lead-workspace}` rather than `{pr-worktree-path}`. Stage 1 MUST target `{pr-worktree-path}` on every `read_file`, search, and `run_command` call.

Stage 1 SHALL (conflict markers and entry CI are already enforced by the lead-owned Pre-Review Gates):

1. Check the PR diff against spec acceptance criteria (from the linked issue body's `## Requirements` / `## Acceptance Criteria`) and governing ADR decisions.
2. Run `qmd`-aware missing-reference retrieval (SPEC-0019) against `{repo}-adrs` and `{repo}-issues` (`limit: 8`, `minScore: 0.4`). Missing ADR references MUST be raised as findings citing the matched ADR ID and score; missing issue references MUST be surfaced as informational notes. If `qmd` is unreachable or times out per `qmd-helpers.md` § "Error Handling", the skill MUST surface the error and stop (no fallback per ADR-0024).
3. When `{constitution}` exists and the PR body includes `### Owner Rules Applied` (or touches an `## Always ask the owner` decision), verify citations per ADR-0037: misapplied, nonexistent, or retired citations and unasked `## Always ask the owner` decisions MUST be blocking findings; an absent citation alone MUST be a non-blocking note only.
4. Perform **cross-artifact ripple analysis** against `{pr-worktree-path}`, verifying whether touched code, CLI flags, schemas, or skills contradict or require matching updates in governing specs, ADRs, `references/*`, `evals/*`, or `docs-site/*` pages.

The Stage 1 prompt MUST NOT instruct the reviewer to hunt for code regressions or general code quality, and Stage 1 MUST NOT raise stylistic concerns that are not spec-relevant. However, Stage 1 MUST NOT be forbidden from reporting real bugs or regressions noticed opportunistically — any real defect caught during Stage 1 SHALL be treated as a valid finding and fixed before Stage 2 runs.

**Gating, declined-item digest, and multi-round convergence**: Stage 2 MUST NOT start until Stage 1 reports `CLEAN` (recording `stage1_approved_sha = current_head_sha`) with passing CI. When Stage 1 reports blocking findings, the lead posts them to the tracker, dispatches the Responder to fix them in `{pr-worktree-path}` (owning up to `2` bounded CI-fix attempts if post-push CI turns red; otherwise halting as `review_outcome: "needs-human"`), and launches a fresh cold Stage 1 subagent for Round `k + 1`. When `k > 1` and the Responder explicitly declined or rebutted any prior Stage 1 finding (e.g., a false-positive `qmd` reference or non-applicable ripple suggestion), the lead SHALL pass a concise Stage-1 **declined-item digest** (`file:line` or artifact ID plus a 1–2 sentence factual rebuttal). Hard non-waivable checks (conflict markers, failing CI, misapplied/nonexistent/retired constitution rule citations, and unanswered `## Always ask the owner` items) MUST NOT be declined via digest. If Round `Max Rounds` (default `10`) still reports an unresolved blocking issue, the lead SHALL pause and prompt the user via `ask_question` (`continue +N rounds` [default `+5`] / `stop and mark needs-human-follow-up` / `override and proceed to Stage 2`, which sets `stage1_approved_sha = current_head_sha`); in unattended `--loop` runs, it SHALL mark the PR `needs-human-follow-up` (`review_outcome: "needs-human"`, `gates[]` `name: "max-rounds-reached"`, `answer: "hold"`) without running Stage 2.

#### Scenario: Missing ADR reference and cross-artifact ripple detected

- **WHEN** PR `#102` changes a CLI flag in `scripts/sdd-cgg.py` without updating `SPEC-0003` or referencing `ADR-0033` (returned by `qmd` above `0.4`)
- **THEN** Stage 1 SHALL inspect `{pr-worktree-path}`, report both the missing `ADR-0033` reference and the cross-artifact ripple omission in `SPEC-0003`, and gate Stage 2 until resolved

#### Scenario: Declined Stage 1 false positive carried into Round 2

- **WHEN** Stage 1 Round 1 flags a false-positive `qmd` ADR match and the Responder declines it with a concise factual rebuttal (while fixing real findings)
- **THEN** the lead SHALL pass the Stage-1 declined-item digest into fresh cold Stage 1 Round 2 so it does not loop on the declined match (non-waivable constitution/CI/conflict findings cannot be declined)

#### Scenario: Opportunistic bug caught in Stage 1

- **WHEN** Stage 1 notices an obvious logic bug while verifying acceptance criteria
- **THEN** Stage 1 MAY report the bug as a blocking finding, and the Responder SHALL fix it before Stage 2 runs

#### Scenario: Stage 1 reaches Max Rounds unresolved

- **WHEN** Stage 1 Round `10` (with default `Max Rounds = 10`) still finds an unresolved blocking ritual issue
- **THEN** in interactive mode the lead SHALL prompt via `ask_question` (`continue +5` / `needs-human-follow-up` / `override`), and in unattended `--loop` mode SHALL mark the PR `needs-human-follow-up` (`review_outcome: "needs-human"`, `gates[]` `name: "max-rounds-reached"`, `answer: "hold"`) without launching Stage 2

### Requirement: Stage 2 — Cold-Context Adversarial Bug Catcher Protocol

Stage 2 SHALL execute only after Stage 1 reports `CLEAN` (or the user explicitly selects `override and proceed to Stage 2` at Stage 1 Round `Max Rounds` in interactive mode) and CI is green. Its prompt and context MUST be stripped of all SDD rituals and form checks — NO governing-comment rules, NO frontmatter DAG rules, NO MADR/OpenSpec formatting rules, NO constitution citation tables, NO `qmd` reference-linking ceremony, and NO tracker API instructions.

Before launching Stage 2 for a PR, `{pr-worktree-path}` (resolved before Stage 1 per Pre-Review Gates step 6) MUST be cleanly at the PR's remote HEAD SHA so Stage 2 can read the full repository tree and surrounding callers/callees on disk. Stage 2 SHALL operate strictly as a read-and-probe analyzer: it MUST NOT edit tracked repository files, commit, push, or call GitHub, GitLab, or Gitea APIs (and its prompt MUST instruct it not to run mutating git commands against the repo or live tracker API calls, using `/tmp` fixtures via test runners instead). Immediately **before** each Stage 2 run (across **all** backends: `carbon-then-claude-code`, `claude-code`, `carbon`, and `inherit`), the lead SHALL:
- Verify `git -C {pr-worktree-path} status --porcelain -unormal` exits `0` with empty output (so edits made during Stage 1 or `status.showUntrackedFiles=no` can never be misclassified as probe residue).
- Record:
  - `pre_local_head_sha = git -C {pr-worktree-path} rev-parse HEAD`
  - `pre_branch_ref_sha = git -C {pr-worktree-path} show-ref --hash --verify refs/heads/{branch-name}` (when the local branch ref exists, else absent)
  - `pre_remote_head_sha` = bare hex SHA parsed as the first whitespace-delimited field of the single `git -C {pr-worktree-path} ls-remote --heads origin refs/heads/{branch-name}` output line whose second field is exactly `refs/heads/{branch-name}` (non-zero exit, empty output, or missing/ambiguous ref match is treated as unreadable)
- Verify `pre_remote_head_sha` is non-empty and `pre_local_head_sha == pre_remote_head_sha == {expected-head-sha}` (plus `pre_branch_ref_sha == {expected-head-sha}` whenever `{pr-worktree-path}` is attached to `refs/heads/{branch-name}`).
- If the pre-run `status --porcelain -unormal` check exits non-zero or is non-empty, `pre_remote_head_sha` is empty/unreadable, OR any required SHA mismatches: **do NOT launch Stage 2** and **MUST NOT run `git reset`, move any branch refs, force-push, or run `git clean`** — leave `{pr-worktree-path}`, local branch refs, and `origin` untouched, report the dirty files or SHA mismatch, apply `needs-human-follow-up` (when tracker API is reachable), and halt review on that PR with `review_outcome: "needs-human"` (preserving cumulative `ritual_rounds`, `bug_catcher_rounds`, `bug_catcher_backend`, `fallback_reason`, and `post_stage2_ripple_checked`).

Immediately after each Stage 2 run finishes (and, for `claude -p`, **after** terminating and reaping its entire dedicated session/process group `sid`/`pgid` and recursive descendants per `Bug Catcher Backend Selection and Fallback Policy`, so no orphaned probe child writes afterward) — **regardless of `claude -p` exit code, `subprocess.TimeoutExpired` wall-clock timeout, or envelope `subtype`, and before accepting any verdict or classifying any result envelope `subtype` (including `error_max_budget_usd` or runtime errors)** — the lead SHALL re-read all three SHAs (with a fresh `ls-remote`, parsing `post_remote_head_sha` as the bare first-field SHA of the exact `refs/heads/{branch-name}` line and confirming non-empty output) and check `git -C {pr-worktree-path} status --porcelain -unormal` (even when `claude -p` timed out or returned non-zero):
- If **any SHA changed** (or `post_remote_head_sha` is empty/unreadable): discard the Stage 2 verdict completely (MUST NOT accept `"CLEAN"` or `"BUGS_FOUND"` and MUST NOT fall back to Carbon), and **MUST NOT run `git reset`, move any branch refs, force-push, or run `git clean`** — leave `{pr-worktree-path}`, local branch refs, and `origin` completely as-is so concurrent user commits in `{lead-workspace}` or another worktree are never orphaned or deleted. Report the before/after SHAs in an actionable error, apply `needs-human-follow-up` (when tracker API is reachable), and halt review on that PR with `review_outcome: "needs-human"` (taking precedence over `"interrupted"` and `"errored"`, while still extracting and returning any reported `total_cost_usd` / `usage` — or conservative `effective_round_cost_usd = round_budget_usd` (`cost_estimated_from_max_budget: true`) when `--max-budget-usd` was passed and no cost envelope was emitted, e.g., on timeout — and counter deltas so the top-level loop lead still evaluates `cost_budget`, and preserving cumulative round and backend counters).
- If all three SHAs match and `status --porcelain -unormal` is non-empty (or exits non-zero):
  - When `{pr-worktree-path}` resolves to `{lead-workspace}` (Case 1, comparing resolved canonical paths — or whenever `status --porcelain -unormal` exits non-zero), MUST NOT run `reset --hard` or `clean`, because the changes may be the user's (and a failed status check cannot confirm cleanliness). Discard the Stage 2 verdict completely (MUST NOT accept `"CLEAN"` or `"BUGS_FOUND"` and MUST NOT fall back to Carbon), leave `{lead-workspace}` untouched, report the dirty files (or status failure), apply `needs-human-follow-up` (when tracker API is reachable), and halt review on that PR with `review_outcome: "needs-human"` (taking precedence over `"interrupted"` and `"errored"`, while still returning any reported `total_cost_usd` / `usage` or conservative `round_budget_usd` and counter deltas for `cost_budget` evaluation, and preserving cumulative `ritual_rounds`, `bug_catcher_rounds`, `bug_catcher_backend`, `fallback_reason`, and `post_stage2_ripple_checked`).
  - Otherwise (`{pr-worktree-path}` is an isolated `{target_path}` worktree under `{Worktrees > Base Dir}`, Cases 2–4 — a plugin-managed per-PR worktree owned exclusively by the active `sdd-review` pipeline while Stage 2 runs, where concurrent user/agent editing during active Stage 2 execution is unsupported — verified clean immediately before Stage 2 launched, and `status --porcelain -unormal` exited `0` with non-empty output), treat the new changes as probe residue and revert via `git -C {pr-worktree-path} reset --hard {pre_local_head_sha}` and `git -C {pr-worktree-path} clean -ffd` (never `-x`, so untracked nested scratch `.git` dirs created by probes are also removed), then re-verify `git -C {pr-worktree-path} status --porcelain -unormal` exits `0` with empty output. If either cleanup command exits non-zero OR post-cleanup status is still non-empty/non-zero, discard the verdict, leave the tree untouched, report the failure, apply `needs-human-follow-up` (when reachable), and halt review on that PR with `review_outcome: "needs-human"` (taking precedence over `"interrupted"` and `"errored"`, while still returning any reported `total_cost_usd` / `usage` or conservative `round_budget_usd` and counter deltas, and preserving cumulative counters); otherwise emit a one-line warning and continue to envelope `subtype` classification.

Stage 2 SHALL execute the canonical system-scope prompt below (to be materialized verbatim in `references/review-bug-catcher.md` by Story `#42`) with exactly four per-round placeholders:

- `` `{pr-worktree-path}` ``: canonical absolute path of the resolved PR worktree.
- `` `{base-ref}` ``: `refs/sdd/review-base/{pr-number}`, fetched fresh per PR in Pre-Review Gates step 6 (never overwriting `refs/remotes/origin/{base-branch}`).
- `` `{focus}` ``: at most 3 lines naming areas to inspect rather than suspected bugs; `"None."` when nothing specific applies.
- `` `{digest}` ``: `file:line` plus 1–2 sentences of factual reasoning per declined item; `"None."` on Round 1 (carried forward from Phase 2a into Phase 2b under `carbon-then-claude-code`).

```text
You are a cold-context adversarial bug catcher. The pull request branch is checked out at {pr-worktree-path} (current working directory when invoked via CLI; target {pr-worktree-path} or pass -C {pr-worktree-path} if your tools start in a parent workspace).

## Scope
Start from the diff: `git diff --name-only {base-ref}...HEAD`, then `git diff {base-ref}...HEAD`.

Judge the system that results from the change, not only the changed lines:
1. List the rules, states, fields, flags, paths and functions that the diff adds or changes — including aliases or variables a changed resource can resolve to (if `A` can equal `B`, check uses of `A` under `B`'s invariants) and destructive operations (`reset --hard`, `clean`, `rm`, `--force`, overwrites) whose safety the change restricts.
2. For each one, search for its name in the rest of the repository, for example:
   `git grep -nF -- '<name>' | cut -c1-300`
   Lines can be very long, so keep the trim. Open the surrounding section only where a match looks relevant. Do not read whole files or specs from start to finish.
3. Unchanged lines are in scope when they conflict with this change, or defeat its purpose. Report these at the unchanged line and name the changed line they conflict with.

Leave out older problems that have nothing to do with this change.

## What to look for
- Logic, control-flow, state-machine, data-handling and concurrency bugs.
- Wrong assumptions about external contracts: CLI flags, tool schemas, API and exit-status behavior. Check with `--help` or a small probe where practical.
- Failure, empty-input, malformed-input and numeric-boundary behavior.
- Shell, OS and git portability, including linked worktrees, detached HEADs and macOS Bash 3.2.
- Tests that pass although the real behavior is broken.
- Data loss, and states with no way out.

When the diff changes specs or instructions, treat them as the program. Walk through each new rule as the operator would: the normal case, a failure, a retry, and something else changing state halfway through. Two rules that cannot both be followed are a defect.

## What counts as a defect
Report a finding only if you can describe a concrete situation that real use can reach, and what goes wrong in it. Give that situation in `evidence`.
Do not report style, naming, formatting, speculative refactors, or hardening against input that no real caller or writer produces.

## Focus hints (starting points, not limits)
{focus}

## Declined items
{digest}
Do not report these again unless you have new evidence. Audit everything else from scratch.

## Limits
Read and probe only. Do not edit tracked files, commit, push, or run git commands that change the repository. Do not call live tracker APIs. Put test fixtures in `/tmp`.

Return structured JSON matching the schema:
{"verdict": "CLEAN" | "BUGS_FOUND", "findings": [{"file": "...", "line": 123, "title": "...", "evidence": "...", "fix_guidance": "..."}]}
```

Stage 2 MUST enforce a **concrete reachable-situation defect threshold** — style nits, naming, formatting, speculative refactors, and hardening against inputs no real caller produces MUST NOT be reported — and SHALL return structured JSON matching the schema above. When `"verdict"` is `"BUGS_FOUND"`, each entry in `"findings"` MUST include `file`, `line`, `title`, `evidence`, and `fix_guidance`.

#### Scenario: Worktree checked out at PR HEAD and verified clean before and after probes

- **WHEN** Stage 2 runs against PR `#105` on branch `feature/105-foo`
- **THEN** the lead SHALL first verify `.sdd/worktrees/feature/105-foo` has empty `git status --porcelain -unormal` (exit `0`) and `pre_local_head_sha == pre_remote_head_sha == {expected-head-sha}` (plus `pre_branch_ref_sha == {expected-head-sha}` when attached), record all three SHAs, run Stage 2 with that worktree as its working directory, and immediately upon exit verify all three SHAs are unchanged and `git status --porcelain -unormal` is empty

#### Scenario: Pre-Stage-2 dirty worktree or remote SHA drift halts before launching Stage 2

- **WHEN** `.sdd/worktrees/{branch-name}` is already dirty **before** Stage 2 launches (e.g., left by an aborted Stage 1/Responder step or edited between runs when no Responder re-sync ran, leaving `git status --porcelain -unormal` non-empty), OR a commit is pushed to `origin` between Pre-Review Gates step 6 and Stage 2 launch (`pre_remote_head_sha != pre_local_head_sha` or `!= {expected-head-sha}`)
- **THEN** the lead SHALL NOT launch Stage 2 and SHALL NOT run `git reset --hard` or `git clean`, SHALL leave `{pr-worktree-path}`, local refs, and `origin` untouched, report the dirty files or SHA mismatch, apply `needs-human-follow-up` (when reachable), and halt review on that PR with `review_outcome: "needs-human"` (preserving cumulative round and backend counters)

#### Scenario: Unauthorized commit or remote push during Stage 2 is rejected via SHA check

- **WHEN** Stage 2 (or a concurrent user commit) causes `post_local_head_sha`, `post_branch_ref_sha`, or `post_remote_head_sha` to differ from its pre-run SHA (leaving `git status --porcelain -unormal` empty)
- **THEN** the lead SHALL discard the Stage 2 verdict (never accepting `"CLEAN"` or `"BUGS_FOUND"` and never falling back to Carbon), MUST NOT run `git reset`, move any refs, force-push, or run `git clean` (leaving `{pr-worktree-path}`, local refs, and `origin` completely as-is), report the before/after SHAs in an actionable error, apply `needs-human-follow-up`, and halt review on that PR with `review_outcome: "needs-human"`

#### Scenario: Accidental probe residue cleaned after Stage 2

- **WHEN** all three pre/post SHAs match and a dynamic probe leaves an untracked file or accidental edit inside the plugin-managed `.sdd/worktrees/{branch-name}` worktree (Cases 2–4, verified clean immediately before Stage 2 launched)
- **THEN** the lead SHALL detect it via `git status --porcelain -unormal`, run `git reset --hard {pre_local_head_sha}` and `git clean -ffd` (without `-x`), re-verify `git status --porcelain -unormal` exits `0` and is empty, emit a one-line warning, and proceed safely

#### Scenario: Dirty lead-workspace after Stage 2 in Case 1 is preserved without reset or clean

- **WHEN** Stage 2 finishes in Case 1 (`{pr-worktree-path}` resolves to `{lead-workspace}`), all three pre/post SHAs match, and `git -C {lead-workspace} status --porcelain -unormal` is non-empty (e.g., the user edited a tracked file or created an untracked file during Stage 2 without committing)
- **THEN** the lead SHALL NOT run `git reset --hard` or `git clean`, SHALL discard the Stage 2 verdict without falling back to Carbon, leave `{lead-workspace}` untouched, report the dirty files, apply `needs-human-follow-up` (when tracker API is reachable), and halt review on that PR with `review_outcome: "needs-human"` (preserving cumulative round and backend counters)

#### Scenario: Stage 2 reports defect with structured JSON and zero SDD nits

- **WHEN** Stage 2 finds that a Python script invokes an invalid CLI flag (`--format` instead of `-t`) confirmed via `<cli> --help`
- **THEN** Stage 2 SHALL return `"verdict": "BUGS_FOUND"` with `file`, `line`, `title`, `evidence` (quoting the `--help` output), and `fix_guidance`, without mentioning governing comments, frontmatter, or tracker formatting

### Requirement: Bug Catcher Backend Selection and Fallback Policy

`sdd-review` SHALL select the Stage 2 backend from `--backend` (highest precedence), then `Review > Bug Catcher Backend` in the active project memory file, defaulting to **`carbon-then-claude-code`**. Define `effective_max_rounds` as `--max-rounds N` when explicitly passed on CLI, else `Review > Max Rounds` (default `10`). For `carbon-then-claude-code` Phase 2b, define `effective_opus_max` as `--opus-max-rounds M` when explicitly passed on CLI (`>= 1`), else `min(Bug Catcher Opus Max Rounds, effective_max_rounds)` (default `Bug Catcher Opus Max Rounds = 3`). `--opus-max-rounds` is ignored on single-phase backends (`claude-code`, `carbon`, `inherit`). Define `effective_max_round_usd` as `--max-round-usd X` when explicitly passed on CLI (`>= 0`), else `Review > Bug Catcher Max Round USD` (default `5.00`; `0` disables the per-round cap).

- **`carbon-then-claude-code` (default)**: Runs Stage 2 in two sequential phases using the canonical system-scope prompt:
  - **Phase 2a (`Gemini Carbon (High)` in-harness convergence)**: Invokes cold `invoke_subagent` (`TypeName: "self"`, `Model: "Gemini Carbon (High)"`, `Workspace: "inherit"`, explicitly targeting `{pr-worktree-path}`) for `1..effective_max_rounds` (`carbon_rounds`, consuming `0` Claude Code USD and `0` unsandboxed `run_command` prompts), with pre/post SHA and `status --porcelain -unormal` integrity checks on every round and Responder fix + CI cycles until `"CLEAN"` (`carbon_clean_sha = current_head_sha`). If Round `effective_max_rounds` still returns `"BUGS_FOUND"`, trigger the `max-rounds-reached` escalation valve.
  - **Phase 2b (`claude -p` Opus High cross-family gate)**: Once Phase 2a returns `"CLEAN"` (and `opus_rounds < effective_opus_max`; if `opus_rounds >= effective_opus_max` on a ripple re-entry commit not yet verified by Phase 2b, trigger the `max-rounds-reached` escalation valve), invoke cold headless Claude Code Opus High via bundled `{plugin-root}/scripts/sdd-bug-catcher.py run` (details below) for `1..effective_opus_max` (`opus_rounds`), carrying `{digest}` forward from Phase 2a.
  - **Zero-duplicate-rerun fallback rule in Phase 2b**: Under `Bug Catcher Fallback: never`, absent `claude`, per-round cap hit (`round_budget_usd < remaining_share_usd`), or runtime failure (excluding share-exhausted `error_max_budget_usd` where `round_budget_usd == remaining_share_usd`) halts with `review_outcome: "errored"` (`chain-failed-pre-autofix`) — never accepting Phase 2a's Carbon `CLEAN`. On share-exhausted `error_max_budget_usd` (`round_budget_usd == remaining_share_usd`, with passing post-run integrity) or `remaining_share_usd <= 0` before a `claude -p` (or rated in-harness) round, return `review_outcome: "interrupted"` (plus `total_cost_usd`). Per-round cap hits (`round_budget_usd < remaining_share_usd`) record `total_cost_usd` and follow `Bug Catcher Fallback` (`ask-on-error` interactive prompt or `--loop` `bug-catcher-runtime-error` `answer: "hold"`; `always` Carbon fallback with `fallback_reason: "claude-round-budget-exceeded"`; `never` `"errored"`). On post-run SHA/status integrity failure (regardless of exit code, timeout, or `subtype`), discard the verdict and halt with `review_outcome: "needs-human"` (`needs-human-follow-up`) while still returning reported `total_cost_usd` / `usage` (or conservative `effective_round_cost_usd = round_budget_usd` when `--max-budget-usd` was passed and no cost envelope was emitted). Under `ask-on-error` in unattended `--loop`, installed `claude` runtime error holds as `review_outcome: "needs-human"` (`gates[]` `name: "bug-catcher-runtime-error"`, `answer: "hold"`). When fallback to `Gemini Carbon (High)` **is** active (`claude` absent under `ask-on-error`/`always`, runtime error under `always`, or interactive `ask-on-error` fallback choice):
    - If `current_head_sha == carbon_clean_sha` (no Phase 2b fix commit has been pushed since Phase 2a Carbon verified this exact SHA `CLEAN`, and post-run integrity check passed): **MUST NOT re-run a duplicate Carbon subagent** — accept `carbon_clean_sha` (`stage2_approved_sha = current_head_sha`), emit a visible warning, record `fallback_reason` and `bug_catcher_backend: "gemini-carbon-high"` (if `opus_rounds == 0`), and proceed to post-Stage-2 ripple / merge evaluation.
    - If `current_head_sha != carbon_clean_sha` (an earlier Phase 2b Opus round triggered Responder commits not yet verified `CLEAN` by Carbon): verify pre-run cleanliness/SHA and `carbon_rounds < effective_max_rounds` (escalating to `max-rounds-reached` if already at cap), then run cold `Gemini Carbon (High)` against `current_head_sha` (counting against `effective_max_rounds` via `carbon_rounds` on every subsequent fallback round as well, resetting back to `claude-code` on a subsequent fix round if interactive "this round" was selected, or staying on `carbon` for "remainder of run" / `always`).
- **`claude-code`**: Invokes headless Claude Code Opus High directly for `1..effective_max_rounds` via bundled `{plugin-root}/scripts/sdd-bug-catcher.py run` (implemented in Story `#42`).
  - **Bundled prefix-matchable wrapper (`{plugin-root}/scripts/sdd-bug-catcher.py`)**: Headless `claude -p` MUST be invoked through the installed plugin's `chmod +x` Python 3 stdlib script resolved to its literal absolute path (`{plugin-root}/scripts/sdd-bug-catcher.py run ...`, matching `sdd-check-conflicts.py` and `sdd-telemetry.py`, with literal flags, reading focus/digest from files and feeding the rendered prompt over `stdin` — **MUST NOT** invoke relative `./scripts/sdd-bug-catcher.py` from `{lead-workspace}` or `{pr-worktree-path}`, which fails outside `agy-sdd` and would execute unreviewed PR-branch code outside the sandbox in Case 1, and never inline `python3 -c`, `cd ... &&`, `;`/`&&` chains, `$VAR`, or `$(...)`) so Antigravity's prefix-approval matcher stays stable across rounds. Inside `{plugin-root}/scripts/sdd-bug-catcher.py` (`BypassSandbox: true`, required for `~/.claude` auth and Anthropic API access, rooted in `cwd = {pr-worktree-path}` as a fresh cold process):
  `claude -p --model <Bug Catcher Model> --effort <Bug Catcher Effort> --output-format json --json-schema '<verdict-schema>' --no-session-persistence --safe-mode --allowedTools "Read,Grep,Glob,Bash" --disallowedTools "Edit,Write,NotebookEdit,WebFetch,WebSearch,Bash(git push),Bash(git push *),Bash(git commit),Bash(git commit *),Bash(git reset),Bash(git reset *),Bash(git checkout *),Bash(git switch *),Bash(git merge *),Bash(git rebase *),Bash(git cherry-pick *),Bash(git revert *),Bash(git tag *),Bash(git branch -d *),Bash(git branch -D *),Bash(git branch -f *),Bash(git branch -m *),Bash(git branch -M *),Bash(git stash),Bash(git stash *),Bash(git clean *),Bash(git worktree add *),Bash(git worktree remove *),Bash(git worktree prune *),Bash(git worktree move *),Bash(git am *),Bash(git apply *),Bash(git pull),Bash(git pull *),Bash(git fetch *),Bash(git remote *),Bash(git update-ref *),Bash(git config --global *),Bash(git config --system *),Bash(gh),Bash(gh *),Bash(glab),Bash(glab *),Bash(tea),Bash(tea *)"` (plus `--max-budget-usd <round_budget_usd>` under any active `--loop` budget when `max_dollars > 0`, where `remaining_share_usd = reserved_share_usd - chain_spent_usd`, `reserved_share_usd = available_dollars / k` is reserved by the top-level loop lead across `k` concurrent runs, and **`round_budget_usd = min(effective_max_round_usd, remaining_share_usd)`** when `effective_max_round_usd > 0` else `remaining_share_usd`; **if `remaining_share_usd <= 0` before launching a `claude -p` round — or an in-harness round when `#### Loop Cost Rates` is configured; when `#### Loop Cost Rates` is NOT configured, `$0`-rate in-harness rounds such as `Bug Catcher Fallback: always` Carbon fallback at `current_head_sha != carbon_clean_sha` remain eligible while global `dollars_estimate < max_dollars` and `minutes_elapsed < max_minutes` — MUST NOT invoke the round, halting immediately and returning `review_outcome: "interrupted"`** with `chain_spent_usd` and counter deltas. Claude Code evaluates `Deny > Ask > Allow`, and the pre/post SHA integrity check above is the authoritative guard against indirect workarounds). Wall-clock timeout is enforced via `subprocess.Popen(..., start_new_session=True)` (`sid = pgid = proc.pid`) + `proc.communicate(input=prompt, timeout=Bug Catcher Timeout Minutes * 60)` (default `15` minutes, overridable via `--bug-catcher-timeout N`), never GNU `timeout` or bare `subprocess.run(..., timeout=...)`: inject a unique per-invocation `SDD_BUG_CATCHER_RUN_ID=<uuid4>` env token, poll the own-UID process table (`ps -u <uid> -o pid=,ppid=,pgid=,lstart=` / `/proc` on Linux) every `50–100ms` in a background thread while `claude -p` runs to record every observed descendant `(pid, lstart)` (start-time guarded against PID reuse), `pgid`, and `os.getsid(pid)` (where supported; never `ps sess=`, which is always `0` on macOS Darwin), and on `subprocess.TimeoutExpired` — **and unconditionally whenever `claude -p` exits (including exit `0`) before post-run SHA checks, `status --porcelain -unormal`, or Cases 2–4 `reset --hard` + `clean -ffd`** — collect all live own-UID non-zombie processes matching `(a)` `SDD_BUG_CATCHER_RUN_ID=<uuid4>` in `/proc/<pid>/environ` (Linux) or `ps eww -u <uid> -o pid=,pgid=,state=,command=` (macOS/BSD; exposes env on non-SIP binaries while hiding env on Apple platform binaries, which are covered by `(b)`/`(c)` when observed during polling), `(b)` any member of any recorded `pgid` (or `os.getsid(pid)` in recorded `sids`), or `(c)` any recorded `(pid, lstart)` and its current recursive `ppid` descendants; send `SIGTERM` (`os.killpg` + `os.kill`), wait up to `2` seconds, send `SIGKILL` to survivors, reap `proc`, and confirm zero live non-zombie matches remain. Because `claude -p --output-format json` emits `total_cost_usd` / `usage` only in its final JSON result envelope, whenever `claude -p` was launched with `--max-budget-usd <round_budget_usd>` (initialized from `spent_dollars = dollars_estimate if dollars_estimate is not None else 0.0` under `--loop` when `max_dollars > 0`) and exits without a parseable cost envelope (e.g., on `subprocess.TimeoutExpired` or post-launch non-JSON crash, excluding pre-exec `claude-cli-absent` at `$0`), `sdd-bug-catcher.py` / `sdd-review` MUST conservatively charge **`round_budget_usd`** (NOT the entire `reserved_share_usd`; `effective_round_cost_usd = round_budget_usd`, flagged `cost_estimated_from_max_budget: true`) against `chain_spent_usd` and `dollars_estimate` without reclaiming that invocation's `round_budget_usd` (so a single timeout on `--max-dollars 25` charges `$5.00` and holds only that PR instead of firing Condition #12; remaining unspent `reserved_share_usd - chain_spent_usd` is still reclaimed when the review exits); when `--max-budget-usd` was not passed, return `total_cost_usd: null` with a one-line warning. Before accepting any verdict, inspect the JSON result envelope:
  - If `subtype == "error_max_budget_usd"` (and the post-run SHA/status integrity check above passed; integrity failures take precedence as `"needs-human"` while still returning reported `total_cost_usd` or conservative `round_budget_usd` for `cost_budget` evaluation):
    - **Share/loop budget exhausted (`round_budget_usd == remaining_share_usd`)**: return `total_cost_usd` and `review_outcome: "interrupted"` to the top-level loop lead — MUST NOT classify as a runtime failure, MUST NOT fall back to `Gemini Carbon (High)` (even under `always`), and MUST NOT prompt to retry. Nested `sdd-review` inside `sdd-work --loop` MUST NOT write `work.budget.json` or release `work.lock`; the top-level lead records `total_cost_usd` and fires **`SPEC-0020` Cost Budget Stop (Condition #12)** when global `dollars_estimate >= max_dollars` or a solo (`k == 1`) unshared run hit `remaining_share_usd` (if `k > 1` hit only its partial slice and budget remains after siblings settle — never on a `"needs-human"` integrity hold — the lead may run one solo retry with remaining budget or leave the PR `"interrupted"` for next-tick drain).
    - **Per-round cap hit while loop share remains (`round_budget_usd < remaining_share_usd`)**: record `total_cost_usd` against `chain_spent_usd` / `dollars_estimate`, MUST NOT return `"interrupted"` or fire Condition #12 `cost_budget` (while `dollars_estimate < max_dollars`), and handle under the `Bug Catcher Fallback` table below (`ask-on-error` interactive prompts to fall back to Carbon, retry with higher `--max-round-usd`, or hold; `ask-on-error` `--loop` holds **only that PR** with `bug-catcher-runtime-error` `answer: "hold"`; `always` falls back to Carbon with `fallback_reason: "claude-round-budget-exceeded"`; `never` returns `review_outcome: "errored"`).
  - Denials in `permission_denials` that match the configured `--disallowedTools` deny list are expected barrier hits: record them in the review report and **keep the verdict** (provided `is_error == false`, `subtype == "success"`, `structured_output` is valid, and the post-run pre/post SHA check passes).
  - Only **unexpected** denials in `permission_denials` (entries **not** matching the configured `--disallowedTools` deny list), `is_error == true`, `subtype != "success"` (excluding `error_max_budget_usd`), or missing `structured_output`: MUST NOT accept `"CLEAN"` (even on exit code `0`); treat as a runtime error under the `Bug Catcher Fallback` table below (quoting the denied tool/command).
  - Otherwise parse `total_cost_usd` and `usage` (`input_tokens`, `output_tokens`) for telemetry, `chain_spent_usd` accumulation, and `--max-dollars` accounting.
- **`carbon`**: Invokes an Antigravity subagent via `invoke_subagent` with `Model: "Gemini Carbon (High)"` and `Workspace: "inherit"`, explicitly passing absolute `{pr-worktree-path}` (since `Workspace: "inherit"` starts in `{lead-workspace}`), using the identical SDD-free prompt and structured JSON schema.
- **`inherit`**: Invokes an Antigravity subagent via `invoke_subagent` with `Model: "inherit"` and `Workspace: "inherit"`, explicitly passing absolute `{pr-worktree-path}`, using the identical SDD-free prompt and structured JSON schema.

For **all in-harness Stage 2 subagent runs** (`carbon-then-claude-code` Phase 2a, Phase 2b Carbon fallback, single-phase `carbon`, and `inherit`), evaluated **after** the mandatory post-run SHA and `status --porcelain -unormal` integrity check passes (integrity failure always holds untouched as `needs-human` first):
- Require a JSON object matching the Stage 2 schema (`"verdict"` in `{"CLEAN", "BUGS_FOUND"}` and `"findings"` array of `{file, line, title, evidence, fix_guidance}`), where **`findings == []` iff `verdict == "CLEAN"` and `len(findings) >= 1` iff `verdict == "BUGS_FOUND"`**. Missing output, prose, truncated JSON, inconsistent `CLEAN`+findings / `BUGS_FOUND`+`[]`, or subagent/quota errors **MUST NEVER be treated as `CLEAN`**.
- On malformed/non-JSON/schema-invalid output (without an explicit model quota, model unavailability, or subagent spawn error), allow **at most `1` fresh cold retry** on the same round and model after re-verifying pre-run cleanliness and SHAs (the retried malformed attempt does **not** increment `carbon_rounds` / `bug_catcher_rounds`).
- On explicit model quota/unavailability/spawn error during Stage 2, OR if the `1` malformed-output retry also fails: **MUST NOT** route into `SetCarbon` / self-fallback and **MUST NOT** silently switch models.
  - **Interactive sessions**: pause and prompt via `ask_question` showing the error or raw output excerpt: *(1) Retry this in-harness Stage 2 round* (re-verifying pre-run cleanliness/SHAs without double-counting the failed attempt), or *(2) Stop and apply `needs-human-follow-up` (`review_outcome: "needs-human"`)*.
  - **Unattended `--loop` sessions**: apply `needs-human-follow-up` (`review_outcome: "needs-human"`), do NOT merge, and record `gates[]` with `name: "bug-catcher-runtime-error"`, `answer: "hold"` (counting the terminal halting attempt as `+1` toward `carbon_rounds` [or `bug_catcher_rounds` on `inherit`] so telemetry records the failed attempt; `bug_catcher_backend` names the active backend).

When the selected backend uses `claude -p` (`carbon-then-claude-code` Phase 2b or `claude-code`), fallback behavior SHALL follow `Review > Bug Catcher Fallback` (default `ask-on-error`), with **`sdd-review` itself applying hold/error labels directly in ALL modes** (standalone, `--loop`, and Post-PR Chain):

| Condition | Policy | Required Behavior |
|-----------|--------|-------------------|
| `claude` CLI absent (`command -v claude` fails) | `ask-on-error` or `always` | Under `carbon-then-claude-code` when `current_head_sha == carbon_clean_sha`, verify pre-run cleanliness/SHA and accept `carbon_clean_sha` without re-running Carbon; otherwise auto-fallback to `Gemini Carbon (High)` (checking `carbon_rounds < effective_max_rounds` under `carbon-then-claude-code` Phase 2b, or `bug_catcher_rounds < effective_max_rounds` under single-phase `claude-code`). Emit a visible warning, record `bug_catcher_backend: "gemini-carbon-high"` (if `opus_rounds == 0`) and `fallback_reason: "claude-cli-absent"` |
| `claude` CLI absent | `never` | Halt review on that PR with **`review_outcome: "errored"`** (apply `chain-failed-pre-autofix` when tracker API is reachable; never `"needs-human"`) without falling back |
| `claude -p` returns `subtype == "error_max_budget_usd"` with share exhausted (`round_budget_usd == remaining_share_usd`; post-run integrity passed) | any | Return `total_cost_usd` and `review_outcome: "interrupted"` to the top-level loop lead (never writing `work.budget.json` or releasing `work.lock` when nested); trigger `SPEC-0020` `cost_budget` when global `dollars_estimate >= max_dollars` or solo (`k == 1`) run hit `remaining_share_usd` (no fallback, no retry on `cost_budget`; if post-run integrity failed on the same run, return `"needs-human"` while still returning reported `total_cost_usd` or conservative `round_budget_usd` for `cost_budget` evaluation) |
| `claude -p` returns `subtype == "error_max_budget_usd"` with per-round cap hit (`round_budget_usd < remaining_share_usd`; post-run integrity passed) | per policy | Record `total_cost_usd` against `chain_spent_usd` / `dollars_estimate`; MUST NOT return `"interrupted"` or fire `cost_budget` while `dollars_estimate < max_dollars`. Follow the runtime-failure rows below (`ask-on-error` interactive prompts Carbon fallback, retry with higher `--max-round-usd`, or hold; `ask-on-error` `--loop` holds only this PR with `bug-catcher-runtime-error` `answer: "hold"`; `always` falls back to Carbon with `fallback_reason: "claude-round-budget-exceeded"`; `never` returns `"errored"`) |
| `claude` CLI installed but fails at runtime (auth, quota, timeout, unexpected `permission_denials` outside `--disallowedTools`, `is_error`, missing `structured_output`, non-zero exit) | `ask-on-error` (interactive) | Pause and prompt via `ask_question` showing the captured error: *(1) Fall back to `Gemini Carbon (High)` (this round or remainder of run)*, *(2) Retry Claude Code*, or *(3) Stop and apply `needs-human-follow-up` (`review_outcome: "needs-human"`)* |
| `claude` CLI installed but fails at runtime | `ask-on-error` (unattended `--loop`) | Apply `needs-human-follow-up` (`review_outcome: "needs-human"`) without silently falling back; record `gates[]` with `name: "bug-catcher-runtime-error"`, `answer: "hold"` (holds only this PR, does not stop the loop) |
| `claude` CLI installed but fails at runtime | `always` | Auto-fallback to `Gemini Carbon (High)` with warning and `fallback_reason` naming the failure |
| `claude` CLI installed but fails at runtime | `never` | Halt review on that PR with **`review_outcome: "errored"`** (apply `chain-failed-pre-autofix` when tracker API is reachable; never `"needs-human"`) without falling back |

#### Scenario: claude CLI absent triggers automatic Carbon fallback

- **WHEN** `claude-code` is selected with default fallback `ask-on-error` and `command -v claude` fails
- **THEN** `sdd-review` SHALL automatically dispatch Stage 2 using `invoke_subagent` with `Model: "Gemini Carbon (High)"` targeting `{pr-worktree-path}`, log a visible warning, and record `fallback_reason: "claude-cli-absent"`

#### Scenario: Bug Catcher Fallback never returns errored unambiguously

- **WHEN** `Bug Catcher Fallback = never` and `claude` CLI is absent OR fails at runtime (including timeout after `Bug Catcher Timeout Minutes`)
- **THEN** `sdd-review` SHALL halt review on that PR with `review_outcome: "errored"` without falling back and without labeling it `needs-human-follow-up`

#### Scenario: Installed claude CLI fails in interactive mode

- **WHEN** `claude` is on `PATH` but exits non-zero due to auth failure, quota exhaustion, or timeout in an interactive session with `Bug Catcher Fallback = ask-on-error`
- **THEN** `sdd-review` SHALL pause and prompt via `ask_question` with options to fall back to `Gemini Carbon (High)`, retry Claude Code, or stop and mark `needs-human-follow-up` (`review_outcome: "needs-human"`)

#### Scenario: Installed claude CLI fails in unattended loop mode

- **WHEN** `claude` is on `PATH` but fails at runtime during an unattended `--loop` tick with `Bug Catcher Fallback = ask-on-error`
- **THEN** `sdd-review` SHALL NOT silently fall back; it SHALL hold the PR as `needs-human-follow-up` (`review_outcome: "needs-human"`) and record `gates[]` with `name: "bug-catcher-runtime-error"`, `answer: "hold"`

#### Scenario: Expected deny-list refusal keeps valid verdict while unexpected denial triggers fallback policy

- **WHEN** `claude -p` exits `0` with `is_error: false`, `subtype: "success"`, valid `structured_output`, and passing pre/post SHA checks, and `permission_denials` contains only a command matching `--disallowedTools` (e.g., `gh pr checks --help`)
- **THEN** `sdd-review` SHALL record the denied command in the review report and **keep the verdict**; conversely, if `permission_denials` contains any entry **not** matching `--disallowedTools` (e.g., a denied `Read` or allowed `Bash` probe), `sdd-review` SHALL reject the verdict and handle it under the `Bug Catcher Fallback` table

### Requirement: Stage 2 Iterative Convergence, Declined-Item Digest, and Post-Stage-2 Ripple Check

Once Stage 1 is `CLEAN` (or overridden at Stage 1 Round `Max Rounds`, setting `stage1_approved_sha`) and CI is green, `sdd-review` SHALL run Stage 2 using cumulative round counters (`carbon_rounds` and `opus_rounds`; `bug_catcher_rounds = carbon_rounds + opus_rounds`, where a failed `claude -p` attempt that retries or falls back within the same round does not double-count, while a terminal halting attempt counts). Under default `carbon-then-claude-code`, Phase 2a runs `1..effective_max_rounds` (`carbon_rounds`) until `CLEAN` (`carbon_clean_sha`; if permanent Carbon fallback is already latched, also set `stage2_approved_sha = current_head_sha` and skip Phase 2b), then Phase 2b runs `1..effective_opus_max` (`opus_rounds`, default `3`) carrying `{digest}` forward from Phase 2a; under single-phase backends (`claude-code`, `carbon`, `inherit`), Stage 2 runs `1..effective_max_rounds`. On **every** active Stage 2 `CLEAN` exit path — Phase 2b `CLEAN`, single-phase `CLEAN`, Phase 2b Carbon-fallback `CLEAN`, and latched-fallback Phase 2a `CLEAN` — explicitly set `stage2_approved_sha = current_head_sha` before step 4. Merge checks run ONLY when `current_head_sha == stage1_approved_sha == stage2_approved_sha` with green CI:

1. When Stage 2 returns `"verdict": "BUGS_FOUND"`, the lead SHALL post the findings to the tracker, dispatch the Responder to fix them in `{pr-worktree-path}`, run tests, commit, push, reply per thread, handle post-push CI (up to `2` bounded CI-fix attempts; if still red or pending past `CI Wait Minutes`, halt as `review_outcome: "needs-human"`), and launch the next round as a **fresh cold Stage 2 instance** against the updated full PR diff (`{base-ref}...HEAD`).
2. **Declined-item digest**: Every round MUST start with zero prior reviewer chat history. When `k > 1` (or when Phase 2b starts after Phase 2a) and the Responder explicitly declined or rebutted any prior Stage 2 finding (e.g., an intentional spec-backed trade-off or verified false positive), the lead SHALL include a concise declined-item digest (`file:line` plus a 1–2 sentence factual rebuttal) in the prompt so fresh instances do not loop on intentional decisions while still auditing all code from scratch.
3. **Round-cap escalation valve**: Check the counter of the backend that just ran (or is about to run): `carbon_rounds >= effective_max_rounds` for `carbon-then-claude-code` Phase 2a and Phase 2b Carbon fallback; `opus_rounds >= effective_opus_max` for Phase 2b Opus; and `bug_catcher_rounds >= effective_max_rounds` (`carbon_rounds + opus_rounds`) for single-phase `claude-code` (including when fallen back to Carbon), `carbon`, and `inherit`. If a post-review `BUGS_FOUND` verdict hits its backend's cap, OR a pre-review entry cap is reached (`carbon_rounds >= effective_max_rounds` on ripple re-entry / Phase 2b Carbon fallback, `bug_catcher_rounds >= effective_max_rounds` on single-phase ripple re-entry or single-phase Carbon fallback, or `opus_rounds >= effective_opus_max` on ripple re-entry into Phase 2b — halting on entry without running an extra round), automatic iteration MUST halt. In interactive sessions, the lead SHALL prompt via `ask_question`: *(a) Continue for another `N` rounds (default `+5`)* (on a post-review `BUGS_FOUND` cap hit, dispatches Responder fixes then re-reviews; on a pre-review entry-cap hit with zero open findings, raises the applicable cap and launches the blocked review round directly on `current_head_sha` after pre-run cleanliness/SHA verification without dispatching Responder or resetting Phase 2b fallback state), *(b) Stop and mark the PR `needs-human-follow-up` (`review_outcome: "needs-human"`) with remaining findings*, or *(c) Approve and merge anyway* (sets `stage2_approved_sha = current_head_sha` and routes through step 4 below so earlier Stage 2 fix commits still receive a ripple check). In unattended `--loop` runs, the lead SHALL take `(b)` (`needs-human-follow-up`, no merge) and record `gates[]` with `name: "max-rounds-reached"`, `answer: "hold"`.
4. **Bounded conditional post-Stage-2 ripple check**:
   - **Zero-commit fast path**: Whenever Stage 2 exits toward merge (whether `"CLEAN"` on Round 1, `"CLEAN"` on Round `k > 1` after all findings were declined with zero commits, OR `"Approve and merge anyway"` with zero commits; `stage2_approved_sha = current_head_sha` is already set on every active `CLEAN` / `"Approve and merge anyway"` exit) and **`current_head_sha == stage1_approved_sha`**, `sdd-review` MUST skip Stage 1 (`post_stage2_ripple_checked: false`), set `stage2_approved_sha = current_head_sha`, and proceed directly to merge checks.
   - **When `current_head_sha != stage1_approved_sha` (1+ Responder commits pushed since Stage 1 approved)**: Initialize `p = 0`, `ripple_pass_cap = 2`, `re_entry = 0`, and `re_entry_cap = 1` once per review pipeline, and `sdd-review` SHALL run a cold Stage 1 (`Model: "flash"` / configured `Ritual Model`) ritual and cross-artifact ripple check on `current_head_sha` (`post_stage2_ripple_checked: true`), incrementing `p += 1` on **every** entry into `Ripple` (bounded by `ripple_pass_cap` and `re_entry_cap` non-passive-doc ripple re-entries into Stage 2), separating pre-Responder pass-cap escalation from post-Responder diff classification:
     - On any ripple pass `CLEAN`: set `stage1_approved_sha = current_head_sha`, and also set `stage2_approved_sha = current_head_sha` whenever `current_head_sha != stage2_approved_sha` (since all commits since `stage2_approved_sha` were already verified passive-doc-only before that pass ran), and proceed to merge checks.
     - When ripple pass `p` is NOT `CLEAN` and `p >= ripple_pass_cap`: escalate **before** dispatching Responder (unattended `--loop`: `needs-human-follow-up` `answer: "hold"` at `current_head_sha`; interactive `ask_question`: `Override` sets `stage1_approved_sha = current_head_sha` [plus `stage2_approved_sha = current_head_sha` only if `current_head_sha == stage2_approved_sha` or `git diff --name-only {stage2_approved_sha}..{current_head_sha}` is strictly passive-doc-only]; `Continue` raises `ripple_pass_cap += 1` and proceeds to Responder fix + CI/conflict check).
     - After **every** Responder ripple fix push (including post-`Continue` fixes), inspect `git diff --name-only {stage2_approved_sha}..{current_head_sha}`:
       - If **every** path matches `Review > Passive Doc Globs` (default `docs/**, README.md, CHANGELOG.md, LICENSE*` — explicitly excluding `skills/**`, `references/**`, `scripts/**`, `evals/**`, `templates/**`, `docs-site/**`, `AGENTS.md`, `GEMINI.md`, `CLAUDE.md`, and all code/script/test/config files): run the next ripple pass (`Ripple` increments `p += 1`).
       - If **any** path falls outside `Passive Doc Globs` (executable code, scripts, tests, config, OR executable plugin markdown such as `skills/**` and `references/**`): if `re_entry < re_entry_cap`, increment `re_entry += 1`, ensure `ripple_pass_cap >= p + 1` so the post-re-entry ripple check can run, and re-enter Stage 2 continuing per-phase counters (under `carbon-then-claude-code`, Phase 2a checks `carbon_rounds < effective_max_rounds` via the entry-cap escalation gate, then once `CLEAN` sets `stage2_approved_sha = current_head_sha` and bypasses Phase 2b if permanent Carbon fallback is latched or else checks `opus_rounds < effective_opus_max` via the Phase 2b entry-cap gate; under single-phase `claude-code`, `carbon`, or `inherit`, check `bug_catcher_rounds < effective_max_rounds` via the entry-cap escalation gate, routing directly to `Carbon` on `claude-code` if permanent Carbon fallback is latched). If `re_entry >= re_entry_cap`, pause at `RipCodeGate` (unattended `--loop`: `needs-human-follow-up` `answer: "hold"`; interactive `ask_question`: `Continue` increments `re_entry += 1`, raises `re_entry_cap += 1`, and ensures `ripple_pass_cap >= p + 1` before `PreS2`, whereas explicit dual `Override` sets both `stage1_approved_sha = stage2_approved_sha = current_head_sha` before merge checks).

#### Scenario: Fix commit triggers fresh cold Round 2 with declined-item digest

- **WHEN** Stage 2 Round 1 returns two bugs, the Responder fixes bug 1, declines bug 2 with a factual spec-backed rebuttal, pushes, and CI passes
- **THEN** the lead SHALL spawn a fresh cold Stage 2 Round 2 against the updated `base...HEAD` diff passing only the concise declined-item digest for bug 2

#### Scenario: Round 10 still finds bugs

- **WHEN** Stage 2 Round `10` (with default `Max Rounds = 10`) returns `"verdict": "BUGS_FOUND"`
- **THEN** the lead SHALL stop iterating and ask the user via `ask_question` (`continue +5` / `needs-human-follow-up` / `approve and merge anyway` routing through step 4 if commits were pushed), or hold as `needs-human-follow-up` (`review_outcome: "needs-human"`, `gates[]` `name: "max-rounds-reached"`, `answer: "hold"`) in unattended `--loop`

#### Scenario: Zero commits since Stage 1 approved skips post-Stage-2 ripple check

- **WHEN** Stage 2 exits `CLEAN` (on Round 1 OR on Round `k > 1` after all prior findings were declined with zero commits) and `current_head_sha == stage1_approved_sha`
- **THEN** the lead SHALL skip the post-Stage-2 Stage 1 re-check, record `post_stage2_ripple_checked: false`, and proceed directly to approval/merge checks

#### Scenario: Stage 2 fix commits trigger bounded ripple check (max 2 passes, max 1 non-passive re-entry)

- **WHEN** Stage 2 pushes fix commits (`current_head_sha != stage1_approved_sha`) and later exits to step 4
- **THEN** the lead SHALL run at most `2` cold Stage 1 `flash` ripple checks (`post_stage2_ripple_checked: true`); edits strictly matching `Passive Doc Globs` on pass `2` are exempt from re-running Stage 2, while edits to `skills/**`, `references/**`, or any code/script/test/config file allow at most `1` Stage 2 re-entry continuing per-phase counters (`carbon_rounds` vs `effective_max_rounds`, then `opus_rounds` vs `effective_opus_max` unless permanent Carbon fallback is latched) before escalating (`ask_question` interactive / `needs-human-follow-up` `answer: "hold"` in `--loop`)

### Requirement: Tracker Review Submission, Responder Protocol, and Merge

The `sdd-review` lead SHALL own all tracker review submissions; Stage 2 MUST NOT submit reviews directly.

- **GitHub**: Cache viewer identity once per run via `gh api user --jq .login` (`HTTP 403` indicates a GitHub App installation token) and fetch `pr.author` (`{is_bot, login}`). When `viewer == pr.author.login` OR (`gh api user` returned `HTTP 403` AND (`pr.author.is_bot == true` or `pr.author.login` matches `app/*` / `*[bot]`)), the lead SHALL submit `event=COMMENT` **directly** with first-line header `## SDD Review Verdict: APPROVE` or `## SDD Review Verdict: REQUEST_CHANGES` (never attempting native `APPROVE` or `REQUEST_CHANGES` first). Otherwise submit native `APPROVE`, `COMMENT`, or `REQUEST_CHANGES` via `gh api repos/{owner}/{repo}/pulls/{number}/reviews`, using line-level comments where applicable.
- **Gitea**: Submit via `tea api --login {login} -X POST repos/{owner}/{repo}/pulls/{number}/reviews -d @-` and re-read `.../reviews` to confirm.
- **GitLab**: Post line and summary threads with `glab mr note create`, use `glab mr approve` for `APPROVE`, or leave unresolved threads (and `glab mr revoke` any prior approval) for `REQUEST_CHANGES`, then confirm via `glab mr note list`.

**Responder protocol**: For blocking Stage 1, Stage 2, or post-Stage-2 ripple findings, the Responder SHALL operate inside `{pr-worktree-path}` synced to `{expected-head-sha}` per Pre-Review Gates step 6 (never running `git pull`; **always** verifying wrong-branch attachment first and `rev-parse --show-toplevel` matching resolved `{target_path}` in Case 2, empty `git status --porcelain -unormal` exiting `0`, and no active git sequencer operation (`rebase-merge`, `rebase-apply`, `MERGE_HEAD`, `CHERRY_PICK_HEAD`, `REVERT_HEAD`, `BISECT_LOG` under `rev-parse --path-format=absolute --git-dir`) **before** skipping sync when `HEAD == {remote_head_sha}` or making any edit; when `HEAD != {remote_head_sha}`, verifying `unpushed_count == 0` [strictly against `remote_head_sha` in Case 1; also allowing non-empty `prev_remote_sha` and commit-verified `sdd-last-synced-sha` / `<git-common-dir>/sdd-last-synced/<sha256>` in Case 2] and no added-path collision with existing untracked/ignored local files via `diff --name-only --no-renames --diff-filter=A HEAD {remote_head_sha}` checked with `lexists` — all exiting `0` — before syncing with `--no-overwrite-ignore` [`merge --ff-only`, or Case 2 attached force-push `checkout -B {branch-name}`, or Case 2 detached `checkout --detach`] with **no `reset --hard` fallback**; if any guard or sync command exits non-zero, holding untouched with `review_outcome: "needs-human"` preserving cumulative round/backend counters), apply fixes, run relevant tests, commit and push via `git -C {pr-worktree-path} push origin HEAD:refs/heads/{branch-name}` (updating `{expected-head-sha}` and, in Cases 2–4, refreshing `{target_path}`'s `$(git -C {target_path} rev-parse --path-format=absolute --git-dir)/sdd-last-synced-sha` and appending/deduplicating (last `64` SHAs) into `$(git -C {lead-workspace} rev-parse --path-format=absolute --git-common-dir)/sdd-last-synced/<sha256("refs/heads/" + branch-name)>` before any subsequent step 6 sync), and reply to each review comment indicating how it was addressed (e.g., `"Fixed in abc1234"`). After **every Responder push**, the lead MUST re-run `scripts/sdd-check-conflicts.py --diff -` (within the 2-attempt post-push fix cap; blocks approval/merge if markers appear) and verify CI (with the 30-second check-registration grace window if CI workflows exist). If post-push CI fails after a Responder commit, the Responder owns up to **`2` bounded CI-fix attempts** (inspecting failed logs via `gh run view --log-failed` / Gitea / GitLab trace); if CI remains red or pending past `CI Wait Minutes` after `2` attempts, apply `needs-human-follow-up` and halt that PR with `review_outcome: "needs-human"`. When declining a waivable finding (conflicting requirements, intentional trade-off, or verified false positive), the Responder SHALL reply with a factual reason and report the concise rebuttal to the lead for the stage-scoped declined-item digest (Stage 1 or Stage 2).

**Re-evaluation and merge**: After convergence with passing CI, if `--no-merge` is NOT set:

- On GitHub, inspect `gh pr view {number} --json mergeStateStatus,mergeable`. If `mergeStateStatus == "BLOCKED"`, the lead MUST skip `gh pr merge` cleanly and report `"Approved — ready for human merge (branch protection: BLOCKED)"`.
- Otherwise merge using `Review > Merge Strategy` (default `squash`), **guarded against last-second unreviewed pushes**: pass `--match-head-commit {expected-head-sha}` to `gh pr merge`, `--sha {expected-head-sha}` to `glab mr merge`, and verify `.head.sha == {expected-head-sha}` immediately before Gitea merge (passing `head_commit_id` where supported). If the remote head SHA moved before merge, MUST NOT retry unguarded — post a note (and revoke approval via `glab mr revoke` on GitLab) stating the prior approval was invalidated by unreviewed push `{new-sha}`, leave the PR open and unmerged with `head_sha_at_iteration_end = {expected-head-sha}`, and return **`review_outcome: "interrupted"`** so both `sdd-review --loop` and `sdd-work --loop` (Condition #1 & drain) automatically review `{new-sha}` on the next tick.
- On split-host setups (tracker host differs from code host), verify the PR body carries no close keyword matching an issue/PR on the code host (rewriting to `Tracker: {tracker-owner}/{tracker-repo}#{issue-number}`) and explicitly close the linked tracker issue after merge.
- After every successful merge, trigger best-effort Tier 1 `qmd` updates of both `{repo}-code` and `{repo}-issues` (SPEC-0019), emitting one-line warnings on failure without failing the merge.

#### Scenario: Same-author or GitHub App bot PR avoids HTTP 422

- **WHEN** `gh api user` matches `pr.author.login` (or returns `HTTP 403` for a bot/`app/*` PR author)
- **THEN** the lead SHALL submit `event=COMMENT` directly with `## SDD Review Verdict: APPROVE` or `## SDD Review Verdict: REQUEST_CHANGES` without first calling `APPROVE` or `REQUEST_CHANGES`

#### Scenario: Branch protection blocks merge

- **WHEN** a PR converges to `APPROVE` with green CI, `--no-merge` is off, and GitHub reports `mergeStateStatus: "BLOCKED"`
- **THEN** the lead SHALL skip `gh pr merge` cleanly and report `"Approved — ready for human merge (branch protection: BLOCKED)"`

#### Scenario: No-merge mode

- **WHEN** a PR converges to `APPROVE` and `--no-merge` IS set
- **THEN** the lead SHALL submit the approval verdict without merging and report `"approved, pending manual merge"`

#### Scenario: Tier 1 index refresh after merge

- **WHEN** a PR is merged successfully
- **THEN** the lead SHALL trigger best-effort Tier 1 `qmd` updates of `{repo}-code` and `{repo}-issues` (emitting a one-line warning if either fails)

### Requirement: Epic Closure on Story Completion

After a successful merge, `sdd-review` SHALL check whether the closed story's parent epic (parsed via `PR Conventions > Ref Keyword`, default `Part of`) should also be closed. If zero open child stories remain under that epic, the skill SHALL close the epic automatically with a comment noting all child stories have merged.

#### Scenario: All stories merged — epic closed

- **WHEN** a PR is merged, the linked story issue is closed, and no other open child stories reference the parent epic
- **THEN** the skill SHALL close the parent epic issue and post `"All child stories have been merged. Closing epic automatically."`

#### Scenario: Some stories still open — epic remains open

- **WHEN** at least one sibling child story under the parent epic remains open
- **THEN** the skill SHALL leave the parent epic open

#### Scenario: No epic reference or closure API error

- **WHEN** the PR body has no epic reference, OR the epic closure API call fails
- **THEN** the skill SHALL skip silently when no epic reference exists, or log a warning in the final report when closure fails, without failing the merge

### Requirement: Dry Run Mode

`sdd-review` SHALL support `--dry-run` to preview which PRs would be reviewed, their CI status, and their round-robin pair assignment without creating worktrees, spawning subagents or `claude -p` processes, submitting reviews, pushing commits, or merging PRs.

#### Scenario: Dry run output

- **WHEN** a user runs `sdd-review 101 102 103 --dry-run`
- **THEN** the output SHALL include the `## Dry Run` heading, a preview table with columns `#, PR, Title, Branch, CI, Pair` assigned round-robin, and end with `"No reviews submitted. No merges performed."` with zero side effects

### Requirement: Configuration Resolution

`sdd-review` SHALL read `### SDD Configuration` → `#### Review` from the active project memory file (`AGENTS.md`, then `GEMINI.md`, then `CLAUDE.md`) per SPEC-0014. `sdd-review` MUST NOT write to the project memory file (consumer only) and MUST NOT read `.claude-plugin-design.json`.

| Key | Default | Values / Purpose |
|-----|---------|------------------|
| `Max Pairs` | `2` | Maximum concurrent reviewer-responder pairs |
| `Merge Strategy` | `squash` | `squash`, `merge`, or `rebase` |
| `Auto Cleanup` | `false` | Auto-remove merged per-PR worktrees (`<canonical-pr-worktree-path> != <canonical-lead-workspace>`), branch refs, and best-effort `git update-ref -d refs/sdd/review-base/{pr-number}` when `true` |
| `Ritual Model` | `flash` | Antigravity subagent tier for Stage 1 SDD Ritual Reviewer |
| `Bug Catcher Backend` | `carbon-then-claude-code` | `carbon-then-claude-code`, `claude-code`, `carbon`, or `inherit` |
| `Bug Catcher Opus Max Rounds` | `3` | Phase 2b Opus round cap under `carbon-then-claude-code` (CLI override `--opus-max-rounds N`) |
| `Bug Catcher Max Round USD` | `5.00` | Per-round `--max-budget-usd` cap under `--loop` (`min(cap, remaining_share_usd)`; `0` disables; CLI override `--max-round-usd X`) |
| `Bug Catcher Model` | `opus` | Model passed to `claude -p --model` |
| `Bug Catcher Effort` | `high` | Effort passed to `claude -p --effort` |
| `Bug Catcher Fallback` | `ask-on-error` | `ask-on-error`, `always`, or `never` (`errored`) |
| `Bug Catcher Timeout Minutes` | `15` | Per-invocation wall-clock timeout for `claude -p` (`subprocess.Popen(..., start_new_session=True)` + `SDD_BUG_CATCHER_RUN_ID` & live descendant reaping) |
| `CI Wait Minutes` | `10` | Bounded wait ceiling for pending CI checks before returning `blocked-ci` |
| `Passive Doc Globs` | `docs/**, README.md, CHANGELOG.md, LICENSE*` | Strict allowlist of passive-doc paths exempt from re-running Stage 2 after a post-Stage-2 ripple fix |
| `Max Rounds` | `10` | Per-stage round cap before prompting the user |

CLI flags (`--pairs`, `--backend`, `--max-rounds`, `--opus-max-rounds`, `--max-round-usd`, `--bug-catcher-timeout`, `--ci-wait-minutes`, `--no-merge`) SHALL override project memory file values for the current run.

#### Scenario: Defaults applied when Review subsection is absent

- **WHEN** the active project memory file omits `#### Review`
- **THEN** `sdd-review` SHALL apply `Max Pairs = 2`, `Merge Strategy = squash`, `Auto Cleanup = false`, `Ritual Model = flash`, `Bug Catcher Backend = carbon-then-claude-code`, `Bug Catcher Opus Max Rounds = 3`, `Bug Catcher Max Round USD = 5.00`, `Bug Catcher Model = opus`, `Bug Catcher Effort = high`, `Bug Catcher Fallback = ask-on-error`, `Bug Catcher Timeout Minutes = 15`, `CI Wait Minutes = 10`, `Passive Doc Globs = docs/**, README.md, CHANGELOG.md, LICENSE*`, and `Max Rounds = 10`

#### Scenario: Project memory file is never modified

- **WHEN** `sdd-review` completes any run (normal, `--dry-run`, or errored)
- **THEN** the active project memory file SHALL remain unmodified

### Requirement: Reporting

`sdd-review` SHALL emit a structured summary report after all PRs complete, preserving the `Results` table (`PR, Title, CI, Review, Merge, Status`) and `Worktrees` counts (`Reused`, `Created`, `Cleaned up`), plus per-PR Stage 1/Stage 2 round counts, Stage 2 backend/fallback reason, post-Stage-2 ripple check status, skipped CI PRs, `Needs Human Follow-up` details, and epic closure status.

#### Scenario: Report contents after mixed batch

- **WHEN** a review run finishes with one merged PR (clean on Stage 2 Round 1), one merged PR using Carbon fallback after 2 Stage 2 rounds plus a final ripple pass, and one PR held at Round 10
- **THEN** the final report SHALL display the `Results` table, `Worktrees` section, `Needs Human Follow-up` section, and Stage 1/Stage 2 round counts, backend/fallback details, and post-Stage-2 ripple status for each PR

### Requirement: Error Handling

`sdd-review` SHALL isolate per-PR errors so a failure on one PR does not abort the rest of the batch (except `qmd` unreachability, which hard-stops per ADR-0024).

#### Scenario: Single PR API or merge conflict failure

- **WHEN** fetching, reviewing, pushing, or merging PR `#102` fails due to a tracker error or merge conflict
- **THEN** the skill SHALL log the PR number and actionable error details, leave `#102` unmerged for human follow-up, and continue processing remaining PRs

#### Scenario: Worktree preservation on failure

- **WHEN** a Responder fails to push or a PR remains unresolved (`needs-human-follow-up`)
- **THEN** the skill SHALL preserve `.sdd/worktrees/{branch-name}` even when `Auto Cleanup = true`

## Implementation

> Call graphs generated from current codebase. Re-run `sdd-spec --update SPEC-0009` after implementation to refresh.

### Requirement-to-Function Mapping

**REQ "Pre-Review Gates and Context Loading"**: functions `sdd-check-conflicts.main()` → `sdd-check-conflicts.scan_diff_text()` (`sdd-check-conflicts._scan_indexed_lines()`)

**REQ "Reporting"** (paired with SPEC-0020 telemetry): functions `sdd-telemetry.cmd_append()` → `sdd-telemetry._build_record_from_args()`, `sdd-telemetry.validate_record()`, `sdd-telemetry.cmd_validate()` → `sdd-telemetry.validate_record()`

### Call Graph

<!-- Call graph: review|responder|conflict|telemetry|worktree|loop|bug, generated 2026-12-28 -->
```mermaid
graph TD
    N0["sdd-check-conflicts._scan_indexed_lines"]
    N16["sdd-telemetry.validate_record"]
    N17["sdd-telemetry._build_record_from_args"]
    N18["sdd-telemetry.cmd_append"]
    N19["sdd-telemetry.cmd_validate"]
    N2["sdd-check-conflicts.scan_diff_text"]
    N21["test_sdd_helpers.run_script"]
    N22["test_sdd_helpers._git"]
    N23["test_sdd_helpers._init_repo"]
    N24["test_sdd_helpers.TestCheckConflicts.test_detects_paired_conflict_markers_in_diff"]
    N25["test_sdd_helpers.TestTrackerSync.test_submodule_resolves_to_submodule_worktree_not_git_modules"]
    N26["test_sdd_helpers.TestStashGuard.test_catches_git_dash_c_worktree_from_main_checkout"]
    N29["build_preview.build_preview_data"]
    N30["build_preview.render_html"]
    N32["build_preview.main"]
    N35["test_build_preview.BuildPreviewTests.test_html_csp_theming_escaping_and_compact"]
    N41["graph.build_graph"]
    N52["test_graph.PrdNodeTests.test_client_review_prd_governing_nothing_is_not_an_orphan"]
    N55["&lt;framework-entry&gt;::test::py-unittest ⟨framework entry callback⟩"]
    N6["sdd-check-conflicts.main"]
    N18 --> N16
    N18 --> N17
    N19 --> N16
    N23 -->|5x| N22
    N24 --> N21
    N25 --> N21
    N25 --> N22
    N25 -->|2x| N23
    N26 --> N22
    N26 --> N23
    N26 -->|3x| N21
    N29 -->|3x| N41
    N32 --> N29
    N32 --> N30
    N35 --> N30
    N35 -->|2x| N29
    N55 -->|entry| N24
    N55 -->|entry| N25
    N55 -->|entry| N26
    N55 -->|entry| N35
    N55 -->|entry| N52
    N6 -->|2x| N2
%% Showing top 20 nodes by connectivity; 36 nodes omitted. Use cgg with --filter to refine.
%% Showing entry points + main flow; internal helpers omitted
```
