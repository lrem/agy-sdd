---
status: accepted
date: 2026-12-28
decision-makers: Remigiusz Modrzejewski (lrem)
extends: [ADR-0010, ADR-0028, ADR-0030, ADR-0038]
governs: [SPEC-0009, SPEC-0020]
related: [ADR-0034, ADR-0037]
---

# ADR-0039: Two-Stage PR Review — Cheap SDD Ritual Gate Followed by Iterative Cold-Context Adversarial Bug Catcher

## Context and Problem Statement

While developing the `agy-sdd` plugin itself, four recurring classes of substantive bugs slipped past the existing `sdd-work` and `sdd-review` workflow and were caught only during external Claude Code reviews: (1) unverified external CLI flags and runtime/tool API contracts, (2) shell, OS, and git-topology portability traps (such as macOS Bash 3.2 `set -u`, BSD vs. GNU utilities, and linked worktrees/submodules), (3) silent false negatives on empty/malformed inputs and parser/numeric boundary edge cases, and (4) auth/API status edge cases alongside cross-artifact spec/ADR/docs-site ripple omissions.

Four compounding root causes explain why `sdd-review` missed these defects:

1. **Ceremony dilution and spec-checklist bias**: Almost all of `skills/sdd-review/SKILL.md` is dedicated to SDD rituals (conflict markers, Tier 4 sync, `qmd` missing-reference retrieval, constitution citation verification, bot/same-author `HTTP 422` handling, Tier 1 index updates, and epic closure). Actual code quality was reduced to a single line and constrained by the rule that reviews *"MUST reference specific spec acceptance criteria"*.
2. **Model down-tiering and Orchestrator executor inheritance**: `sdd-review` routed Stage 1 and `size/S`–`size/M` reviews to `Model: "flash"`, while `Model: "inherit"` during an Orchestrator execution turn inherits the cheaper executor model rather than the frontier planner. Explicit `Model: "flash"` even downgraded manual Claude Opus review sessions.
3. **Correlated same-family blind spots**: Reviewing Gemini-authored code exclusively with a Gemini model shares the priors behind plausible-looking CLI flag and API hallucinations (especially when mocked unit tests pass).
4. **Context anchoring**: Inline `N == 1` execution inside `sdd-work` and author-framed prompts anchor the reviewer on the implementation's happy path rather than trying to break it from a cold start.

How should `sdd-review` separate mechanical SDD compliance from deep, SDD-free adversarial bug-finding across cold-context subagents, combine `Gemini Carbon (High)` with Claude Code (Opus, High effort) using a stable prefix-matchable wrapper command, and iterate to defect convergence while controlling cost and approval prompts?

## Decision Drivers

* **Bug-detection depth over artificial round caps**: Fixes pushed to address review findings risk leaving defects only partially resolved or introducing new bugs, so each fix commit must be re-reviewed (and followed by further fixes if needed) until zero defects remain rather than stopping prematurely at ADR-0010's single round.
* **Cognitive separation and system-scope defect hunting**: Keep SDD governance rituals, formatting checks, and cross-artifact ripple scanning completely separate from SDD-free defect hunting, and judge the *resulting system* (including unchanged lines that conflict with or defeat a change) rather than only the changed diff lines.
* **Cold-context isolation and cross-model diversity**: Both reviewer roles must start without author narrative; running `Gemini Carbon (High)` first to converge cheap rounds and following with Claude Code (Opus, High effort) breaks correlated blind spots while reducing Claude Code quota spend and unsandboxed `run_command` approval prompts (which otherwise fire on every Opus round under unstable inline command lines).
* **Cost control via staged gating**: Run the cheap mechanical SDD ritual gate first, then in-harness `Gemini Carbon (High)` convergence (zero Claude Code USD and zero unsandboxed shell prompts), spending Claude Code Opus High quota only on PRs that already pass CI, conflict markers, spec checks, ripple checks, and Carbon convergence.
* **Bounded convergence with human escalation**: Iterative bug-catching loops must converge on defect-only findings and pause for the user if the round cap is reached with an unresolved bug.
* **Tracker-agnostic boundary and existing workflow compatibility**: Analyzers must remain free of tracker API ceremonies and compose cleanly with `sdd-work`'s Post-PR Chain (ADR-0030) and `--loop` autonomous mode (ADR-0028).

## Considered Options

* **Option 1 — Single combined reviewer with upgraded model tier**: Keep ADR-0010's single reviewer role and 1-round limit, escalate its model to frontier tier, and expand its prompt with bug-hunting guidance.
* **Option 2 — Parallel two-reviewer fan-out (single round)**: Run a cheap SDD Ritual Reviewer and an Adversarial Bug Catcher concurrently in one bounded round.
* **Option 3 — Staged two-reviewer pipeline with cold-context subagents and iterative convergence**: Run a cheap Stage 1 SDD Ritual Reviewer (rounds `1..Max Rounds`) to gate Stage 2 SDD-free Adversarial Bug Catcher — defaulting to **Carbon-first, Opus-second** (`carbon-then-claude-code`: Phase 2a `Gemini Carbon (High)` rounds `1..Max Rounds`, followed by Phase 2b headless Claude Code Opus High via bundled `{plugin-root}/scripts/sdd-bug-catcher.py run` rounds `1..Bug Catcher Opus Max Rounds`, default `3`; single-backend `claude-code`, `carbon`, and `inherit` remain selectable) — followed by a conditional cheap Stage 1 ripple check when Stage 2 pushed fixes.
* **Option 4 — Ritual-only `sdd-review` with manual external review**: Narrow `sdd-review` strictly to SDD rituals and `--no-merge` handoff, leaving all bug hunting to manual human or out-of-band Claude Code runs.

## Decision Outcome

Chosen option: **"Option 3 — Staged two-reviewer pipeline with cold-context subagents and iterative convergence"**, because it isolates SDD bureaucracy from deep system-scope bug hunting, gates expensive Opus compute behind both a cheap mechanical pass and `Gemini Carbon (High)` convergence, keeps cross-harness and cross-model diversity via a stable prefix-matchable installed-plugin wrapper script (`{plugin-root}/scripts/sdd-bug-catcher.py run`), and replaces the brittle 1-round cap with convergence-driven iteration bounded by user escalation valves.

### Sub-decision 1: Two Separate Cold-Context Reviewer Roles

Both reviewers SHALL execute as separate subagents or processes with fresh cold context — never inline inside an `sdd-work` worker or lead turn (including `N == 1` single-issue runs) — **except** when subagent spawning itself fails at the harness level, triggering degraded **comment-only sequential fallback**. In degraded sequential fallback, `sdd-review` MUST warn that cold-context isolation was unavailable, inspect diffs via `--name-only` plus targeted excerpts, post findings strictly as `COMMENT` reviews (never `APPROVE`), MUST NOT auto-fix or merge, and MUST exit with `review_outcome: "needs-human"` (`needs-human-follow-up`, `bug_catcher_backend: "skipped"`).

When subagents are available, reviewers receive zero author narrative or happy-path summaries — only diff, `{pr-worktree-path}`, and artifact pointers. Before Stage 1 Round 1, the lead rejects cross-repository fork PRs before fetching (including Gitea deleted-fork PRs where `.head.repo == null`), captures/refreshes `{expected-head-sha}` when starting that PR's own pre-review gates (not when initially queued behind earlier PRs), serializes Step 6 fetches in `{lead-workspace}` across concurrent pairs (avoiding shared `.git/FETCH_HEAD` races and ref lock contention), snapshots `prev_remote_sha = git rev-parse --verify --quiet refs/remotes/origin/{branch-name}` (empty if absent), verifies remote HEAD via `git ls-remote --heads origin refs/heads/{branch-name}` equals `{expected-head-sha}` **before** updating `refs/remotes/origin/{branch-name}`, fetches via `git fetch --refmap="" origin refs/heads/{branch-name} +refs/heads/{base-branch}:refs/sdd/review-base/{pr-number}` (`--refmap=""` suppresses opportunistic `remote.origin.fetch` updates to `refs/remotes/origin/{branch-name}` so an aborted guard never clobbers `prev_remote_sha`, and storing `{base-ref}` at per-PR `refs/sdd/review-base/{pr-number}` never overwrites a stacked parent PR's `refs/remotes/origin/{base-branch}` tracking ref or races with concurrent pairs), promotes `refs/remotes/origin/{branch-name}` via `git update-ref refs/remotes/origin/{branch-name} {remote_head_sha}` **only after** the Case 1–4 pre-sync guards and sync/worktree-add succeed, and resolves canonical `{pr-worktree-path}` without bottom-up `isdir && !islink` ancestor guessing: for a **relative** `Worktrees > Base Dir` (default `.sdd/worktrees/`), canonicalize only `{lead-workspace}` via `realpath`, strip at most one trailing `/` from `{Base Dir}` (keeping `{branch-name}` unstripped), reject empty, `.`, or `..` segments in both `{Base Dir}` and `{branch-name}`, and walk **top-down** from `<canonical-lead-workspace>` verifying every component of `{Base Dir}` and `{branch-name}` is not a symlink via `os.path.islink` / `[ -L ]` (never calling `realpath` on any path below `<canonical-lead-workspace>`). For an **absolute** `{Base Dir}`, strip the leading `/` and at most one trailing `/` from `{Base Dir}` (keeping `{branch-name}` unstripped), reject empty, `.`, and `..` segments in both, and walk existing directory prefixes top-down from `/`, resolving via `realpath` only while searching for `<canonical-lead-workspace>`: as soon as any prefix's `realpath` equals `<canonical-lead-workspace>` OR the first non-existent component is reached, stop calling `realpath` and verify every remaining `{Base Dir}` component and every `{branch-name}` component up to `{target_path}` is not a symlink via `os.path.islink` / `[ -L ]` (handling OS/home symlinks such as `/tmp -> /private/tmp` and `/var/folders -> /private/var/folders` while never calling `realpath` on `{target_path}` itself or on symlinked subdirectories inside `{lead-workspace}`). **Aliasing guard**: if `{target_path} == <canonical-lead-workspace>` (or is an ancestor of `<canonical-lead-workspace>`), NEVER enter `prunable` cleanup or Cases 2–4 — handle strictly as Case 1 if `{lead-workspace}` has `refs/heads/{branch-name}` checked out, else hold untouched as `needs-human` (and guard `Auto Cleanup` and post-Stage-2 `reset`/`clean` by `<canonical-pr-worktree-path> != <canonical-lead-workspace>` rather than `{pr-worktree-path} == {target_path}`). Match `git worktree list --porcelain` by canonical path (never global `git worktree prune`; removing only a missing unlocked `prunable` `{target_path}` using the matched porcelain `<porcelain-worktree-path>` when `detached` or attached to `refs/heads/{branch-name}` with `unpushed_count == 0`, checked via `git rev-list --count <sha> ^{remote_head_sha}` plus optional `^{prev_remote_sha}` [when non-empty in Cases 2–4 / `prunable` cleanup] and optional `^{last_synced_sha}` [in Cases 2, 3, and 4 AND stale `prunable` cleanup — NEVER Case 1 — reading `{target_path}`'s per-worktree `sdd-last-synced-sha` (via `--path-format=absolute --git-dir` in Case 2, or matching `<git-common-dir>/worktrees/<id>/gitdir` — stripping trailing whitespace and resolving relative contents against `<git-common-dir>/worktrees/<id>` via lexical `normpath(join(entry_dir, raw_gitdir))` — against `<porcelain-worktree-path>/.git` for `prunable` entries) AND the common gitdir per-branch file `<git-common-dir>/sdd-last-synced/<sha256("refs/heads/" + branch-name)>` (written/refreshed in `{target_path}`'s per-worktree `sdd-last-synced-sha` AND appended/deduplicated into a bounded list [last `64` SHAs, newline-delimited] in `<git-common-dir>/sdd-last-synced/<sha256("refs/heads/" + branch-name)>` on every successful Case 2–4 resolution including Case 2 clean no-ops and Responder pushes, and unconditionally merged/appended from per-worktree `sdd-last-synced-sha` into that per-branch list *before* `worktree remove --force` deletes the worktree admin dir on `prunable` cleanup), appending each commit-verified SHA independently only when `git cat-file -e "${sha}^{commit}"` exits `0` so GC-pruned SHAs never cause exit `128`, decoupled from `prev_remote_sha` being non-empty] — so sibling linked-worktree rebases, deleted-then-pruned Case 3 worktrees, and pruned remote branches never wedge untouched review worktrees; holding `prunable`-on-disk, wrong-branch, `locked`-missing, symlinked, or unregistered `lexists` paths untouched). All disk-existence and added-path collision checks use `lstat` / `os.path.lexists` (`[ -e "$p" ] || [ -L "$p" ]`) so dangling symlinks are never missed. Before **any** `merge --ff-only`, `checkout -B`, `checkout --detach`, or `git worktree add -B`: in Cases 1–2, **always** verify clean `git status --porcelain -unormal` (exit `0`) and no active git sequencer operation (`rebase-merge`, `rebase-apply`, `MERGE_HEAD`, `CHERRY_PICK_HEAD`, `REVERT_HEAD`, `BISECT_LOG` under `git rev-parse --path-format=absolute --git-dir`), even when `HEAD == {remote_head_sha}` (skipping only `rev-list`, added-path collision check, and sync command when SHAs match); when `HEAD != {remote_head_sha}`, verify `unpushed_count == 0` (Case 1 stays strictly fast-forward only: `rev-list --count HEAD ^{remote_head_sha} == 0`; Cases 2–4 allow `prev_remote_sha` so clean force-pushed PR branches do not wedge `rev-list`) AND no newly-added path collisions with existing untracked/ignored local files (`diff --name-only --no-renames --diff-filter=A HEAD {remote_head_sha}`), then sync with `--no-overwrite-ignore` and **no `reset --hard` fallback**; in Cases 3–4, verify `unpushed_count == 0` for `refs/heads/{branch-name}` when local ref exists (without inspecting other worktree `W`'s working-tree status in Case 4). If any guard, sync, or `git worktree add` command (never retried with `--force`) exits non-zero, is dirty, collides, or is ahead/diverged, preserve the worktree/ref untouched, emit an actionable error, apply `needs-human-follow-up` (when reachable), and halt that PR with `review_outcome: "needs-human"`:

1. `{lead-workspace}` has `refs/heads/{branch-name}` checked out (`sdd-work` `N == 1` in-place): always verify `status --porcelain -unormal` is empty and no sequencer operation is active; skip sync if `HEAD == remote_head_sha`; otherwise only when `HEAD` is `0` ahead (`rev-list --count HEAD ^{remote_head_sha} == 0`) and added-path collision check passes, sync via `merge --ff-only --no-overwrite-ignore {remote_head_sha}` (strictly fast-forward only; no `reset --hard` or `checkout -B` fallback).
2. `target_path` already exists in `git worktree list --porcelain` (any registered entry at canonical `{target_path}`): check wrong-branch attachment first (neither `branch refs/heads/{branch-name}` nor `detached` holds untouched as `needs-human`), verify `rev-parse --show-toplevel` matches resolved `{target_path}`, and always verify `status --porcelain -unormal` is empty and no sequencer operation is active; skip sync if `HEAD == remote_head_sha` (still refreshing `sdd-last-synced-sha` to `{remote_head_sha}`); otherwise only when `unpushed_count == 0` (against `remote_head_sha`, non-empty `prev_remote_sha`, and existing commit `sdd-last-synced-sha`) and added-path collision check passes, run `git -C {target_path} merge --ff-only --no-overwrite-ignore {remote_head_sha}` if attached and `HEAD` is an ancestor of `{remote_head_sha}`, `git -C {target_path} checkout -B {branch-name} --no-overwrite-ignore {remote_head_sha}` if attached to a clean force-pushed branch, or `git -C {target_path} checkout --detach --no-overwrite-ignore {remote_head_sha}` if `detached` (no `reset --hard` fallback; never re-run `git worktree add` on an existing `target_path`).
3. `refs/heads/{branch-name}` is not checked out in any worktree and `target_path` is absent: if local ref exists and `unpushed_count == 0` (or does not exist), run `git worktree add -B {branch-name} {target_path} {remote_head_sha}` (`-B` advances only stale local branch refs; if `worktree add` exits non-zero, never retry with `--force` and hold untouched as `needs-human`).
4. `refs/heads/{branch-name}` is checked out in any other worktree `W` (`W != {lead-workspace}` and `W != {target_path}`, whether inside or outside `{lead-workspace}`) and `target_path` is absent: without inspecting `W`'s working-tree status, only when local `refs/heads/{branch-name}` has `unpushed_count == 0`, run `git worktree add --detach {target_path} {remote_head_sha}` (if `worktree add` exits non-zero, never retry with `--force` and hold untouched as `needs-human`).

Because Antigravity `Workspace: "inherit"` starts in the lead workspace rather than `{pr-worktree-path}`, both Stage 1 and Stage 2 prompts MUST pass the absolute `{pr-worktree-path}` and target it on every read, search, and probe. Responders never run `git pull`; they sync via the rules above and push via `git -C {pr-worktree-path} push origin HEAD:refs/heads/{branch-name}` (works identically in attached and detached worktrees).

* **Lead-owned pre-review gates** (run deterministically before Stage 1 spawns):
  * **Conflict-marker gate** (`scripts/sdd-check-conflicts.py --diff -`): zero-tolerance; exit `1` rejects immediately (`review_outcome: "changes-requested"`, skipping Stage 1, Stage 2, and Responder); exit `2` is treated as an input/diff error (`review_outcome: "errored"`, applying `chain-failed-pre-autofix` when tracker API is reachable), never clean. Also re-run after **every Responder push** before launching the next Stage 1, Stage 2, or ripple round or merging.
  * **Entry CI gate**: if checks are empty, inspect whether CI workflow files (`.github/workflows/*.{yml,yaml}`, `.gitlab-ci.yml`, `.gitea/workflows/*.{yml,yaml}`) or required checks exist; if none exist, treat as passing immediately; if they do exist, poll every ~5s for up to a **30-second check-registration grace window** (within `CI Wait Minutes`) before treating zero registered checks as non-triggered/passing. If checks are pending, wait up to `CI Wait Minutes` (default `10`); if still pending or red on entry, stop without spawning Stage 1, Stage 2, or `sdd-review`'s internal Responder and return `review_outcome: "blocked-ci"`.
* **Stage 1 — SDD Ritual Reviewer** (cheap tier, default `Model: "flash"` via `invoke_subagent` with `Workspace: "inherit"`):
  * Checks spec acceptance criteria, governing ADR compliance, `qmd` missing-reference retrieval (`{repo}-adrs`, `{repo}-issues`), constitution rule-citation verification (ADR-0037), and **cross-artifact ripple analysis** (checking `{pr-worktree-path}` to verify whether touched code, CLI flags, schemas, or skills contradict or require matching updates in governing specs, ADRs, references, evals, or `docs-site` pages).
  * Removes the explicit instruction to hunt for regressions or general code quality, **without forbidding** it from reporting bugs or regressions noticed opportunistically — any real defect caught on the cheap pass is accepted and fixed before Stage 2 spends frontier quota.
* **Stage 2 — Adversarial Bug Catcher** (frontier tier, fresh cold context, SDD-free system-scope prompt):
  * Prompt and context MUST be stripped of all SDD rituals, form checks, governing-comment checks, frontmatter DAG rules, constitution citation tables, and tracker API ceremonies.
  * Starts from the PR diff (`git diff --name-only {base-ref}...HEAD`, then `git diff {base-ref}...HEAD`, where `{base-ref}` is `refs/sdd/review-base/{pr-number}` fetched fresh in Pre-Review Gates step 6) and judges **the system that results from the change, not only the changed lines**. Enumerates added/changed rules, states, fields, flags, paths, functions, **aliases or variables a changed resource can resolve to** (e.g., if `A` can equal `B`, checking uses of `A` under `B`'s invariants), and **destructive operations** (`reset --hard`, `clean`, `rm`, `--force`, overwrites) whose safety the change restricts; searches the rest of the repository using trimmed `git grep -nF -- '<name>' | cut -c1-300` (opening surrounding sections only where relevant — never reading whole specs/files end-to-end). Unchanged lines are in scope when they conflict with or defeat the change (reported at the unchanged line, naming the conflicting changed line). When a diff edits specs or instructions, Stage 2 treats them as the program and walks through normal, failure, retry, and mid-flight state-change cases.
  * MUST perform **static analysis** and MAY perform **dynamic analysis where practical** (read-only or non-mutating local probes, `<cli> --help` checks, targeted boundary tests, or temporary reproductions using `/tmp` or stdin) covering:
    1. Logic, control-flow, state-machine, data-handling, and concurrency bugs.
    2. Wrong assumptions about external contracts (CLI flags, tool schemas, API and exit-status behavior, checked with `--help` or a small probe where practical).
    3. Failure, empty-input, malformed-input, and numeric-boundary behavior.
    4. Shell, OS, and git portability (linked worktrees, detached HEADs, macOS Bash 3.2).
    5. Tests that pass although the real behavior is broken.
    6. Data loss, and states with no way out.
  * Enforces a **concrete reachable-situation defect threshold** — findings must describe a real situation and what goes wrong in `evidence`; style nits, naming, formatting, speculative refactors, and hardening against impossible inputs are forbidden so iterations converge cleanly to zero bugs. See `SPEC-0009` for the canonical fixed Stage 2 prompt template (materialized in `references/review-bug-catcher.md` by Story `#42`).

### Sub-decision 2: Tracker-Agnostic Read/Test-Only Bug Catcher Boundary

The Stage 2 Bug Catcher MUST NOT edit tracked repository files, commit, push, or call GitHub, GitLab, or Gitea review APIs directly (its prompt instructs it not to run mutating git commands against the repo or live tracker API calls, using `/tmp` fixtures via test runners instead). Immediately **before** each Stage 2 run (across `carbon-then-claude-code`, `claude-code`, `carbon`, and `inherit`), the lead verifies `git -C {pr-worktree-path} status --porcelain -unormal` exits `0` with empty output and `pre_local_head_sha == pre_remote_head_sha == {expected-head-sha}` (where `pre_remote_head_sha` is the bare first-field SHA of the single `git ls-remote --heads origin refs/heads/{branch-name}` line matching exact ref `refs/heads/{branch-name}`, plus `pre_branch_ref_sha == {expected-head-sha}` when attached to `refs/heads/{branch-name}`); on any failure, the lead does NOT launch Stage 2, leaves everything untouched, reports the dirty files or SHA mismatch, applies `needs-human-follow-up`, and halts with `review_outcome: "needs-human"` (preserving cumulative counters). Immediately **after** each Stage 2 run finishes — **regardless of `claude -p` exit code, `subprocess.TimeoutExpired` wall-clock timeout, or envelope `subtype`, and before** classifying any verdict or envelope `subtype` (including `error_max_budget_usd` or runtime errors) — the lead verifies that `local HEAD`, local `refs/heads/{branch-name}` (if present), and a fresh `git ls-remote --heads origin refs/heads/{branch-name}` bare first-field SHA are all unchanged (plus `git status --porcelain -unormal`). On any SHA mismatch (or empty/unreadable `post_remote_head_sha`), discard the verdict and **MUST NOT run `git reset`, move any refs, force-push, or run `git clean`** — leave `{pr-worktree-path}`, local refs, and `origin` completely as-is so concurrent user commits are never orphaned or deleted, report the before/after SHAs, apply `needs-human-follow-up`, and halt with `review_outcome: "needs-human"` (taking precedence over `"interrupted"` and `"errored"` while still returning reported `total_cost_usd` / `usage` — or conservative `effective_round_cost_usd = round_budget_usd` when `--max-budget-usd` was passed and no cost envelope was emitted, e.g., on timeout — for `cost_budget` evaluation, and preserving cumulative counters). When all three SHAs match and `status --porcelain -unormal` is non-empty (or exits non-zero): in **Case 1** (`{pr-worktree-path}` resolves to `{lead-workspace}`, or whenever `status --porcelain -unormal` exits non-zero), the lead **MUST NOT run `reset --hard` or `clean`** — it discards the verdict without falling back, leaves `{lead-workspace}` untouched, reports the dirty files (or status failure), applies `needs-human-follow-up`, and halts with `review_outcome: "needs-human"` (taking precedence over `"interrupted"` and `"errored"` while still returning reported `total_cost_usd` / `usage` or conservative `round_budget_usd`, and preserving cumulative counters); only in plugin-managed `{target_path}` worktrees (**Cases 2–4**, owned exclusively by the active `sdd-review` pipeline during Stage 2 execution — concurrent user/agent editing inside `{target_path}` during Stage 2 is unsupported — and verified clean immediately before Stage 2 launched) does the lead revert uncommitted probe residue via `reset --hard {pre_local_head_sha}` + `clean -ffd` (never `-x`) and re-verify empty `status --porcelain -unormal` afterward with a one-line warning (holding untouched as `needs-human` if cleanup exits non-zero or leaves residue, still returning reported `total_cost_usd` / `usage` or conservative `round_budget_usd`). Both the Claude Code primary backend and the `Gemini Carbon (High)` fallback emit the same structured payload back to the `sdd-review` lead:

* `verdict`: `"CLEAN"` or `"BUGS_FOUND"`
* `findings[]`: list of objects containing `file`, `line`, `title`, `evidence`, and `fix_guidance`

The `sdd-review` lead owns all tracker interactions — posting reviews/comments (including same-author and GitHub App `HTTP 403` `## SDD Review Verdict:` header handling) and dispatching the Responder subagent inside `{pr-worktree-path}` to implement fixes, run tests, commit, push, and reply to threads. This keeps the Bug Catcher prompt completely identical across backends and free of tracker rituals.

### Sub-decision 3: Carbon-First, Opus-Second Default (`carbon-then-claude-code`), Bundled Wrapper Script, and Policy-Gated Fallback

Antigravity's `invoke_subagent.Model` enum (`inherit`, `flash_lite`, `flash`, `pro`, `Gemini Neon/Carbon/Helium/Hydrogen`, `Orchestrator`) does not currently expose Claude models, so a Gemini or Orchestrator parent session cannot cross-spawn an in-harness Claude Opus subagent directly. Moreover, invoking `claude -p` via an unstable inline command line with unrestricted `Bash` forces a manual user allow prompt on every Opus round. Therefore:

* **Default two-phase backend (`carbon-then-claude-code`)**:
  * **Phase 2a (`Gemini Carbon (High)` convergence)**: Cold `invoke_subagent` (`TypeName: "self"`, `Model: "Gemini Carbon (High)"`, `Workspace: "inherit"` targeting `{pr-worktree-path}`) runs rounds `1..effective_max_rounds` (`carbon_rounds`, default `10`) with Responder fixes until `"CLEAN"` (`carbon_clean_sha = current_head_sha`). Consumes `0` Claude Code USD and requires `0` unsandboxed shell approvals.
  * **Phase 2b (`claude -p` Opus High cross-family gate)**: Once Phase 2a returns `"CLEAN"`, invoke headless Claude Code Opus High via the bundled prefix-matchable installed-plugin wrapper `{plugin-root}/scripts/sdd-bug-catcher.py run` for `1..effective_opus_max` rounds (`opus_rounds`; `effective_opus_max` is `--opus-max-rounds M` when passed on CLI, else `min(Bug Catcher Opus Max Rounds, effective_max_rounds)`, default `3`), carrying `{digest}` forward from Phase 2a.
  * **Zero-duplicate-rerun fallback**: Under `Bug Catcher Fallback: never`, absent `claude`, per-round cap hit (`round_budget_usd < remaining_share_usd`), or runtime failure (excluding share-exhausted `error_max_budget_usd` where `round_budget_usd == remaining_share_usd`) halts immediately with `review_outcome: "errored"` (`chain-failed-pre-autofix`). On share-exhausted `error_max_budget_usd` (`round_budget_usd == remaining_share_usd`, with passing post-run integrity) or `remaining_share_usd <= 0` before a `claude -p` (or rated in-harness) round, return `review_outcome: "interrupted"` (plus `total_cost_usd`). Per-round cap hits (`round_budget_usd < remaining_share_usd`) record `total_cost_usd` and follow `Bug Catcher Fallback` (`ask-on-error` interactive prompt or `--loop` `bug-catcher-runtime-error` `answer: "hold"`; `always` Carbon fallback with `fallback_reason: "claude-round-budget-exceeded"`; `never` `"errored"`). On post-run SHA/status integrity failure (including on timeout), halt as `review_outcome: "needs-human"` while still returning reported `total_cost_usd` / `usage` (or conservative `effective_round_cost_usd = round_budget_usd` when `--max-budget-usd` was passed and no cost envelope was emitted). Under `ask-on-error` in unattended `--loop`, installed `claude` runtime failure holds as `review_outcome: "needs-human"` (`gates[]` `name: "bug-catcher-runtime-error"`, `answer: "hold"`). When fallback to `Gemini Carbon (High)` **is** active (`claude` absent under `ask-on-error`/`always`, runtime error under `always`, or interactive `ask-on-error` fallback choice) AND `current_head_sha == carbon_clean_sha` (no Phase 2b fix commit pushed since Phase 2a Carbon verified this exact SHA `CLEAN`), **accept `carbon_clean_sha` directly without re-running a duplicate Carbon subagent**, emit a warning, and record `fallback_reason` plus `bug_catcher_backend: "gemini-carbon-high"` (if `opus_rounds == 0`). If `current_head_sha != carbon_clean_sha`, verify pre-run cleanliness/SHA and `carbon_rounds < effective_max_rounds` (escalating to `max-rounds-reached` if already at cap) before running cold `Gemini Carbon (High)` against `current_head_sha`.
* **Bundled prefix-matchable wrapper (`{plugin-root}/scripts/sdd-bug-catcher.py`)**: Headless `claude -p` MUST be invoked via the installed plugin's `chmod +x` Python 3 stdlib script `{plugin-root}/scripts/sdd-bug-catcher.py` (resolved to its literal absolute path, implemented in Story `#42`, matching `sdd-check-conflicts.py` and `sdd-telemetry.py`) as a single standalone command (`{plugin-root}/scripts/sdd-bug-catcher.py run ...` with literal flags, reading focus/digest from files and feeding the rendered prompt over `stdin` — never relative `./scripts/sdd-bug-catcher.py` from `{lead-workspace}` or `{pr-worktree-path}`, which fails outside `agy-sdd` and would execute unreviewed PR-branch code outside the sandbox in Case 1, and never inline `python3 -c`, `&&`/`;` chains, `$VAR`, or `$(...)`), giving Antigravity's prefix-approval matcher a stable command line while `carbon-then-claude-code` cuts unsandboxed `Bash` approvals to `1` per PR in the common case.
* **Single-backend alternatives (`claude-code`, `carbon`, `inherit`)**: Still selectable via `Review > Bug Catcher Backend` or `--backend`. Under `claude-code`, Phase 2b runs directly for `1..effective_max_rounds` (`--opus-max-rounds` is ignored).
* **Headless `claude -p` contract** (executed inside `scripts/sdd-bug-catcher.py` with `BypassSandbox: true`, required for `~/.claude` auth and Anthropic API access, rooted in `cwd = {pr-worktree-path}` as a fresh cold process): `claude -p --model <Bug Catcher Model> --effort <Bug Catcher Effort> --output-format json --json-schema '<verdict-schema>' --no-session-persistence --safe-mode --allowedTools "Read,Grep,Glob,Bash" --disallowedTools "Edit,Write,NotebookEdit,WebFetch,WebSearch,Bash(git push),Bash(git push *),Bash(git commit),Bash(git commit *),Bash(git reset),Bash(git reset *),Bash(git checkout *),Bash(git switch *),Bash(git merge *),Bash(git rebase *),Bash(git cherry-pick *),Bash(git revert *),Bash(git tag *),Bash(git branch -d *),Bash(git branch -D *),Bash(git branch -f *),Bash(git branch -m *),Bash(git branch -M *),Bash(git stash),Bash(git stash *),Bash(git clean *),Bash(git worktree add *),Bash(git worktree remove *),Bash(git worktree prune *),Bash(git worktree move *),Bash(git am *),Bash(git apply *),Bash(git pull),Bash(git pull *),Bash(git fetch *),Bash(git remote *),Bash(git update-ref *),Bash(git config --global *),Bash(git config --system *),Bash(gh),Bash(gh *),Bash(glab),Bash(glab *),Bash(tea),Bash(tea *)"` (plus `--max-budget-usd <round_budget_usd>` under any active `--loop` budget when `max_dollars > 0`, where `remaining_share_usd = reserved_share_usd - chain_spent_usd` and `round_budget_usd = min(effective_max_round_usd, remaining_share_usd)` when `effective_max_round_usd > 0` [default `Bug Catcher Max Round USD = 5.00`, `--max-round-usd`] else `remaining_share_usd`; if `remaining_share_usd <= 0` before launching a `claude -p` round — or an in-harness round when `#### Loop Cost Rates` is configured; `$0`-rate unconfigured in-harness rounds remain eligible whenever `dollars_estimate < max_dollars` — halt immediately and return `review_outcome: "interrupted"`; `Deny > Ask > Allow`, backed by the non-destructive pre/post SHA integrity check). Wall-clock timeout is enforced via `subprocess.Popen(..., start_new_session=True)` + `communicate(timeout=Bug Catcher Timeout Minutes * 60)` (default `15` minutes), never GNU `timeout` or bare `subprocess.run(..., timeout=...)`: inject a unique per-invocation `SDD_BUG_CATCHER_RUN_ID=<uuid4>` env token, poll own-UID processes every `50–100ms` while `claude -p` runs to record every descendant `(pid, lstart)` (start-time guarded against PID reuse), `pgid`, and `os.getsid(pid)` (never `ps sess=`, which is always `0` on macOS Darwin), and on `TimeoutExpired` — and unconditionally after `claude -p` exits, before any post-run SHA/status check or Cases 2–4 cleanup — collect all live own-UID non-zombie processes matching `(a)` `SDD_BUG_CATCHER_RUN_ID=<uuid4>` in `/proc/<pid>/environ` (Linux) or `ps eww -u <uid> -o pid=,pgid=,state=,command=` (macOS/BSD; non-SIP binaries — Apple platform binaries are covered by `(b)`/`(c)` when observed during polling), `(b)` any member of any recorded `pgid` (or `os.getsid(pid)` in recorded `sids`), or `(c)` any recorded `(pid, lstart)` and its current recursive `ppid` descendants; send `SIGTERM` (`os.killpg` + `os.kill`), wait up to `2s`, send `SIGKILL` to survivors, reap `proc`, and confirm zero non-zombie matches remain. Because `claude -p --output-format json` emits `total_cost_usd` / `usage` only in its final result envelope, whenever `claude -p` was launched with `--max-budget-usd <round_budget_usd>` (initialized from `spent_dollars = dollars_estimate if dollars_estimate is not None else 0.0` under `--loop` when `max_dollars > 0`) and exits without a parseable cost envelope (e.g., timeout or post-launch non-JSON crash, excluding pre-exec `claude-cli-absent` at `$0`), conservatively charge **`round_budget_usd`** (NOT the entire `reserved_share_usd`; `cost_estimated_from_max_budget: true`) against `chain_spent_usd` and `dollars_estimate` without reclaiming that invocation's `round_budget_usd` (so a single timeout on `--max-dollars 25` charges `$5.00` and holds only that PR instead of firing Condition #12); when `--max-budget-usd` was not passed, return `total_cost_usd: null` with a one-line warning. Before accepting any verdict, inspect the JSON result envelope:
  * If `subtype == "error_max_budget_usd"` (and the post-run SHA/status integrity check above passed; integrity failures take precedence as `"needs-human"` while still returning reported `total_cost_usd` or conservative `round_budget_usd` for `cost_budget` evaluation):
    * **Share/loop budget exhausted (`round_budget_usd == remaining_share_usd`)**: return `total_cost_usd` and `review_outcome: "interrupted"` to the top-level loop lead — MUST NOT classify as a runtime failure, MUST NOT fall back to Carbon (even under `always`), and MUST NOT prompt to retry. Nested `sdd-review` never touches `work.budget.json` or `work.lock`; `cost_budget` fires when global `dollars_estimate >= max_dollars` or a solo (`k == 1`) run hit `remaining_share_usd`.
    * **Per-round cap hit while share remains (`round_budget_usd < remaining_share_usd`)**: record `total_cost_usd` against `chain_spent_usd` / `dollars_estimate`, MUST NOT return `"interrupted"` or fire `cost_budget` (while `dollars_estimate < max_dollars`), and handle under `Bug Catcher Fallback` (`ask-on-error` interactive prompts to fall back to Carbon, retry with higher `--max-round-usd`, or hold; `ask-on-error` `--loop` holds only that PR with `bug-catcher-runtime-error` `answer: "hold"`; `always` falls back to Carbon with `fallback_reason: "claude-round-budget-exceeded"`; `never` returns `"errored"`).
  * Denials in `permission_denials` matching `--disallowedTools` are expected barrier hits: record them in the report and **keep the verdict** (when `is_error == false`, `subtype == "success"`, `structured_output` is valid, and pre/post SHAs match). Only **unexpected** `permission_denials` (outside `--disallowedTools`), `is_error == true`, `subtype != "success"`, or missing `structured_output` count as runtime errors under the `Bug Catcher Fallback` policy below (never accepting `"CLEAN"` on exit `0`, quoting denied tools/commands).
  * Otherwise parse `total_cost_usd` and `usage` (`input_tokens`, `output_tokens`) for telemetry, `chain_spent_usd` tracking, and `--max-dollars` accounting.
* **Fallback backend & in-harness Stage 2 error policy**: `invoke_subagent` with `Model: "Gemini Carbon (High)"` (`Workspace: "inherit"`, explicitly targeting `{pr-worktree-path}`), receiving the identical SDD-free Bug Catcher prompt and structured output schema. For **all in-harness Stage 2 runs** (Phase 2a Carbon, Phase 2b Carbon fallback, single-phase `carbon`, and `inherit`), after post-run SHA/status integrity passes, require schema-valid JSON matching `{verdict, findings}` where `findings == []` iff `verdict == "CLEAN"` and `len(findings) >= 1` iff `verdict == "BUGS_FOUND"`. Missing output, prose, truncated JSON, inconsistent verdict/findings, or quota/subagent errors MUST NEVER count as `CLEAN` and MUST NOT route into `SetCarbon` / self-fallback. Allow **at most `1` fresh cold retry** on malformed/schema-invalid output (without explicit quota/unavailability/spawn error; not double-counted). On explicit quota/unavailability/spawn error OR a second malformed output: interactive sessions prompt via `ask_question` (`Retry` without double-counting, or `Stop` applying `needs-human-follow-up` / `review_outcome: "needs-human"`); unattended `--loop` sessions apply `needs-human-follow-up` (`review_outcome: "needs-human"`, `gates[]` `name: "bug-catcher-runtime-error"`, `answer: "hold"`), counting the terminal halting attempt as `+1` toward `carbon_rounds` (or `bug_catcher_rounds` on `inherit`).
* **Differentiated fallback policy** (`sdd-review` itself applies hold/error labels directly in ALL modes — standalone, `--loop`, and Post-PR Chain):
  * When `Bug Catcher Fallback: never`: BOTH absent `claude` CLI and installed-`claude` runtime failure halt review on that PR with **`review_outcome: "errored"`** (never `"needs-human"`), applying `chain-failed-pre-autofix` when the tracker API is reachable.
  * When `claude` CLI is **absent** (`command -v claude` fails) under `ask-on-error` or `always`: **auto-fallback** immediately to `Gemini Carbon (High)`, emitting a visible warning in the report and recording `fallback_reason: "claude-cli-absent"` in telemetry.
  * When `claude` CLI **is installed** but fails at runtime (auth error, quota exhaustion, timeout, per-round budget cap hit where `round_budget_usd < remaining_share_usd`, unexpected `permission_denials` outside `--disallowedTools`, `is_error`, missing `structured_output`, or non-zero exit — excluding share-exhausted `error_max_budget_usd` where `round_budget_usd == remaining_share_usd`):
    * **Interactive sessions** (`ask-on-error`): **pause and ask the user** via `ask_question` with the captured error, offering: *(1) Fall back to `Gemini Carbon (High)` (this round or remainder of run)*, *(2) Retry Claude Code after resolving the issue*, or *(3) Stop and leave the PR as `needs-human-follow-up` (`review_outcome: "needs-human"`)*.
    * **Unattended `--loop` sessions** (`ask-on-error`): follow ADR-0028's conservative gate posture — do not silently mask a broken installed `claude` setup; mark the PR `needs-human-follow-up` (`review_outcome: "needs-human"`) and record `gates[]` with `name: "bug-catcher-runtime-error"`, `answer: "hold"` (which holds only that PR rather than halting the entire loop). Override with `Review > Bug Catcher Fallback: always` to auto-fallback on runtime errors.

### Sub-decision 4: Staged Gating, Multi-Round Convergence (10-Round Cap), Cold Context, and Bounded Ripple Check

This decision (together with ADR-0038) explicitly amends **ADR-0010**'s 1-round review-response limit, **ADR-0030** Sub-decisions 2, 4, and 6 and Confirmations #2, #6, and #7 (including stopping cleanly on `"needs-human"` without invoking `sdd-respond`, adding `"blocked-ci"` / `"interrupted"`, and updating telemetry fields), and **ADR-0028**'s per-tick 1-round wording: `sdd-work` still invokes `sdd-review` once per PR (plus at most one same-tick re-invocation after an initial `"blocked-ci"` fix, at most one same-tick re-invocation after an `sdd-respond` rebase or conflict-resolution push, at most one same-tick solo retry under remaining tick budget after a partial-slice `"interrupted"` return, or later-tick drain of `"blocked-ci"` / `"interrupted"` PRs — matching `SPEC-0020` "Bounded Review Pipeline Preservation per Loop Iteration"), and each `sdd-review` invocation runs the bounded two-stage convergence pipeline below.

The lead tracks `stage1_approved_sha` (the HEAD SHA that last passed Stage 1 `CLEAN`, or was explicitly overridden at Stage 1 Round `Max Rounds`) and `stage2_approved_sha` (the HEAD SHA that last passed Stage 2 `CLEAN`, or where the user chose `"Approve and merge anyway"` at Stage 2 Round `Max Rounds`). Merge checks run only when `current_head_sha == stage1_approved_sha == stage2_approved_sha` with green CI.

1. **Stage 1 multi-round gate (rounds `1..Max Rounds`, default `10`)**: Run cold `flash` SDD Ritual Reviewer → Responder fixes inside `{pr-worktree-path}` → CI check (Responder owns up to `2` bounded CI-fix attempts on post-push red CI; if still red or pending past `CI Wait Minutes`, halt as `review_outcome: "needs-human"`) → fresh cold Stage 1 re-check, repeating until Stage 1 reports `CLEAN` (`stage1_approved_sha = current_head_sha`). Stage 2 MUST NOT run until Stage 1 is satisfied and CI is green. If Round `Max Rounds` of Stage 1 still reports an unresolved issue, pause and ask the user via `ask_question` (continue `+N` rounds [default `+5`], leave `needs-human-follow-up` [`review_outcome: "needs-human"`], or override into Stage 2 setting `stage1_approved_sha = current_head_sha`), defaulting in unattended `--loop` to `needs-human-follow-up` with `gates[]` `name: "max-rounds-reached"`, `answer: "hold"`.
2. **Stage 2 multi-round bug-catching loop (cumulative `carbon_rounds` / `opus_rounds`)**: Once Stage 1 is `CLEAN` (or overridden), run Stage 2 under the active backend. Under default `carbon-then-claude-code`, Phase 2a runs cold `Gemini Carbon (High)` rounds `1..effective_max_rounds` (`carbon_rounds`) until `CLEAN` (`carbon_clean_sha = current_head_sha`; if permanent Carbon fallback is already latched, also set `stage2_approved_sha = current_head_sha` and skip Phase 2b), then Phase 2b runs cold Opus High rounds `1..effective_opus_max` (`opus_rounds`, default `3`) via `{plugin-root}/scripts/sdd-bug-catcher.py run` carrying `{digest}` forward from Phase 2a (zero-duplicate-rerun fallback if Phase 2b cannot run while `current_head_sha == carbon_clean_sha`). Under single-phase backends (`claude-code`, `carbon`, `inherit`), run rounds `1..effective_max_rounds`. Whenever `BUGS_FOUND`, the lead posts findings to the tracker, the Responder fixes inside `{pr-worktree-path}`, runs tests, pushes, handles post-push CI (up to `2` bounded attempts), and the lead launches the next round as a **fresh cold Bug Catcher instance** against the updated full PR diff (`{base-ref}...HEAD`), repeating until `CLEAN` (setting `stage2_approved_sha = current_head_sha` on every active Stage 2 `CLEAN` exit path — Phase 2b `CLEAN`, single-phase `CLEAN`, Phase 2b Carbon-fallback `CLEAN`, and latched-fallback Phase 2a `CLEAN` — before step 5).
3. **Per-round cold context + stage-scoped declined-item digest**: Every round `k` in both Stage 1 and Stage 2 starts with zero prior reviewer chat history. When `k > 1` (or when Phase 2b begins after Phase 2a) and the Responder explicitly declined or rebutted a prior finding (for example, an intentional spec-backed trade-off or verified false positive), the lead injects a concise stage-scoped **declined-item digest** (`file:line` or artifact ID plus a 1–2 sentence factual rebuttal) so fresh rounds do not loop on intentional decisions while still auditing all code from scratch. Hard non-waivable checks (conflict markers, failing CI, misapplied/nonexistent/retired constitution citations, and unanswered `## Always ask the owner` items) cannot be declined via digest.
4. **Round-cap convergence safety valve**: Check the counter of the backend that just ran (or is about to run): `carbon_rounds >= effective_max_rounds` for `carbon-then-claude-code` Phase 2a and Phase 2b Carbon fallback; `opus_rounds >= effective_opus_max` for Phase 2b Opus; and `bug_catcher_rounds >= effective_max_rounds` (`carbon_rounds + opus_rounds`) for single-phase `claude-code` (including when fallen back to Carbon), `carbon`, and `inherit`. If a post-review `BUGS_FOUND` verdict hits its backend's cap OR a pre-review entry cap is reached (`carbon_rounds >= effective_max_rounds` on ripple re-entry / Phase 2b Carbon fallback, `bug_catcher_rounds >= effective_max_rounds` on single-phase ripple re-entry or single-phase Carbon fallback, or `opus_rounds >= effective_opus_max` on ripple re-entry into Phase 2b), halt automatic iteration and prompt the user via `ask_question`: *(a) Continue for another `N` rounds (default `+5`)* (on a post-review `BUGS_FOUND` cap hit, dispatches Responder fixes then re-reviews; on a pre-review entry-cap hit with zero open findings, raises the applicable cap and launches the blocked review round directly on `current_head_sha` after pre-run cleanliness/SHA verification without dispatching Responder or resetting Phase 2b fallback state), *(b) Stop and mark the PR `needs-human-follow-up` (`review_outcome: "needs-human"`)*, or *(c) Approve and merge anyway* (sets `stage2_approved_sha = current_head_sha` and routes through step 5's `current_head_sha == stage1_approved_sha` check — NOT straight to merge — if Stage 2 pushed commits earlier). In unattended `--loop` runs, take `(b)` (`needs-human-follow-up`, no merge) and record `gates[]` with `name: "max-rounds-reached"`, `answer: "hold"`.
5. **Bounded conditional post-Stage-2 ripple check**:
   * **Zero-commit fast path**: Whenever Stage 2 exits to ripple/merge evaluation (whether `CLEAN` on Round 1, `CLEAN` on Round `k > 1` after declining all findings with zero commits, OR `"Approve and merge anyway"` with zero commits; `stage2_approved_sha = current_head_sha` is set on every active `CLEAN` / `"Approve and merge anyway"` exit) and **`current_head_sha == stage1_approved_sha`**, skip Stage 1 (`post_stage2_ripple_checked: false`) and proceed directly to merge checks.
   * **When `current_head_sha != stage1_approved_sha` (1+ Responder commits pushed since Stage 1 approved)**: Initialize `p = 0`, `ripple_pass_cap = 2`, `re_entry = 0`, `re_entry_cap = 1` once per review pipeline, and run a cold Stage 1 (`flash`) ritual & ripple check on `current_head_sha` (`post_stage2_ripple_checked: true`), incrementing `p += 1` on **every** entry into `Ripple` (bounded by `ripple_pass_cap` and `re_entry_cap` non-passive-doc ripple re-entries into Stage 2), separating pre-Responder pass-cap escalation from post-Responder diff classification:
     * On any ripple pass `CLEAN`: set `stage1_approved_sha = current_head_sha`, and also set `stage2_approved_sha = current_head_sha` whenever `current_head_sha != stage2_approved_sha` (since all commits since `stage2_approved_sha` were verified passive-doc-only before that pass ran), and proceed to merge checks.
     * When ripple pass `p` is NOT `CLEAN` and `p >= ripple_pass_cap`: escalate **before** dispatching Responder (unattended `--loop`: `needs-human-follow-up` `answer: "hold"` at `current_head_sha`; interactive: `Override` sets `stage1_approved_sha = current_head_sha` [plus `stage2_approved_sha = current_head_sha` only if `current_head_sha == stage2_approved_sha` or `git diff --name-only {stage2_approved_sha}..{current_head_sha}` is strictly passive-doc-only]; `Continue` raises `ripple_pass_cap += 1` and proceeds to Responder fix + CI/conflict check).
     * After **every** Responder ripple fix push (including post-`Continue` fixes), inspect `git diff --name-only {stage2_approved_sha}..{current_head_sha}`:
       * If **every** path matches `Review > Passive Doc Globs` (default `docs/**, README.md, CHANGELOG.md, LICENSE*` — excluding `skills/**`, `references/**`, `scripts/**`, `evals/**`, `templates/**`, `docs-site/**`, `AGENTS.md`, `GEMINI.md`, `CLAUDE.md`, and all code/script/test/config files): run the next ripple pass (`Ripple` increments `p += 1`).
       * If **any** path falls outside `Passive Doc Globs`: if `re_entry < re_entry_cap`, increment `re_entry += 1`, ensure `ripple_pass_cap >= p + 1` so the post-re-entry ripple check can run, and re-enter Stage 2 via `PreS2` (under `carbon-then-claude-code`, Phase 2a checks `carbon_rounds < effective_max_rounds`, then once `CLEAN` sets `stage2_approved_sha = current_head_sha` and bypasses Phase 2b if permanent Carbon fallback is latched or else checks `opus_rounds < effective_opus_max`; under single-phase `claude-code`, checks `bug_catcher_rounds < effective_max_rounds` and routes to `Carbon` if latched); if `re_entry >= re_entry_cap`, pause at `RipCodeGate` (unattended `--loop`: `needs-human-follow-up` `answer: "hold"`; interactive: `Continue` increments `re_entry += 1`, raises `re_entry_cap += 1`, and ensures `ripple_pass_cap >= p + 1` before `PreS2`, whereas explicit dual `Override` sets `stage1_approved_sha = stage2_approved_sha = current_head_sha` before merge checks).

### Sub-decision 5: Configuration and Loop / Post-PR Chain Telemetry

Extend `### SDD Configuration` → `#### Review` (ADR-0015) with optional keys and defaults:

| Key | Default | Values / Purpose |
|-----|---------|------------------|
| `Ritual Model` | `flash` | Antigravity subagent tier for Stage 1 SDD Ritual Reviewer |
| `Bug Catcher Backend` | `carbon-then-claude-code` | `carbon-then-claude-code`, `claude-code`, `carbon`, or `inherit` |
| `Bug Catcher Opus Max Rounds` | `3` | Phase 2b Opus round cap under `carbon-then-claude-code` (CLI override `--opus-max-rounds N`) |
| `Bug Catcher Max Round USD` | `5.00` | Per-round `--max-budget-usd` cap under `--loop` (`min(cap, remaining_share_usd)`; `0` disables; CLI override `--max-round-usd`) |
| `Bug Catcher Model` | `opus` | Model passed to `claude -p --model` |
| `Bug Catcher Effort` | `high` | Effort passed to `claude -p --effort` |
| `Bug Catcher Fallback` | `ask-on-error` | `ask-on-error` (auto-fallback when absent, prompt on error), `always`, or `never` (`errored`) |
| `Bug Catcher Timeout Minutes` | `15` | Per-invocation wall-clock timeout enforced via `subprocess.Popen(..., start_new_session=True)` + `SDD_BUG_CATCHER_RUN_ID` & live descendant reaping |
| `CI Wait Minutes` | `10` | Bounded wait ceiling for pending CI checks before returning `blocked-ci` |
| `Passive Doc Globs` | `docs/**, README.md, CHANGELOG.md, LICENSE*` | Strict allowlist of passive-doc paths exempt from re-running Stage 2 after a post-Stage-2 ripple fix |
| `Max Rounds` | `10` | Per-stage round cap before prompting the user |

Whenever `sdd-review` runs under an active `--loop` budget (both standalone `sdd-review --loop` and `sdd-work --loop`'s Post-PR Chain), each review invocation enforces per-phase Stage 2 caps (`effective_max_rounds`, default `10`, for Stage 1 and Phase 2a / single-phase backends; `effective_opus_max`, default `3`, for Phase 2b under `carbon-then-claude-code`) and active wall-clock/dollar ceilings (checked **before every Stage 1 and Stage 2 round**). Only the **top-level loop lead** writes `budget.json`, appends `history.jsonl`, or acquires/releases `{skill}.lock`: it reserves disjoint shares `reserved_share_usd = available_dollars / k` across `k` concurrent runs (overlapping Stage 2 pairs or parallel Post-PR Chains), tracks cumulative `chain_spent_usd` per chain/pipeline, passes `--max-budget-usd <round_budget_usd>` (`min(effective_max_round_usd, remaining_share_usd)` when `effective_max_round_usd > 0`, default `5.00`, else `remaining_share_usd`; halting `claude -p` — and in-harness rounds when `#### Loop Cost Rates` is configured — returning `review_outcome: "interrupted"` when `remaining_share_usd <= 0`; `$0`-rate unconfigured in-harness rounds remain eligible while `dollars_estimate < max_dollars`), charges only `round_budget_usd` conservatively on no-envelope timeout/crash, and reclaims remaining unspent reservations from returned `total_cost_usd` deltas. On a mid-pipeline breach, a nested `sdd-review` returns `review_outcome: "interrupted"` plus deltas so the parent `sdd-work` lead drains in-flight siblings before persisting state and releasing `work.lock` (while standalone `sdd-review --loop` drains sibling pairs and releases `review.lock`). Telemetry (`history.jsonl` `tracked_prs[]`) records `review_outcome` (including `"blocked-ci"` and `"interrupted"`), `ritual_rounds`, `bug_catcher_rounds`, `bug_catcher_backend`, `fallback_reason`, and `post_stage2_ripple_checked`.

### Consequences

* Good, because SDD compliance rituals and adversarial bug hunting no longer compete for attention inside a single prompt, letting Stage 2 focus purely on code defects and empirical verification.
* Good, because gating Stage 2 behind the cheap Stage 1 ritual pass avoids spending Opus quota on PRs with conflict markers, failing CI, missing specs, or unapplied cross-artifact updates.
* Good, because cross-harness and cross-model diversity (Claude Code Opus High reviewing Gemini-authored code) catches plausible flag, API, and platform hallucinations that same-family reviewers share.
* Good, because cold-context multi-round iteration catches regressions introduced by fix commits and converges to zero bugs, while the Round-10 gate prevents runaway loops.
* Good, because the tracker-agnostic read/test-only Bug Catcher contract keeps both backends identical and cleanly decoupled from GitHub/GitLab/Gitea API quirks.
* Good, because running `Gemini Carbon (High)` before Claude Code Opus High (`carbon-then-claude-code`) keeps Claude Code quota and unsandboxed shell approvals to `1` per PR in the common case, while the bundled `{plugin-root}/scripts/sdd-bug-catcher.py run` wrapper gives Antigravity's prefix-approval matcher a stable command line.
* Bad, because end-to-end review latency and token cost rise on PRs that require multiple Stage 2 rounds, and Phase 2b Claude Code runs consume separate Claude Code quota outside Antigravity's bundled model quota.
* Bad, because invoking `claude -p` headlessly via `{plugin-root}/scripts/sdd-bug-catcher.py run` requires `BypassSandbox: true` (for `~/.claude` auth and network access) and adds a runtime failure mode when `claude` is installed but unauthenticated or out of quota.
* Neutral, because existing ADR-0010 mechanics — adaptive pairs, worktree reuse, tracker support, parent epic auto-closure, `--dry-run`, and `--no-merge` — remain unchanged.
* Neutral, because PRs whose Stage 2 Round 1 finds zero bugs skip the post-Stage-2 ripple re-check, keeping the clean-PR fast path cheap.

### Confirmation

Implementation will be confirmed by:

1. `SPEC-0009` (`docs/openspec/specs/parallel-pr-review/`) and `SPEC-0020` (`docs/openspec/specs/loop-autonomous-mode/`) are updated with RFC 2119 requirements covering the two reviewer roles, backend/fallback policy, 10-round cap, declined-item digest, conditional post-Stage-2 ripple check, and new telemetry fields.
2. `skills/sdd-review/SKILL.md` dispatches Stage 1 (cheap `flash` SDD Ritual Reviewer, including cross-artifact ripple checks and with explicit regression-hunting removed without forbidding opportunistic catches) and Stage 2 (SDD-free, read/test-only Adversarial Bug Catcher) as separate cold-context subagents/processes, with the lead owning all tracker posts and Responder dispatches.
3. `skills/sdd-work/SKILL.md` removes inline `N == 1` self-review in the Post-PR Chain so every opened PR enters the cold two-stage review pipeline unless `--no-chain` or `--dry-run` is set.
4. `references/antigravity-runtime.md`, `references/review-bug-catcher.md`, `references/shared-patterns.md`, and executable `scripts/sdd-bug-catcher.py` (`chmod +x`) document the `#### Review` configuration keys (including `carbon-then-claude-code` default and `Bug Catcher Opus Max Rounds: 3`), canonical system-scope Stage 2 prompt, stable `{plugin-root}/scripts/sdd-bug-catcher.py run` invocation, and `Gemini Carbon (High)` fallback.
5. `references/loop-telemetry.md`, `references/loop-primitives.md` (updated for `round_budget_usd = min(effective_max_round_usd, remaining_share_usd)`, conservative `round_budget_usd` timeout charging, share-exhausted vs per-round-cap `error_max_budget_usd` in `record_claude_cli_cost` / `evaluate_cost_stop`, capped solo retry, and `$0`-rate unconfigured in-harness eligibility), and `scripts/sdd-telemetry.py` (`VALID_BUG_CATCHER_BACKENDS`, updated in Story `#42`) accept `review_outcome` (including `"blocked-ci"` and `"interrupted"`), `ritual_rounds`, `bug_catcher_rounds` (`carbon_rounds + opus_rounds`), `bug_catcher_backend` (including `"carbon-then-claude-code"`), `fallback_reason`, and `post_stage2_ripple_checked` inside `tracked_prs[]`, plus non-halting `gates[]` `answer: "hold"`.
6. Tests or evals verify: (a) absent `claude` auto-falls back to `Gemini Carbon (High)` with `fallback_reason: "claude-cli-absent"`; (b) installed-but-failing `claude` (incl. unexpected `permission_denials` outside `--disallowedTools` even on exit `0`, while expected deny-list refusals are recorded without voiding a valid verdict) prompts in interactive mode and holds as `needs-human-follow-up` (`answer: "hold"`) in unattended `--loop`; (c) `error_max_budget_usd` with share exhausted (`round_budget_usd == remaining_share_usd`, or `remaining_share_usd <= 0` on `claude -p` / rated in-harness rounds) returns `review_outcome: "interrupted"` without falling back to Carbon (nested runs never release `work.lock` or write `work.budget.json`), while per-round cap hits (`round_budget_usd < remaining_share_usd`, default `Bug Catcher Max Round USD = 5.00`) follow `Bug Catcher Fallback` without halting the loop; (d) `Bug Catcher Fallback: never` returns `review_outcome: "errored"` with `chain-failed-pre-autofix`; (e) Round `Max Rounds` triggers the user escalation valve; (f) dirty/unpushed worktrees halt as `needs-human` without resetting; (g) Stage 2 SHA drift discards the verdict and leaves worktree/refs/origin untouched while holding as `needs-human`; (h) concurrent runs reserve disjoint `available_dollars / k` shares decremented per round (`--max-budget-usd <round_budget_usd>`, `min(effective_max_round_usd, remaining_share_usd)`) with single-lead budget writes and non-reclaimed `round_budget_usd` timeout accounting.
7. Tests or evals verify that zero commits since `stage1_approved_sha` (Round 1 `CLEAN`, Round `k > 1` declined-only `CLEAN`, or `"Merge anyway"` with zero commits) skip the post-Stage-2 Stage 1 ripple pass, whereas commits pushed since `stage1_approved_sha` trigger the bounded ripple pass (max `2` passes; only `Passive Doc Globs` edits exempt from Stage 2 re-run; edits to `skills/**`, `references/**`, or code allow max `1` Stage 2 re-entry on cumulative `bug_catcher_rounds`).
8. `evals/` includes at least one seeded defect case (unverified CLI flag, empty-stdin false negative, or Bash 3.2 `set -u` failure) asserting Stage 2 catches it statically or dynamically without SDD-ritual distraction.

## Pros and Cons of the Options

### Option 1 — Single Combined Reviewer with Upgraded Model Tier

Keep ADR-0010's single reviewer role and 1-round cap, bump the model to a frontier tier, and append bug-hunting bullets to `skills/sdd-review/SKILL.md`.

* Good, because implementation effort is minimal and requires no changes to orchestration or telemetry schemas.
* Bad, because ceremony dilution remains: SDD rituals still dominate the prompt and bias the reviewer toward checking forms rather than breaking code.
* Bad, because a single round cannot catch bugs introduced by the Responder's own fix commits.
* Bad, because frontier tokens are wasted on conflict checks, `qmd` sync, and citation verification.

### Option 2 — Parallel Two-Reviewer Fan-Out (Single Round)

Spawn the cheap SDD Ritual Reviewer and the expensive Adversarial Bug Catcher in parallel for one round, merge their comments, and hand off to the Responder once.

* Good, because wall-clock time on the first pass is lower than running Stage 1 before Stage 2.
* Good, because the two prompts stay cleanly separated and cold.
* Bad, because Claude Code Opus quota is burned on PRs that fail CI, carry conflict markers, miss spec acceptance criteria, or lack required cross-artifact updates.
* Bad, because a single round still leaves fix-commit regressions and multi-round discoveries uncaught.

### Option 3 — Staged Two-Reviewer Pipeline with Iterative Convergence

Run Stage 1 (cheap cold SDD Ritual Reviewer, rounds `1..Max Rounds`) to gate Stage 2 (cold SDD-free Adversarial Bug Catcher defaulting to `carbon-then-claude-code`: Phase 2a `Gemini Carbon (High)` rounds `1..Max Rounds`, followed by Phase 2b Claude Code Opus High via `{plugin-root}/scripts/sdd-bug-catcher.py run` rounds `1..Bug Catcher Opus Max Rounds`, default `3`), followed by a conditional cheap Stage 1 ripple check if Stage 2 pushed commits.

* Good, because SDD compliance and bug hunting each get a focused, unpolluted prompt in a cold context.
* Good, because cheap Stage 1 passes absorb mechanical failures and opportunistic bug catches before expensive Stage 2 compute runs.
* Good, because cross-model diversity and dynamic probing catch the exact defect classes that slipped past single-pass ritual review.
* Good, because iterating until zero bugs (with a Round-10 escalation valve) catches regressions introduced during fixing.
* Bad, because worst-case latency and cost grow proportionally with the number of rounds needed to converge.
* Bad, because orchestrating two loops, a declined-item digest, external `claude` CLI failure handling, and conditional ripple checks makes `sdd-review` more complex than ADR-0010.

### Option 4 — Ritual-Only `sdd-review` with Manual External Review

Limit `sdd-review` to SDD compliance and always exit with `--no-merge`, delegating bug review entirely to manual human or Claude Code sessions.

* Good, because zero external CLI orchestration or fallback logic is needed inside the plugin.
* Good, because users keep total manual control over when and how Claude Code quota is spent.
* Bad, because it restores the exact manual review bottleneck ADR-0010 and ADR-0030 were created to eliminate.
* Bad, because it prevents `sdd-work` and `--loop` from reaching converged, high-confidence PRs autonomously.

## Architecture Diagram

```mermaid
flowchart TD
    Start["PR Ready (base...HEAD)"] --> Gate["Pre-Gates: Conflicts + Entry CI (wait &lt;= CI Wait Min)"]
    Gate -->|"Conflicts"| Rej["Reject: changes-requested"]
    Gate -->|"Pending/Red CI"| Blk["Return blocked-ci"]
    Gate -->|"Clean + CI Green"| WT["Resolve {pr-worktree-path}"]
    WT --> S1["Stage 1: Cold SDD Ritual Reviewer (flash)"]
    S1 --> S1Check{"Stage 1 CLEAN?"}
    S1Check -->|"No, round &lt; Max"| S1Fix["Responder Fixes + CI (&lt;= 2) + Digest"]
    S1Fix --> S1
    S1Check -->|"No, round == Max"| S1Gate["Ask User (continue / hold / override)"]
    S1Gate -->|"Needs human / hold"| Human["Label needs-human-follow-up (answer: hold)"]
    S1Gate -->|"Continue"| S1Fix
    S1Gate -->|"Override"| PreS2{"Pre-Stage-2 clean &amp; SHAs == expected?"}
    S1Check -->|"Yes"| PreS2
    PreS2 -->|"Dirty / SHA drift"| Human
    PreS2 -->|"Clean"| Backend{"Active Stage 2 Backend?"}

    Backend -->|"global &gt;= max, minutes, or (rated &amp; share &lt;= 0)"| CostStop["Return interrupted (cost_budget / slice)"]
    Backend -->|"carbon-then-claude-code"| P2aCap{"carbon_rounds &lt; effective_max_rounds?"}
    P2aCap -->|"No (entry cap)"| P2aCapGate["Ask User (raise max cap / hold / merge anyway)"]
    P2aCapGate -->|"Raise cap"| PreP2a
    P2aCapGate -->|"Needs human / hold"| Human
    P2aCapGate -->|"Merge anyway"| Pushed
    P2aCap -->|"Yes"| P2a["Phase 2a: Gemini Carbon (High) (1..Max Rounds)"]
    P2a --> P2aPost{"Post-P2a SHAs unchanged &amp; status/cleanup OK?"}
    P2aPost -->|"SHA drift / Case 1 dirty / status or cleanup fail"| Human
    P2aPost -->|"Pass"| P2aEnv{"Valid JSON verdict?"}
    P2aEnv -->|"Invalid JSON (1st retry)"| PreP2a
    P2aEnv -->|"Quota/error or 2nd invalid"| P2aErr{"Interactive?"}
    P2aErr -->|"Retry"| PreP2a
    P2aErr -->|"Hold / --loop (answer: hold)"| Human
    P2aEnv -->|"Valid"| P2aClean{"Phase 2a CLEAN?"}
    P2aClean -->|"Bugs &lt; Max"| P2aFix["Lead Posts + Responder Fixes + CI (&lt;= 2) + Digest"]
    P2aFix --> PreP2a{"Pre-P2a clean &amp; SHAs == expected?"}
    PreP2a -->|"Dirty / SHA drift"| Human
    PreP2a -->|"Clean"| P2a
    P2aClean -->|"Bugs &gt;= Max"| P2aGate["Ask User (continue +5 / hold / merge anyway)"]
    P2aGate -->|"Continue"| P2aFix
    P2aGate -->|"Needs human / hold"| Human
    P2aGate -->|"Merge anyway"| Pushed
    P2aClean -->|"Yes (carbon_clean_sha)"| Latched{"Permanent Carbon fallback latched?"}
    Latched -->|"Yes (set S2 SHA)"| Pushed
    Latched -->|"No"| P2bCheck{"opus_rounds &lt; effective_opus_max?"}
    P2bCheck -->|"No (ripple entry cap)"| P2bCapGate["Ask User (raise opus cap / hold / merge anyway)"]
    P2bCapGate -->|"Raise cap"| PreP2b
    P2bCapGate -->|"Needs human / hold"| Human
    P2bCapGate -->|"Merge anyway"| Pushed
    P2bCheck -->|"Yes"| OpusGate{"claude ready &amp; remaining_share &gt; 0?"}
    Backend -->|"claude-code"| SingleOpusCap{"bug_catcher_rounds &lt; effective_max_rounds?"}
    SingleOpusCap -->|"No (entry cap)"| SingleCapGate["Ask User (raise max cap / hold / merge anyway)"]
    SingleCapGate -->|"Raise cap"| PreP2b
    SingleCapGate -->|"Needs human / hold"| Human
    SingleCapGate -->|"Merge anyway"| Pushed
    SingleOpusCap -->|"Yes"| SingleLatched{"Permanent Carbon fallback latched?"}
    SingleLatched -->|"Yes"| Carbon
    SingleLatched -->|"No"| OpusGate
    OpusGate -->|"remaining_share &lt;= 0"| CostStop
    OpusGate -->|"Absent (never)"| Err["Return errored (+ label)"]
    OpusGate -->|"Absent (fallback)"| WarnFall["Warn + fallback_reason: claude-cli-absent"]
    OpusGate -->|"Ready"| Opus["Phase 2b / claude-code: {plugin-root}/scripts/sdd-bug-catcher.py run (Opus, High)"]
    Backend -->|"carbon / inherit"| SingleSubCap{"bug_catcher_rounds &lt; effective_max_rounds?"}
    SingleSubCap -->|"No (entry cap)"| SingleCapGate
    SingleSubCap -->|"Yes"| Carbon["Stage 2: Gemini Carbon (High) / inherit"]
    WarnFall --> FallPreCheck{"Pre-run clean &amp; SHAs == expected?"}
    FallPreCheck -->|"Dirty / SHA drift"| Human
    FallPreCheck -->|"Clean"| DupCheck{"HEAD == carbon_clean_sha?"}
    DupCheck -->|"Yes (skip dup)"| Pushed
    DupCheck -->|"No"| FallCarbon{"Active fallback counter &lt; effective_max_rounds?"}
    FallCarbon -->|"Cap reached"| FallCapGate["Ask User (raise max cap / hold / merge anyway)"]
    FallCapGate -->|"Raise cap"| PreP2b
    FallCapGate -->|"Needs human / hold"| Human
    FallCapGate -->|"Merge anyway"| Pushed
    FallCarbon -->|"Under cap"| Carbon

    Opus --> CleanWT{"Post-Stage-2 SHAs unchanged &amp; status/cleanup OK (incl. timeout)?"}
    CleanWT -->|"SHA drift / Case 1 dirty / status or cleanup fail"| Human
    CleanWT -->|"Pass"| Env{"Envelope / verdict"}
    Carbon --> SubWT{"Post-Stage-2 SHAs &amp; status/cleanup OK?"}
    SubWT -->|"SHA drift / Case 1 dirty / status or cleanup fail"| Human
    SubWT -->|"Pass"| SubEnv{"Valid JSON verdict?"}
    SubEnv -->|"Valid"| S2Check
    SubEnv -->|"Invalid JSON (1st retry)"| PreP2b
    SubEnv -->|"Quota/error or 2nd invalid"| SubErr{"Interactive?"}
    SubErr -->|"Retry"| PreP2b
    SubErr -->|"Hold / --loop (answer: hold)"| Human
    Env -->|"error_max_budget_usd (share exhausted)"| CostStop
    Env -->|"Installed error / per-round cap / unexpected denials (never)"| Err
    Env -->|"Installed error / per-round cap / unexpected denials (always)"| SetCarbon["Fallback: carbon + fallback_reason"]
    SetCarbon --> FallPreCheck
    Env -->|"Installed error / per-round cap / unexpected denials (ask)"| ErrGate{"Interactive?"}
    ErrGate -->|"No (--loop)"| Human
    ErrGate -->|"Yes"| AskFall["Ask User (Carbon / retry / hold)"]
    AskFall -->|"Fallback (Carbon)"| SetCarbon
    AskFall -->|"Retry Claude"| PreP2b{"Pre-P2b clean &amp; SHAs == expected?"}
    AskFall -->|"Stop / hold"| Human
    Env -->|"Valid structured_output"| S2Check{"Stage 2 CLEAN?"}
    S2Check -->|"Bugs found, round &lt; cap"| S2Post["Lead Posts + Responder Fixes + CI (&lt;= 2) + Digest"]
    S2Post --> PreP2b
    PreP2b -->|"Dirty / SHA drift"| Human
    PreP2b -->|"Clean (fallback)"| FallCarbon
    PreP2b -->|"Clean (carbon / inherit)"| SingleSubCap
    PreP2b -->|"Clean (Phase 2b Opus)"| P2bCheck
    PreP2b -->|"Clean (single claude-code)"| SingleOpusCap
    S2Check -->|"Bugs found, round &gt;= cap"| S2Gate["Ask User (continue +5 / hold / merge anyway)"]
    S2Gate -->|"Continue"| S2Post
    S2Gate -->|"Needs human / hold"| Human
    S2Gate -->|"Merge anyway"| Pushed

    S2Check -->|"Yes (0 bugs; set S2 SHA)"| Pushed{"HEAD != stage1_approved_sha?"}
    Pushed -->|"No (0 commits)"| MergeCheck{"--no-merge or BLOCKED?"}
    Pushed -->|"Yes"| Ripple["Final Cold Stage 1 Ripple Check (flash; p += 1)"]
    Ripple --> RippleOk{"Ripple Clean?"}
    RippleOk -->|"Yes (sync S1 &amp; passive S2 SHAs)"| MergeCheck
    RippleOk -->|"No &amp; p &gt;= ripple_pass_cap"| RipDocGate["Ask User (continue / override / hold) / Hold (--loop: answer: hold)"]
    RipDocGate -->|"Continue (ripple_pass_cap += 1)"| RipFix["Responder Fixes + CI/Conflicts"]
    RipDocGate -->|"Override (S1; S2 only if passive)"| MergeCheck
    RipDocGate -->|"Hold / stop"| Human
    RippleOk -->|"No &amp; p &lt; ripple_pass_cap"| RipFix
    RipFix --> RipDiff{"diff stage2..HEAD passive-only?"}
    RipDiff -->|"Yes"| Ripple
    RipDiff -->|"No &amp; re_entry &lt; re_entry_cap"| RipBump["re_entry += 1; ensure ripple_pass_cap &gt;= p+1"]
    RipBump --> PreS2
    RipDiff -->|"No &amp; re_entry &gt;= re_entry_cap"| RipCodeGate["Ask User (continue +1 / dual override / hold) / Hold (--loop: answer: hold)"]
    RipCodeGate -->|"Continue (re_entry/cap += 1; pass_cap &gt;= p+1)"| PreS2
    RipCodeGate -->|"Dual override (S1+S2 SHAs)"| MergeCheck
    RipCodeGate -->|"Hold / stop"| Human

    MergeCheck -->|"Yes"| Pending["Approved, Pending Manual Merge"]
    MergeCheck -->|"No"| Merge["Merge PR + Tier 1 Index Update + Epic Close"]
```

```mermaid
sequenceDiagram
    participant Lead as sdd-review Lead
    participant Ritual as Stage 1 Ritual (flash)
    participant Carbon as Stage 2a Carbon (High)
    participant Catcher as Stage 2b Opus (sdd-bug-catcher.py)
    participant Responder as Responder ({pr-worktree-path})
    participant Tracker as Tracker (GH / GL / Gitea)

    Lead->>Tracker: Conflict-marker gate + Entry CI gate (wait &lt;= CI Wait Min)
    Lead->>Lead: Resolve {pr-worktree-path} (canonical path / prev_remote_sha / --no-overwrite-ignore)
    loop Stage 1 rounds 1..Max Rounds
        Lead->>Ritual: Cold diff, {pr-worktree-path}, specs, ADRs, constitution, qmd refs, digest
        Ritual-->>Lead: Ritual findings or CLEAN
        Lead->>Tracker: Post Stage 1 review
        Lead->>Responder: Fix Stage 1 findings, CI (&lt;= 2)
        Responder-->>Lead: Pushed fix + declined digest + CI green
    end

    loop Stage 2a Carbon rounds 1..Max Rounds (default carbon-then-claude-code)
        Lead->>Lead: Pre-Stage-2 clean + SHA check
        Lead->>Carbon: Fresh cold system-scope prompt + {pr-worktree-path} + {base-ref} + {focus} + {digest}
        Carbon-->>Lead: Structured JSON (CLEAN or BUGS_FOUND + evidence)
        Lead->>Lead: Post-Stage-2 SHA + status -unormal check
        opt BUGS_FOUND
            Lead->>Tracker: Post findings
            Lead->>Responder: Fix defects, test, push, CI (&lt;= 2), reply
        end
    end

    loop Stage 2b Opus rounds 1..effective_opus_max (default 3)
        Lead->>Catcher: {plugin-root}/scripts/sdd-bug-catcher.py run (same prompt + carried {digest})
        Catcher-->>Lead: Structured JSON + cost + post-run SHA/status integrity (incl. timeout)
        opt BUGS_FOUND
            Lead->>Tracker: Post findings
            Lead->>Responder: Fix defects, test, push, CI (&lt;= 2), reply
        end
    end

    opt HEAD != stage1_approved_sha (max 2 passes, max 1 non-passive re-entry)
        Lead->>Ritual: Final cold ripple check on final HEAD SHA
        Ritual-->>Lead: CLEAN (or Passive Doc Globs pass 2; non-passive edit re-enters Stage 2 once)
    end

    Lead->>Tracker: Submit APPROVE verdict and merge (if permitted)
```

## More Information

* **Extends ADR-0010** (Parallel PR Review and Response Skill): Keeps adaptive pairs, worktree reuse, tracker support, parent epic auto-closure, `--dry-run`, and `--no-merge`, while replacing the single-reviewer 1-round protocol with the two-stage `Max Rounds`-capped pipeline.
* **Extends ADR-0028** (`/loop` Autonomous Mode) and **governs SPEC-0020**: Unattended `--loop` runs take conservative `needs-human-follow-up` (`gates[]` `answer: "hold"`) defaults at `Max Rounds` gates and on installed-but-failing `claude` CLI errors under `ask-on-error`, check wall-clock/dollar ceilings before every Stage 1 and Stage 2 round, and record the 6 per-PR review telemetry fields in `tracked_prs[]`.
* **Extends ADR-0030** (Post-PR Chain in `sdd-work`): Amends Sub-decisions 2, 4, and 6 and Confirmations #2, #6, and #7 to replace the 1-round limit inside `sdd-review` with this bounded two-stage pipeline, removes inline `N == 1` self-review, adds `"blocked-ci"` / `"interrupted"` handling and later-tick draining in `sdd-work --loop`, stops cleanly on `"needs-human"` without running `sdd-respond`, and folds `claude -p` cost into the active `work.budget.json`.
* **Extends ADR-0038** (Antigravity-Native Port): Records the current `invoke_subagent.Model` enum constraint (no Claude models exposed) and defines the headless `claude -p` bridge with `Gemini Carbon (High)` fallback.
* **Related to ADR-0034** (`sdd-respond`) and **ADR-0037** (SDD Constitution): `sdd-respond` remains the author-side counterpart for external feedback, and constitution rule-citation verification stays strictly inside Stage 1 so Stage 2 remains SDD-free.
