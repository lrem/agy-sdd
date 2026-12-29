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

How should `sdd-review` separate mechanical SDD compliance from deep, SDD-free adversarial bug-finding across cold-context subagents, integrate Claude Code (Opus, High effort) with an Antigravity fallback (`Gemini Carbon (High)`), and iterate to defect convergence while controlling cost?

## Decision Drivers

* **Bug-detection depth over artificial round caps**: Fixes pushed to address review findings risk leaving defects only partially resolved or introducing new bugs, so each fix commit must be re-reviewed (and followed by further fixes if needed) until zero defects remain rather than stopping prematurely at ADR-0010's single round.
* **Cognitive separation**: Keep SDD governance rituals, formatting checks, and cross-artifact ripple scanning completely separate from SDD-free defect hunting so neither dilutes the other.
* **Cold-context isolation and cross-model diversity**: Both reviewer roles must start without author narrative; running the bug catcher in Claude Code (Opus, High effort) breaks correlated blind spots, while `Gemini Carbon (High)` provides a capable Antigravity fallback.
* **Cost control via staged gating**: Run the cheap mechanical SDD ritual gate first so expensive frontier analysis is spent only on PRs that already pass CI, conflict markers, spec checks, and cross-artifact ripple checks.
* **Bounded convergence with human escalation**: Iterative bug-catching loops must converge on defect-only findings and pause for the user if Round 10 still uncovers a new bug.
* **Tracker-agnostic boundary and existing workflow compatibility**: Analyzers must remain free of tracker API ceremonies and compose cleanly with `sdd-work`'s Post-PR Chain (ADR-0030) and `--loop` autonomous mode (ADR-0028).

## Considered Options

* **Option 1 — Single combined reviewer with upgraded model tier**: Keep ADR-0010's single reviewer role and 1-round limit, escalate its model to frontier tier, and expand its prompt with bug-hunting guidance.
* **Option 2 — Parallel two-reviewer fan-out (single round)**: Run a cheap SDD Ritual Reviewer and an Adversarial Bug Catcher concurrently in one bounded round.
* **Option 3 — Staged two-reviewer pipeline with cold-context subagents and iterative convergence**: Run a cheap Stage 1 SDD Ritual Reviewer (rounds `1..10`) to gate an expensive Stage 2 SDD-free Adversarial Bug Catcher in Claude Code (Opus, High effort) with a `Gemini Carbon (High)` fallback (rounds `1..10`), followed by a conditional cheap Stage 1 ripple check when Stage 2 pushed fixes.
* **Option 4 — Ritual-only `sdd-review` with manual external review**: Narrow `sdd-review` strictly to SDD rituals and `--no-merge` handoff, leaving all bug hunting to manual human or out-of-band Claude Code runs.

## Decision Outcome

Chosen option: **"Option 3 — Staged two-reviewer pipeline with cold-context subagents and iterative convergence"**, because it isolates SDD bureaucracy from deep bug hunting, gates expensive Opus compute behind a cheap mechanical pass, adds cross-harness and cross-model diversity, and replaces the brittle 1-round cap with convergence-driven iteration bounded by a Round-10 user escalation valve.

### Sub-decision 1: Two Separate Cold-Context Reviewer Roles

Both reviewers SHALL execute as separate subagents or processes with fresh cold context — never inline inside an `sdd-work` worker or lead turn (including `N == 1` single-issue runs) — **except** when subagent spawning itself fails at the harness level, triggering degraded **comment-only sequential fallback**. In degraded sequential fallback, `sdd-review` MUST warn that cold-context isolation was unavailable, inspect diffs via `--name-only` plus targeted excerpts, post findings strictly as `COMMENT` reviews (never `APPROVE`), MUST NOT auto-fix or merge, and MUST exit with `review_outcome: "needs-human"` (`needs-human-follow-up`, `bug_catcher_backend: "skipped"`).

When subagents are available, reviewers receive zero author narrative or happy-path summaries — only diff, `{pr-worktree-path}`, and artifact pointers. Before Stage 1 Round 1, the lead rejects cross-repository fork PRs before fetching, fetches `git fetch origin +refs/heads/{branch-name}:refs/remotes/origin/{branch-name}` (`+` handles force-pushed PR branches), verifies `remote_head_sha == {expected-head-sha}` (discovered PR head SHA initially; pushed commit SHA after each Responder push), and resolves `{pr-worktree-path}` (`target_path = {lead-workspace}/{Worktrees > Base Dir}/{branch-name}`, default `.sdd/worktrees/{branch-name}`) via `git worktree list --porcelain` (never global `git worktree prune`; removing only a missing unlocked `prunable` `{target_path}` that is `detached` or attached to `refs/heads/{branch-name}` with `0` unpushed registered-`HEAD` commits, and holding `prunable`-on-disk, wrong-branch, `locked`-missing, or unregistered paths untouched). Before **any** `merge --ff-only`, `checkout --detach`, or `git worktree add -B`: in Cases 1–2, **always** verify clean `git status --porcelain -unormal` (exit `0`) and no active git sequencer operation (`rebase-merge`, `rebase-apply`, `MERGE_HEAD`, `CHERRY_PICK_HEAD`, `REVERT_HEAD`, `BISECT_LOG` under `git rev-parse --git-dir`), even when `HEAD == {remote_head_sha}` (skipping only `rev-list`, added-path collision check, and sync command when SHAs match); when `HEAD != {remote_head_sha}`, verify zero unpushed commits (`rev-list --count refs/remotes/origin/{branch-name}..HEAD == 0` on `{lead-workspace}` in Case 1 or `{target_path}` in Case 2 — detached Case 2 checks `{target_path}`'s own `HEAD`; a pre-force-push diverged `HEAD` holds untouched as `needs-human`) AND no newly-added path collisions with existing/ignored local files (`diff --name-only --no-renames --diff-filter=A HEAD {remote_head_sha}`), then run `merge --ff-only --no-overwrite-ignore` (attached) or `checkout --detach --no-overwrite-ignore` (detached) with **no `reset --hard` fallback**; in Cases 3–4, verify `..refs/heads/{branch-name} == 0` when local ref exists (without inspecting other worktree `W`'s working-tree status in Case 4). If any guard, sync, or `git worktree add` command (never retried with `--force`) exits non-zero, is dirty, collides, or is ahead/diverged, preserve the worktree/ref untouched, emit an actionable error, apply `needs-human-follow-up` (when reachable), and halt that PR with `review_outcome: "needs-human"`:

1. `{lead-workspace}` has `refs/heads/{branch-name}` checked out (`sdd-work` `N == 1` in-place): always verify `status --porcelain -unormal` is empty; skip sync if `HEAD == remote_head_sha`; otherwise only when `HEAD` is `0` ahead and added-path collision check passes, sync via `merge --ff-only --no-overwrite-ignore {remote_head_sha}` (no `reset --hard` fallback).
2. `target_path` already exists in `git worktree list --porcelain` (whether attached to `refs/heads/{branch-name}` OR `detached`): verify `rev-parse --show-toplevel` matches resolved `{target_path}` (holding untouched if attached to a different branch) and always verify `status --porcelain -unormal` is empty; skip sync if `HEAD == remote_head_sha`; otherwise only when `HEAD` is `0` ahead and added-path collision check passes, run `git -C {target_path} merge --ff-only --no-overwrite-ignore {remote_head_sha}` if attached, or `git -C {target_path} checkout --detach --no-overwrite-ignore {remote_head_sha}` if detached (no `reset --hard` fallback; never re-run `git worktree add` on an existing `target_path`).
3. `refs/heads/{branch-name}` is not checked out in any worktree and `target_path` is absent: if local ref exists and has `0` unpushed commits (or does not exist), run `git worktree add -B {branch-name} {target_path} {remote_head_sha}` (`-B` advances only stale local branch refs; if `worktree add` exits non-zero, never retry with `--force` and hold untouched as `needs-human`).
4. `refs/heads/{branch-name}` is checked out in any other worktree `W` (`W != {lead-workspace}` and `W != {target_path}`, whether inside or outside `{lead-workspace}`) and `target_path` is absent: without inspecting `W`'s working-tree status, only when local `refs/heads/{branch-name}` has `0` unpushed commits, run `git worktree add --detach {target_path} {remote_head_sha}` (if `worktree add` exits non-zero, never retry with `--force` and hold untouched as `needs-human`).

Because Antigravity `Workspace: "inherit"` starts in the lead workspace rather than `{pr-worktree-path}`, both Stage 1 and Stage 2 prompts MUST pass the absolute `{pr-worktree-path}` and target it on every read, search, and probe. Responders never run `git pull`; they sync via the rules above and push via `git -C {pr-worktree-path} push origin HEAD:refs/heads/{branch-name}` (works identically in attached and detached worktrees).

* **Lead-owned pre-review gates** (run deterministically before Stage 1 spawns):
  * **Conflict-marker gate** (`scripts/sdd-check-conflicts.py --diff -`): zero-tolerance; exit `1` rejects immediately (`review_outcome: "changes-requested"`, skipping Stage 1, Stage 2, and Responder); exit `2` is treated as an input/diff error (`review_outcome: "errored"`, applying `chain-failed-pre-autofix` when tracker API is reachable), never clean. Also re-run after **every Responder push** before launching the next Stage 1, Stage 2, or ripple round or merging.
  * **Entry CI gate**: if checks are empty, inspect whether CI workflow files (`.github/workflows/*.{yml,yaml}`, `.gitlab-ci.yml`, `.gitea/workflows/*.{yml,yaml}`) or required checks exist; if none exist, treat as passing immediately; if they do exist, poll every ~5s for up to a **30-second check-registration grace window** (within `CI Wait Minutes`) before treating zero registered checks as non-triggered/passing. If checks are pending, wait up to `CI Wait Minutes` (default `10`); if still pending or red on entry, stop without spawning Stage 1, Stage 2, or `sdd-review`'s internal Responder and return `review_outcome: "blocked-ci"`.
* **Stage 1 — SDD Ritual Reviewer** (cheap tier, default `Model: "flash"` via `invoke_subagent` with `Workspace: "inherit"`):
  * Checks spec acceptance criteria, governing ADR compliance, `qmd` missing-reference retrieval (`{repo}-adrs`, `{repo}-issues`), constitution rule-citation verification (ADR-0037), and **cross-artifact ripple analysis** (checking `{pr-worktree-path}` to verify whether touched code, CLI flags, schemas, or skills contradict or require matching updates in governing specs, ADRs, references, evals, or `docs-site` pages).
  * Removes the explicit instruction to hunt for regressions or general code quality, **without forbidding** it from reporting bugs or regressions noticed opportunistically — any real defect caught on the cheap pass is accepted and fixed before Stage 2 spends frontier quota.
* **Stage 2 — Adversarial Bug Catcher** (frontier tier, fresh cold context, SDD-free prompt):
  * Prompt and context MUST be stripped of all SDD rituals, form checks, governing-comment checks, frontmatter DAG rules, constitution citation tables, and tracker API ceremonies.
  * Inspects **the code and surrounding callers/callees first and foremost**. Relevant ADRs, specs, and the linked issue body are supplied strictly as **supporting background material** describing intended behavior; the Bug Catcher MAY flag substantive logic gaps, contradictions, or bugs inside those ADRs or specs while ignoring SDD form and rituals.
  * MUST perform **static analysis** and MAY perform **dynamic analysis where practical** (read-only or non-mutating local probes, `<cli> --help` checks, targeted boundary tests, or temporary reproductions using `/tmp` or stdin) covering:
    1. Pure logic, control-flow, state-machine, data-handling, and concurrency bugs.
    2. Empirical verification of external contracts (CLI flags via `--help`, runtime/tool schemas, API signatures, auth and HTTP status edge cases).
    3. Failure, empty-input, malformed-pipe, placeholder-output, and numeric boundary (`0`, negative, `NaN`, `Inf`) behavior.
    4. Shell, OS, and git-topology portability (macOS Bash 3.2 `set -u`, BSD vs. GNU coreutils, linked git worktrees, submodules, bare repos).
    5. Test gaps where mocked tests hide broken real-world contracts.
  * Enforces a **defect-only threshold** — style nits, naming preferences, and speculative refactors are forbidden so iterations converge cleanly to zero bugs.

### Sub-decision 2: Tracker-Agnostic Read/Test-Only Bug Catcher Boundary

The Stage 2 Bug Catcher MUST NOT edit tracked repository files, commit, push, or call GitHub, GitLab, or Gitea review APIs directly (its prompt instructs it not to run mutating git commands against the repo or live tracker API calls, using `/tmp` fixtures via test runners instead). Immediately **before** each Stage 2 run (across `claude-code`, `carbon`, and `inherit`), the lead verifies `git -C {pr-worktree-path} status --porcelain -unormal` exits `0` with empty output and `pre_local_head_sha == pre_remote_head_sha == {expected-head-sha}` (where `pre_remote_head_sha` is the bare first-field SHA of the single `git ls-remote --heads origin refs/heads/{branch-name}` line matching exact ref `refs/heads/{branch-name}`, plus `pre_branch_ref_sha == {expected-head-sha}` when attached to `refs/heads/{branch-name}`); on any failure, the lead does NOT launch Stage 2, leaves everything untouched, reports the dirty files or SHA mismatch, applies `needs-human-follow-up`, and halts with `review_outcome: "needs-human"` (preserving cumulative counters). Immediately **after** each Stage 2 run finishes — **before** classifying any verdict or envelope `subtype` (including `error_max_budget_usd` or runtime errors) — the lead verifies that `local HEAD`, local `refs/heads/{branch-name}` (if present), and a fresh `git ls-remote --heads origin refs/heads/{branch-name}` bare first-field SHA are all unchanged (plus `git status --porcelain -unormal`). On any SHA mismatch (or empty/unreadable `post_remote_head_sha`), discard the verdict and **MUST NOT run `git reset`, move any refs, force-push, or run `git clean`** — leave `{pr-worktree-path}`, local refs, and `origin` completely as-is so concurrent user commits are never orphaned or deleted, report the before/after SHAs, apply `needs-human-follow-up`, and halt with `review_outcome: "needs-human"` (taking precedence over `"interrupted"` and `"errored"` while still returning `total_cost_usd` for `cost_budget` evaluation, and preserving cumulative counters). When all three SHAs match and `status --porcelain -unormal` is non-empty (or exits non-zero): in **Case 1** (`{pr-worktree-path}` resolves to `{lead-workspace}`, or whenever `status --porcelain -unormal` exits non-zero), the lead **MUST NOT run `reset --hard` or `clean`** — it discards the verdict without falling back, leaves `{lead-workspace}` untouched, reports the dirty files (or status failure), applies `needs-human-follow-up`, and halts with `review_outcome: "needs-human"` (taking precedence over `"interrupted"` and `"errored"` while still returning `total_cost_usd`, and preserving cumulative counters); only in plugin-managed `{target_path}` worktrees (**Cases 2–4**, owned exclusively by the active `sdd-review` pipeline during Stage 2 execution — concurrent user/agent editing inside `{target_path}` during Stage 2 is unsupported — and verified clean immediately before Stage 2 launched) does the lead revert uncommitted probe residue via `reset --hard {pre_local_head_sha}` + `clean -ffd` (never `-x`) and re-verify empty `status --porcelain -unormal` afterward with a one-line warning (holding untouched as `needs-human` if cleanup exits non-zero or leaves residue, still returning `total_cost_usd`). Both the Claude Code primary backend and the `Gemini Carbon (High)` fallback emit the same structured payload back to the `sdd-review` lead:

* `verdict`: `"CLEAN"` or `"BUGS_FOUND"`
* `findings[]`: list of objects containing `file`, `line`, `title`, `evidence`, and `fix_guidance`

The `sdd-review` lead owns all tracker interactions — posting reviews/comments (including same-author and GitHub App `HTTP 403` `## SDD Review Verdict:` header handling) and dispatching the Responder subagent inside `{pr-worktree-path}` to implement fixes, run tests, commit, push, and reply to threads. This keeps the Bug Catcher prompt completely identical across backends and free of tracker rituals.

### Sub-decision 3: Claude Code (Opus, High Effort) Primary Backend with Policy-Gated `Gemini Carbon (High)` Fallback

Antigravity's `invoke_subagent.Model` enum (`inherit`, `flash_lite`, `flash`, `pro`, `Gemini Neon/Carbon/Helium/Hydrogen`, `Orchestrator`) does not currently expose Claude models, so a Gemini or Orchestrator parent session cannot cross-spawn an in-harness Claude Opus subagent directly. Therefore:

* **Primary backend**: `sdd-review` invokes Claude Code headlessly via `run_command` (with `BypassSandbox: true`, required for `~/.claude` auth and Anthropic API access) rooted in `cwd = {pr-worktree-path}` as a fresh cold process running **Claude Opus** with **High effort**: `claude -p --model <Bug Catcher Model> --effort <Bug Catcher Effort> --output-format json --json-schema '<verdict-schema>' --no-session-persistence --safe-mode --allowedTools "Read,Grep,Glob,Bash" --disallowedTools "Edit,Write,NotebookEdit,WebFetch,WebSearch,Bash(git push),Bash(git push *),Bash(git commit),Bash(git commit *),Bash(git reset),Bash(git reset *),Bash(git checkout *),Bash(git switch *),Bash(git merge *),Bash(git rebase *),Bash(git cherry-pick *),Bash(git revert *),Bash(git tag *),Bash(git branch -d *),Bash(git branch -D *),Bash(git branch -f *),Bash(git branch -m *),Bash(git branch -M *),Bash(git stash),Bash(git stash *),Bash(git clean *),Bash(git worktree add *),Bash(git worktree remove *),Bash(git worktree prune *),Bash(git worktree move *),Bash(git am *),Bash(git apply *),Bash(git pull),Bash(git pull *),Bash(git fetch *),Bash(git remote *),Bash(git update-ref *),Bash(git config --global *),Bash(git config --system *),Bash(gh),Bash(gh *),Bash(glab),Bash(glab *),Bash(tea),Bash(tea *)"` (plus `--max-budget-usd <remaining_share_usd>` under any active `--loop` budget when `max_dollars > 0` and remaining budget is known, where `remaining_share_usd = reserved_share_usd - chain_spent_usd`; if `<= 0` before launching a round, halt immediately and return `review_outcome: "interrupted"`; `Deny > Ask > Allow`, backed by the non-destructive pre/post SHA integrity check). Wall-clock timeout is enforced via Python `subprocess.run(..., timeout=Bug Catcher Timeout Minutes * 60)` (default `15` minutes), never GNU `timeout`. Before accepting any verdict, inspect the JSON result envelope:
  * If `subtype == "error_max_budget_usd"` (and the post-run SHA/status integrity check above passed; integrity failures take precedence as `"needs-human"` while still returning `total_cost_usd` for `cost_budget` evaluation): return `total_cost_usd` and `review_outcome: "interrupted"` to the top-level loop lead — MUST NOT classify as a runtime failure, MUST NOT fall back to Carbon (even under `always`), and MUST NOT prompt to retry. Nested `sdd-review` never touches `work.budget.json` or `work.lock`; `cost_budget` fires when global `dollars_estimate >= max_dollars` or a solo (`k == 1`) run hit the cap.
  * Denials in `permission_denials` matching `--disallowedTools` are expected barrier hits: record them in the report and **keep the verdict** (when `is_error == false`, `subtype == "success"`, `structured_output` is valid, and pre/post SHAs match). Only **unexpected** `permission_denials` (outside `--disallowedTools`), `is_error == true`, `subtype != "success"`, or missing `structured_output` count as runtime errors under the `Bug Catcher Fallback` policy below (never accepting `"CLEAN"` on exit `0`, quoting denied tools/commands).
  * Otherwise parse `total_cost_usd` and `usage` (`input_tokens`, `output_tokens`) for telemetry, `chain_spent_usd` tracking, and `--max-dollars` accounting.
* **Fallback backend**: `invoke_subagent` with `Model: "Gemini Carbon (High)"` (`Workspace: "inherit"`, explicitly targeting `{pr-worktree-path}`), receiving the identical SDD-free Bug Catcher prompt and structured output schema.
* **Differentiated fallback policy** (`sdd-review` itself applies hold/error labels directly in ALL modes — standalone, `--loop`, and Post-PR Chain):
  * When `Bug Catcher Fallback: never`: BOTH absent `claude` CLI and installed-`claude` runtime failure halt review on that PR with **`review_outcome: "errored"`** (never `"needs-human"`), applying `chain-failed-pre-autofix` when the tracker API is reachable.
  * When `claude` CLI is **absent** (`command -v claude` fails) under `ask-on-error` or `always`: **auto-fallback** immediately to `Gemini Carbon (High)`, emitting a visible warning in the report and recording `fallback_reason: "claude-cli-absent"` in telemetry.
  * When `claude` CLI **is installed** but fails at runtime (auth error, quota exhaustion, timeout, unexpected `permission_denials` outside `--disallowedTools`, `is_error`, missing `structured_output`, or non-zero exit — excluding `error_max_budget_usd`):
    * **Interactive sessions** (`ask-on-error`): **pause and ask the user** via `ask_question` with the captured error, offering: *(1) Fall back to `Gemini Carbon (High)` (this round or remainder of run)*, *(2) Retry Claude Code after resolving the issue*, or *(3) Stop and leave the PR as `needs-human-follow-up` (`review_outcome: "needs-human"`)*.
    * **Unattended `--loop` sessions** (`ask-on-error`): follow ADR-0028's conservative gate posture — do not silently mask a broken installed `claude` setup; mark the PR `needs-human-follow-up` (`review_outcome: "needs-human"`) and record `gates[]` with `name: "bug-catcher-runtime-error"`, `answer: "hold"` (which holds only that PR rather than halting the entire loop). Override with `Review > Bug Catcher Fallback: always` to auto-fallback on runtime errors.

### Sub-decision 4: Staged Gating, Multi-Round Convergence (10-Round Cap), Cold Context, and Bounded Ripple Check

This decision (together with ADR-0038) explicitly amends **ADR-0010**'s 1-round review-response limit, **ADR-0030** Sub-decisions 2, 4, and 6 and Confirmations #2, #6, and #7 (including stopping cleanly on `"needs-human"` without invoking `sdd-respond`, adding `"blocked-ci"` / `"interrupted"`, and updating telemetry fields), and **ADR-0028**'s per-tick 1-round wording: `sdd-work` still invokes `sdd-review` once per PR (plus at most one same-tick re-invocation after an initial `"blocked-ci"` fix, at most one same-tick re-invocation after an `sdd-respond` rebase or conflict-resolution push, at most one same-tick solo retry under remaining tick budget after a partial-slice `"interrupted"` return, or later-tick drain of `"blocked-ci"` / `"interrupted"` PRs — matching `SPEC-0020` "Bounded Review Pipeline Preservation per Loop Iteration"), and each `sdd-review` invocation runs the bounded two-stage convergence pipeline below.

The lead tracks `stage1_approved_sha` (the HEAD SHA that last passed Stage 1 `CLEAN`, or was explicitly overridden at Stage 1 Round `Max Rounds`) and `stage2_approved_sha` (the HEAD SHA that last passed Stage 2 `CLEAN`, or where the user chose `"Approve and merge anyway"` at Stage 2 Round `Max Rounds`). Merge checks run only when `current_head_sha == stage1_approved_sha == stage2_approved_sha` with green CI.

1. **Stage 1 multi-round gate (rounds `1..Max Rounds`, default `10`)**: Run cold `flash` SDD Ritual Reviewer → Responder fixes inside `{pr-worktree-path}` → CI check (Responder owns up to `2` bounded CI-fix attempts on post-push red CI; if still red or pending past `CI Wait Minutes`, halt as `review_outcome: "needs-human"`) → fresh cold Stage 1 re-check, repeating until Stage 1 reports `CLEAN` (`stage1_approved_sha = current_head_sha`). Stage 2 MUST NOT run until Stage 1 is satisfied and CI is green. If Round `Max Rounds` of Stage 1 still reports an unresolved issue, pause and ask the user via `ask_question` (continue `+N` rounds [default `+5`], leave `needs-human-follow-up` [`review_outcome: "needs-human"`], or override into Stage 2 setting `stage1_approved_sha = current_head_sha`), defaulting in unattended `--loop` to `needs-human-follow-up` with `gates[]` `name: "max-rounds-reached"`, `answer: "hold"`.
2. **Stage 2 multi-round bug-catching loop (rounds `1..Max Rounds`, default `10`)**: Once Stage 1 is `CLEAN` (or overridden), launch Round 1 of the cold Adversarial Bug Catcher. Whenever `BUGS_FOUND`, the lead posts findings to the tracker, the Responder fixes inside `{pr-worktree-path}`, runs tests, pushes, handles post-push CI (up to `2` bounded attempts), and the lead launches Round `k + 1` as a **fresh cold Bug Catcher instance** against the updated full PR diff (`base...HEAD`), repeating until `CLEAN` (zero bugs found).
3. **Per-round cold context + stage-scoped declined-item digest**: Every round `k` in both Stage 1 and Stage 2 starts with zero prior reviewer chat history. When `k > 1` and the Responder explicitly declined or rebutted a prior finding (for example, an intentional spec-backed trade-off or verified false positive), the lead injects a concise stage-scoped **declined-item digest** (`file:line` or artifact ID plus a 1–2 sentence factual rebuttal) so fresh rounds do not loop on intentional decisions while still auditing all code from scratch. Hard non-waivable checks (conflict markers, failing CI, misapplied/nonexistent/retired constitution citations, and unanswered `## Always ask the owner` items) cannot be declined via digest.
4. **Round-`Max Rounds` convergence safety valve**: If Round `Max Rounds` of Stage 2 still finds a new or unresolved bug, halt automatic iteration and prompt the user via `ask_question`: *(a) Continue for another `N` rounds (default `+5`)*, *(b) Stop and mark the PR `needs-human-follow-up` (`review_outcome: "needs-human"`)*, or *(c) Approve and merge anyway* (sets `stage2_approved_sha = current_head_sha` and routes through step 5's `current_head_sha == stage1_approved_sha` check — NOT straight to merge — if Stage 2 pushed commits earlier). In unattended `--loop` runs, take `(b)` (`needs-human-follow-up`, no merge) and record `gates[]` with `name: "max-rounds-reached"`, `answer: "hold"`.
5. **Bounded conditional post-Stage-2 ripple check**:
   * **Zero-commit fast path**: Whenever Stage 2 exits to ripple/merge evaluation (whether `CLEAN` on Round 1, `CLEAN` on Round `k > 1` after declining all findings with zero commits, OR `"Approve and merge anyway"` with zero commits) and **`current_head_sha == stage1_approved_sha`**, skip Stage 1 (`post_stage2_ripple_checked: false`) and proceed directly to merge checks.
   * **When `current_head_sha != stage1_approved_sha` (1+ Responder commits pushed since Stage 1 approved)**: Run a cold Stage 1 (`flash`) ritual & ripple check on `current_head_sha` (`post_stage2_ripple_checked: true`), bounded by **at most `2` post-Stage-2 ripple checks** and **at most `1` non-passive-doc ripple re-entry into Stage 2**:
     * If `CLEAN`: set `stage1_approved_sha = current_head_sha` and proceed to merge checks.
     * If **every** path in `git diff --name-only {stage2_approved_sha}..{current_head_sha}` matches `Review > Passive Doc Globs` (default `docs/**, README.md, CHANGELOG.md, LICENSE*` — explicitly excluding `skills/**`, `references/**`, `scripts/**`, `evals/**`, `templates/**`, `docs-site/**`, `AGENTS.md`, `GEMINI.md`, `CLAUDE.md`, and all code/script/test/config files): Responder pushes the passive-doc fix, CI + conflict rescan pass, and Stage 1 runs pass `2` of `2`. If `CLEAN`, set `stage1_approved_sha = stage2_approved_sha = current_head_sha` (passive-doc-only edits are exempt from re-running Stage 2) and proceed to merge checks; if still unresolved on pass `2`, escalate (`ask_question` interactive / `needs-human-follow-up` hold in `--loop`).
     * If **any** path in the ripple fix falls outside `Passive Doc Globs` (executable code, scripts, tests, config, OR executable plugin markdown such as `skills/**` and `references/**`): re-enter Stage 2 continuing the **cumulative `bug_catcher_rounds` counter** (never resetting to `0`, and allowing at most `1` non-passive ripple re-entry per pipeline). If cumulative `bug_catcher_rounds >= Max Rounds` or a second non-passive ripple occurs, halt at the escalation gate instead of looping.

### Sub-decision 5: Configuration and Loop / Post-PR Chain Telemetry

Extend `### SDD Configuration` → `#### Review` (ADR-0015) with optional keys and defaults:

| Key | Default | Values / Purpose |
|-----|---------|------------------|
| `Ritual Model` | `flash` | Antigravity subagent tier for Stage 1 SDD Ritual Reviewer |
| `Bug Catcher Backend` | `claude-code` | `claude-code`, `carbon`, or `inherit` |
| `Bug Catcher Model` | `opus` | Model passed to `claude -p --model` |
| `Bug Catcher Effort` | `high` | Effort passed to `claude -p --effort` |
| `Bug Catcher Fallback` | `ask-on-error` | `ask-on-error` (auto-fallback when absent, prompt on error), `always`, or `never` (`errored`) |
| `Bug Catcher Timeout Minutes` | `15` | Per-invocation wall-clock timeout enforced via Python `subprocess.run(..., timeout=...)` |
| `CI Wait Minutes` | `10` | Bounded wait ceiling for pending CI checks before returning `blocked-ci` |
| `Passive Doc Globs` | `docs/**, README.md, CHANGELOG.md, LICENSE*` | Strict allowlist of passive-doc paths exempt from re-running Stage 2 after a post-Stage-2 ripple fix |
| `Max Rounds` | `10` | Per-stage round cap before prompting the user |

Whenever `sdd-review` runs under an active `--loop` budget (both standalone `sdd-review --loop` and `sdd-work --loop`'s Post-PR Chain), each review invocation enforces `Max Rounds` (`10`) and active wall-clock/dollar ceilings (checked **before every Stage 1 and Stage 2 round**). Only the **top-level loop lead** writes `budget.json`, appends `history.jsonl`, or acquires/releases `{skill}.lock`: it reserves disjoint shares `reserved_share_usd = available_dollars / k` across `k` concurrent runs (overlapping Stage 2 pairs or parallel Post-PR Chains), tracks cumulative `chain_spent_usd` per chain/pipeline, passes `--max-budget-usd <reserved_share_usd - chain_spent_usd>` to `claude -p` on each round (halting and returning `review_outcome: "interrupted"` when `<= 0`), and reclaims unspent reservations from returned `total_cost_usd` deltas. On a mid-pipeline breach, a nested `sdd-review` returns `review_outcome: "interrupted"` plus deltas so the parent `sdd-work` lead drains in-flight siblings before persisting state and releasing `work.lock` (while standalone `sdd-review --loop` drains sibling pairs and releases `review.lock`). Telemetry (`history.jsonl` `tracked_prs[]`) records `review_outcome` (including `"blocked-ci"` and `"interrupted"`), `ritual_rounds`, `bug_catcher_rounds`, `bug_catcher_backend`, `fallback_reason`, and `post_stage2_ripple_checked`.

### Consequences

* Good, because SDD compliance rituals and adversarial bug hunting no longer compete for attention inside a single prompt, letting Stage 2 focus purely on code defects and empirical verification.
* Good, because gating Stage 2 behind the cheap Stage 1 ritual pass avoids spending Opus quota on PRs with conflict markers, failing CI, missing specs, or unapplied cross-artifact updates.
* Good, because cross-harness and cross-model diversity (Claude Code Opus High reviewing Gemini-authored code) catches plausible flag, API, and platform hallucinations that same-family reviewers share.
* Good, because cold-context multi-round iteration catches regressions introduced by fix commits and converges to zero bugs, while the Round-10 gate prevents runaway loops.
* Good, because the tracker-agnostic read/test-only Bug Catcher contract keeps both backends identical and cleanly decoupled from GitHub/GitLab/Gitea API quirks.
* Bad, because end-to-end review latency and token cost rise on PRs that require multiple Stage 2 rounds, and Claude Code runs consume separate Claude Code quota outside Antigravity's bundled model quota.
* Bad, because invoking `claude -p` headlessly requires `BypassSandbox: true` (for `~/.claude` auth and network access) and adds a runtime failure mode when `claude` is installed but unauthenticated or out of quota.
* Neutral, because existing ADR-0010 mechanics — adaptive pairs, worktree reuse, tracker support, parent epic auto-closure, `--dry-run`, and `--no-merge` — remain unchanged.
* Neutral, because PRs whose Stage 2 Round 1 finds zero bugs skip the post-Stage-2 ripple re-check, keeping the clean-PR fast path cheap.

### Confirmation

Implementation will be confirmed by:

1. `SPEC-0009` (`docs/openspec/specs/parallel-pr-review/`) and `SPEC-0020` (`docs/openspec/specs/loop-autonomous-mode/`) are updated with RFC 2119 requirements covering the two reviewer roles, backend/fallback policy, 10-round cap, declined-item digest, conditional post-Stage-2 ripple check, and new telemetry fields.
2. `skills/sdd-review/SKILL.md` dispatches Stage 1 (cheap `flash` SDD Ritual Reviewer, including cross-artifact ripple checks and with explicit regression-hunting removed without forbidding opportunistic catches) and Stage 2 (SDD-free, read/test-only Adversarial Bug Catcher) as separate cold-context subagents/processes, with the lead owning all tracker posts and Responder dispatches.
3. `skills/sdd-work/SKILL.md` removes inline `N == 1` self-review in the Post-PR Chain so every opened PR enters the cold two-stage review pipeline unless `--no-chain` or `--dry-run` is set.
4. `references/antigravity-runtime.md` and `references/shared-patterns.md` document the `#### Review` configuration keys, `claude -p --model opus --effort high` invocation pattern, and `Gemini Carbon (High)` fallback.
5. `references/loop-telemetry.md` and `scripts/sdd-telemetry.py` accept `review_outcome` (including `"blocked-ci"` and `"interrupted"`), `ritual_rounds`, `bug_catcher_rounds`, `bug_catcher_backend`, `fallback_reason`, and `post_stage2_ripple_checked` inside `tracked_prs[]`, plus non-halting `gates[]` `answer: "hold"`.
6. Tests or evals verify: (a) absent `claude` auto-falls back to `Gemini Carbon (High)` with `fallback_reason: "claude-cli-absent"`; (b) installed-but-failing `claude` (incl. unexpected `permission_denials` outside `--disallowedTools` even on exit `0`, while expected deny-list refusals are recorded without voiding a valid verdict) prompts in interactive mode and holds as `needs-human-follow-up` (`answer: "hold"`) in unattended `--loop`; (c) `error_max_budget_usd` (or `reserved_share_usd - chain_spent_usd <= 0`) returns `review_outcome: "interrupted"` without falling back to Carbon (and nested runs never release `work.lock` or write `work.budget.json`); (d) `Bug Catcher Fallback: never` returns `review_outcome: "errored"` with `chain-failed-pre-autofix`; (e) Round `Max Rounds` triggers the user escalation valve; (f) dirty/unpushed worktrees halt as `needs-human` without resetting; (g) Stage 2 SHA drift discards the verdict and leaves worktree/refs/origin untouched while holding as `needs-human`; (h) concurrent runs reserve disjoint `available_dollars / k` shares decremented per round (`--max-budget-usd <reserved_share_usd - chain_spent_usd>`) with single-lead budget writes.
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

Run Stage 1 (cheap cold SDD Ritual Reviewer, rounds `1..10`) to gate Stage 2 (cold SDD-free Adversarial Bug Catcher on Claude Code Opus High / `Gemini Carbon (High)` fallback, rounds `1..10`), followed by a conditional cheap Stage 1 ripple check if Stage 2 pushed commits.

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

    Backend -->|"remaining_share &lt;= 0"| CostStop["Return interrupted (cost_budget / slice)"]
    Backend -->|"claude-code &amp; ready"| Opus["Stage 2: claude -p (Opus, High, JSON, scoped deny, reserved $, timeout)"]
    Backend -->|"Absent (never)"| Err["Return errored (+ label)"]
    Backend -->|"Absent (fallback)"| WarnFall["Warn + fallback_reason: claude-cli-absent"]
    Backend -->|"carbon / inherit"| Carbon["Stage 2: Gemini Carbon (High) / inherit"]
    WarnFall --> Carbon

    Opus --> CleanWT{"Post-Stage-2 SHAs unchanged &amp; status/cleanup OK?"}
    Carbon --> CleanWT
    CleanWT -->|"SHA drift / Case 1 dirty / status or cleanup fail"| Human
    CleanWT -->|"Pass"| Env{"Envelope / verdict"}
    Env -->|"error_max_budget_usd"| CostStop
    Env -->|"Installed error / unexpected denials (never)"| Err
    Env -->|"Installed error / unexpected denials (always)"| SetCarbon["Set active backend = carbon (round or run) + fallback_reason"]
    SetCarbon --> PreS2
    Env -->|"Installed error / unexpected denials (ask)"| ErrGate{"Interactive?"}
    ErrGate -->|"No (--loop)"| Human
    ErrGate -->|"Yes"| AskFall["Ask User (Carbon / retry / hold)"]
    AskFall -->|"Fallback (Carbon)"| SetCarbon
    AskFall -->|"Retry Claude"| PreS2
    AskFall -->|"Stop / hold"| Human
    Env -->|"Valid structured_output"| S2Check{"Stage 2 CLEAN?"}
    S2Check -->|"Bugs found, round &lt; Max"| S2Post["Lead Posts + Responder Fixes + CI (&lt;= 2) + Digest (reset per-round fallback)"]
    S2Post --> PreS2
    S2Check -->|"Bugs found, round == Max"| S2Gate["Ask User (continue +5 / hold / merge anyway)"]
    S2Gate -->|"Continue"| S2Post
    S2Gate -->|"Needs human / hold"| Human
    S2Gate -->|"Merge anyway"| Pushed

    S2Check -->|"Yes (0 bugs)"| Pushed{"HEAD != stage1_approved_sha?"}
    Pushed -->|"No (0 commits)"| MergeCheck{"--no-merge or BLOCKED?"}
    Pushed -->|"Yes (pass &lt;= 2)"| Ripple["Final Cold Stage 1 Ripple Check (flash)"]
    Ripple --> RippleOk{"Ripple Clean?"}
    RippleOk -->|"Yes"| MergeCheck
    RippleOk -->|"Passive doc only (pass &lt; 2)"| Ripple
    RippleOk -->|"Non-passive edit (re-entry &lt; 1 &amp; cum &lt; Max)"| PreS2
    RippleOk -->|"Cap reached"| Human

    MergeCheck -->|"Yes"| Pending["Approved, Pending Manual Merge"]
    MergeCheck -->|"No"| Merge["Merge PR + Tier 1 Index Update + Epic Close"]
```

```mermaid
sequenceDiagram
    participant Lead as sdd-review Lead
    participant Ritual as Stage 1 Ritual (flash)
    participant Catcher as Stage 2 Bug Catcher (Opus High / Carbon High)
    participant Responder as Responder ({pr-worktree-path})
    participant Tracker as Tracker (GH / GL / Gitea)

    Lead->>Tracker: Conflict-marker gate + Entry CI gate (wait &lt;= CI Wait Min)
    Lead->>Lead: Resolve {pr-worktree-path} (reuse / add / --detach)
    loop Stage 1 rounds 1..Max Rounds
        Lead->>Ritual: Cold diff, {pr-worktree-path}, specs, ADRs, constitution, qmd refs, digest
        Ritual-->>Lead: Ritual findings or CLEAN
        Lead->>Tracker: Post Stage 1 review
        Lead->>Responder: Fix Stage 1 findings, CI (&lt;= 2)
        Responder-->>Lead: Pushed fix + declined digest + CI green
    end

    loop Stage 2 rounds 1..Max Rounds (cumulative)
        Lead->>Lead: Pre-Stage-2 clean + SHA check
        Lead->>Catcher: Fresh cold code + {pr-worktree-path} + supporting specs/ADRs + digest
        Catcher-->>Lead: Structured JSON (CLEAN or BUGS_FOUND + evidence + cost)
        Lead->>Lead: Post-Stage-2 SHA + status -unormal check (before subtype)
        Lead->>Tracker: Post Bug Catcher findings
        Lead->>Responder: Fix defects, test, push, CI (&lt;= 2), reply
        Responder-->>Lead: Pushed fix + declined digest + CI green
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
