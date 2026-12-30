---
name: sdd-review
description: Review and merge pull requests produced by sdd-work using reviewer-responder subagent pairs, including adversarial pre-merge PR review and autonomous --loop PR watching until merge. Use when the user asks to review PRs, run an adversarial or spec-aware review before merging, merge reviewed PRs from a spec or branch batch, watch a PR autonomously until it merges, or resume a PR review loop. Do NOT use when the request is still implementing code or opening a PR, or for meta questions about how sdd-review, adversarial review, or its flags work.
---

<!-- Governing: ADR-0017, SPEC-0015 REQ "Conflict-Marker CI Gate" -->
<!-- Governing: ADR-0015 (Markdown-Native Configuration), SPEC-0014 REQ "Config Resolution Pattern" -->
<!-- Governing: ADR-0039 (Two-Stage PR Review), SPEC-0009 -->

# Review and Merge PRs

> **Antigravity Runtime.** Resolve `{plugin-root}` as two directories up from this `SKILL.md` (`{plugin-root}/skills/sdd-review/SKILL.md`). Tool conventions, project memory resolution (`AGENTS.md`, `GEMINI.md`, then `CLAUDE.md`), and subagent/worktree rules live in `{plugin-root}/references/antigravity-runtime.md`. Citations of `shared-patterns.md § "Section"` refer to a single `##` heading in `{plugin-root}/references/shared-patterns.md` — read only that section.

You review PRs produced by `sdd-work` using adaptive cold-context reviewer-responder pairs in a two-stage pipeline: **Stage 1** (cheap `flash` SDD Ritual Reviewer) gates **Stage 2** (SDD-free Adversarial Bug Catcher). The `sdd-review` lead owns all tracker review submissions, Responder dispatches, holds/labels, merges, Tier 1 index updates, and epic closures. See ADR-0010, ADR-0039, and SPEC-0009.

<!-- Governing: ADR-0028 (/loop Autonomous Mode), SPEC-0020 REQ "Lockfile Schema and Acquisition", SPEC-0020 REQ "Budget Schema and Persistence", SPEC-0020 REQ "Telemetry Schema", SPEC-0020 REQ "Resume Contract", SPEC-0020 REQ "Resume Contract Reconciliation" -->

> **Loop Mode (opt-in).** Load `{plugin-root}/references/loop-mode-review.md` (plus `loop-primitives.md` and `loop-telemetry.md`) **only** when `--loop`, `--resume`, `--status`, or `--cancel` is passed. Without those flags, do not load them and create no `.sdd/loop/` artifacts.

## Process

<!-- Governing: ADR-0016 (Workspace Mode), SPEC-0014 REQ "Artifact Path Resolution" -->

0. **Resolve artifact paths**: Follow `{plugin-root}/references/shared-patterns.md` § "Artifact Path Resolution" (honoring `--module <name>`) to resolve `{spec-dir}`.

   <!-- Governing: ADR-0037 (SDD Constitution), ADR-0015 (Markdown-Native Configuration) -->

   0a. **Resolve constitution**: Follow `shared-patterns.md` § "Constitution Resolution" once per run; pass `{constitution}` **strictly to Stage 1** (never Stage 2, keeping Stage 2 SDD-free). Stage 1 verifies citations only. No constitution file means silent skip with no prompt or mention (ADR-0037).

1. **Parse arguments**: Extract targets and flags from the user's request.
   - **Targets**: `SPEC-XXXX` (open PRs matching spec branch patterns or referencing the spec), explicit PR numbers (e.g., `101 102`), or omitted (list `find {spec-dir} -mindepth 2 -maxdepth 2 -name spec.md`, read titles, pick via `ask_question`).
   - **Flags**:
     - `--pairs N`: Max concurrent pairs. Default: `2` (`Review > Max Pairs`).
     - `--backend {carbon-then-claude-code|claude-code|carbon|inherit}`: Stage 2 backend. Default: `carbon-then-claude-code` (`Review > Bug Catcher Backend`).
     - `--max-rounds N`: Per-stage round cap before prompting. Default: `10` (`Review > Max Rounds`).
     - `--opus-max-rounds N`: Phase 2b Opus round cap under `carbon-then-claude-code` (`>= 1`; ignored on single-phase backends). Default: `3` (`Review > Bug Catcher Opus Max Rounds`).
     - `--max-round-usd X`: Per-round `--max-budget-usd` cap under `--loop` (`min(cap, remaining_share_usd)`; `0` disables). Default: `5.00` (`Review > Bug Catcher Max Round USD`).
     - `--bug-catcher-timeout N`: Per-invocation `claude -p` wall-clock timeout (minutes). Default: `15` (`Review > Bug Catcher Timeout Minutes`).
     - `--ci-wait-minutes N`: Bounded wait ceiling for pending CI before returning `blocked-ci`. Default: `10` (`Review > CI Wait Minutes`).
     - `--no-merge`: Approve without merging. Default: off.
     - `--dry-run`: Preview targets and pair assignments with zero side effects. Default: off.
     - `--module <name>`: Resolve artifact paths relative to the named module. Default: none.

2. **Detect tracker**: Follow `shared-patterns.md` § "Tracker Detection". Only GitHub, GitLab, and Gitea are supported (PR/MR API required); reject Beads/Jira/Linear with an explanation. Prefer connected MCP tools, falling back to `gh`, `glab`, or `tea` via `run_command`.

3. **Discover target PRs**: Read Step 5 config (`#### Review` and `#### Worktrees`) before Steps 3a–3b so `CI Wait Minutes` and `Worktrees > Base Dir` are available.
   - **GitHub**: `gh pr list --search "SPEC-XXXX" --json number,title,headRefName,baseRefName,headRefOid,isCrossRepository,body,url --limit 50` (or `gh pr view {number}` with the same `--json` fields).
   - **Gitea**: `tea api --login {login} 'repos/{owner}/{repo}/issues?q=SPEC-XXXX&type=pulls&state=open'` (`tracker-gitea.md`). For each PR, also fetch `repos/{owner}/{repo}/pulls/{number}` for `.head.sha`, `.head.ref`, `.base.ref`, and fork check (`.head.repo == null or .head.repo.id != .base.repo.id`).
   - **GitLab**: `glab mr list -R {owner}/{repo} --search "SPEC-XXXX" --output json --per-page 100` (or `glab mr view {number} -R {owner}/{repo} --output json`, `tracker-gitlab.md`); inspect `.sha // .diff_refs.head_sha` (synchronous `.sha` primary since `diff_refs` is absent on list and async-null after push), `.source_branch`, `.target_branch`, and fork check (`.source_project_id != .target_project_id`).
   - If no open PRs match, suggest running `sdd-work`.

3a. **Conflict-marker CI gate** (Governing: ADR-0017, SPEC-0015 REQ "Conflict-Marker CI Gate"): Runs **first** before CI checks, context loading, and Stage 1. When a pair starts **that PR's own** Pre-Review Gates, capture/refresh `{expected-head-sha}` from the tracker immediately before Steps 3a–3b (so pushes while queued are reviewed normally).
   1. Fetch full diff: GitHub `gh pr diff {number}`; Gitea `tea api --login {login} repos/{owner}/{repo}/pulls/{number}.diff`; GitLab `glab mr diff {number} -R {owner}/{repo} --raw`.
   2. Pipe to `python3 {plugin-root}/scripts/sdd-check-conflicts.py --diff -` (never improvise Python one-liners). Flags `<<<<<<<`/`>>>>>>>` always, and `=======` only between a pair in the same file. Exit `0` = clean, `1` = markers found, `2` = error/no diff.
   3. **Exit `1`**: Under `--dry-run`, note `"Conflict markers"`. Otherwise lead submits `REQUEST_CHANGES` per Step 10 (`## Conflict Markers Detected`, `| File | Line(s) |` table, `"Please resolve all conflicts and push again."`), skips Stage 1/2/Responder, records `review_outcome: "changes-requested"` (`ritual_rounds: 0`, `bug_catcher_rounds: 0`, `bug_catcher_backend: "skipped"`, `post_stage2_ripple_checked: false`), and reports `"Rejected: conflict markers"`.
   4. **Exit `2`**: Never treat as clean. Under `--dry-run`, note `"Error (diff)"`. Otherwise apply `chain-failed-pre-autofix` (when reachable; try-then-create per `shared-patterns.md` § "Try-Then-Create Label Pattern"), skip Stage 1/2/Responder, halt **that PR** with `review_outcome: "errored"` (zeroed counters, `bug_catcher_backend: "skipped"`, `post_stage2_ripple_checked: false`), and continue remaining PRs.
   5. **Post-Responder-push rescan**: Re-run `sdd-check-conflicts.py --diff -` after **every Responder push** before the next Stage 1/2/ripple round or merge (within the 2-attempt post-push fix cap; blocks approval/merge).
   6. **Exit `0`**: Proceed to Step 3b.

3b. **Entry CI gate** (lead-owned; Governing: ADR-0039, SPEC-0009): Runs before Step 6a and Stage 1 using `CI Wait Minutes` (default `10`, `--ci-wait-minutes N`).
   - **Check**: GitHub `gh pr view {number} --json statusCheckRollup` (`gh pr checks` exits `1` on `"no checks reported"`); Gitea `repos/{owner}/{repo}/commits/{sha}/status`; GitLab `glab mr view {number} -R {owner}/{repo} --output json` (`.head_pipeline`).
   - **`--dry-run`**: Read status non-blockingly for Step 6; skip Steps 3c–4a and exit at Step 6.
   - **Empty checks list (check BEFORE pass/pending/fail)**: GitHub `statusCheckRollup` empty; Gitea `.total_count == 0` or `.statuses` empty (before `.state`); GitLab `.head_pipeline == null`. Check for CI workflows (`.github/workflows/*.{yml,yaml}`, `.gitlab-ci.yml`, `.gitea/workflows/*.{yml,yaml}`) in `{lead-workspace}` **and** Step 3a PR diff paths, or required branch-protection checks. If none exist, treat as passing immediately; if they exist, poll ~every `5s` up to a **30-second registration grace window** (within `CI Wait Minutes`), treating zero registered checks after 30s as non-triggered/passing.
   - **Pending/queued/in-progress**: Bounded wait up to `CI Wait Minutes` (no unbounded sleep).
   - **Failing on entry OR still pending after `CI Wait Minutes`**: Stop without spawning Stage 1/2/Responder; record `review_outcome: "blocked-ci"` (zeroed counters, `bug_catcher_backend: "skipped"`, `post_stage2_ripple_checked: false`); continue remaining PRs.

3c. **Tier 4 issues sync** (Governing: ADR-0026, SPEC-0019; skipped under `--dry-run`): Check `python3 {plugin-root}/scripts/sdd-tracker-sync.py --check-freshness` (reads `{sdd-root}/.sdd/issues/_meta.json`; exit `0` = fresh within 5 min, skip). Otherwise pipe tracker JSON into `sdd-tracker-sync.py --tracker {tracker} --input -` (`tracker-sync.md`) and print `"Syncing N issues from {tracker}…"`. On failure, warn once and fall back to live tracker queries (never block).

4. **Load architecture context** (skipped under `--dry-run`): If a spec is provided or inferable from PR metadata (`SPEC-XXXX`), read `spec.md`, `design.md` (running `shared-patterns.md` § "Spec Pairing Validation"), and referenced ADRs from `{spec-dir}`. If none, note spec compliance could not be verified. Pass this context to Stage 1 only.

4a. **qmd missing-reference retrieval** (Governing: ADR-0024, SPEC-0019; skipped under `--dry-run`): Executed inside Stage 1 per Step 9.2 (`{repo}-adrs` and `{repo}-issues`, `limit: 8`, `minScore: 0.4`, ADR-0024 hard-stop on `qmd` outage).

5. **Read review config** (consumer-only; Governing: SPEC-0009 REQ "Configuration Resolution"): Read `### SDD Configuration` → `#### Review` from the active project memory file (`AGENTS.md` → `GEMINI.md` → `CLAUDE.md`) via `shared-patterns.md` § "Config Resolution". **Never** modify the memory file or read `.claude-plugin-design.json`.

   | Key | Default | Values / CLI Override |
   |-----|---------|-----------------------|
   | `Max Pairs` | `2` | Max concurrent pairs (`--pairs N`) |
   | `Merge Strategy` | `squash` | `squash`, `merge`, or `rebase` |
   | `Auto Cleanup` | `false` | Auto-remove merged worktrees (`<canonical-pr-worktree-path> != <canonical-lead-workspace>`), branch refs, and best-effort `git update-ref -d refs/sdd/review-base/{pr-number}` |
   | `Ritual Model` | `flash` | Stage 1 SDD Ritual Reviewer subagent tier |
   | `Bug Catcher Backend` | `carbon-then-claude-code` | `carbon-then-claude-code`, `claude-code`, `carbon`, or `inherit` (`--backend`) |
   | `Bug Catcher Opus Max Rounds` | `3` | Phase 2b Opus round cap under `carbon-then-claude-code` (`--opus-max-rounds N`) |
   | `Bug Catcher Max Round USD` | `5.00` | Per-round `--max-budget-usd` cap under `--loop` (`--max-round-usd X`; `0` disables) |
   | `Bug Catcher Model` | `opus` | Model for `claude -p --model` |
   | `Bug Catcher Effort` | `high` | Effort for `claude -p --effort` |
   | `Bug Catcher Fallback` | `ask-on-error` | `ask-on-error`, `always`, or `never` (`errored`) |
   | `Bug Catcher Timeout Minutes` | `15` | Per-invocation `claude -p` timeout (`--bug-catcher-timeout N`) |
   | `CI Wait Minutes` | `10` | Pending CI wait ceiling (`--ci-wait-minutes N`) |
   | `Passive Doc Globs` | `docs/**, README.md, CHANGELOG.md, LICENSE*` | Passive-doc allowlist exempt from Stage 2 re-run after ripple fix |
   | `Max Rounds` | `10` | Per-stage round cap before prompting (`--max-rounds N`) |

6. **Dry-run gate**: If `--dry-run` is set, output the preview table and **exit before Step 6a** (no worktrees, subagents, `claude -p`, reviews, or merges):
   ```
   ## Dry Run: sdd-review SPEC-0003
   Would review {N} PRs using {pair-count} reviewer-responder pairs.
   | # | PR | Title | Branch | CI | Pair |
   |---|----|-------|--------|----|------|
   | 1 | #101 | JWT Token Generation | feature/42-jwt-token-generation | Pass | Pair 1 |
   No reviews submitted. No merges performed.
   ```

6a. **Pre-Stage-1 worktree resolution (`{pr-worktree-path}`)** (Governing: ADR-0039, SPEC-0009):

   - **Top-down `{Base Dir}` validation & aliasing guard**:
     - Relative `{Base Dir}` (default `.sdd/worktrees/`): canonicalize only `{lead-workspace}` via `realpath`; strip at most one trailing `/` from `{Base Dir}` (keep `{branch-name}` unstripped); reject empty, `.`, or `..` segments in both; walk top-down below `<canonical-lead-workspace>` checking every component with `os.path.islink` / `[ -L ]` (never call `realpath` below `<canonical-lead-workspace>` or on `{target_path}`).
     - Absolute `{Base Dir}`: strip leading `/` and at most one trailing `/` from `{Base Dir}`; reject empty, `.`, or `..` segments in both; walk existing prefixes top-down from `/` calling `realpath` only until matching `<canonical-lead-workspace>` or the first non-existent component (macOS `/tmp`, `/var/folders`), then check remaining components top-down with `os.path.islink` / `[ -L ]`.
     - Set `{target_path} = <canonical-base-dir>/{branch-name}`; use `lstat` / `os.path.lexists` (`[ -e "$p" ] || [ -L "$p" ]`) for all existence/collision checks.
     - **Aliasing guard**: if `{target_path} == <canonical-lead-workspace>` (or ancestor), MUST NOT enter `prunable` cleanup or Cases 2–4 — handle strictly as Case 1 if checked out on `refs/heads/{branch-name}`, else hold untouched as `needs-human`. Guard `Auto Cleanup` (and post-Stage-2 reset/clean) by `<canonical-pr-worktree-path> != <canonical-lead-workspace>`.
   - **Cross-repo fork guard (before fetch)**: Reject forks (`isCrossRepository == true`; Gitea `.head.repo == null or .head.repo.id != .base.repo.id`; GitLab `.source_project_id != .target_project_id`) before fetching: label `needs-human-follow-up`, halt **that PR** (`needs-human`, zeroed counters, `bug_catcher_backend: "skipped"`), continue.
   - **Serialized fetch, `prev_remote_sha`, `ls-remote`, & stacked-PR-safe `{base-ref}`**:
     - Serialize Step 6a fetches in `{lead-workspace}` across concurrent pairs (prevents `FETCH_HEAD` races and ref lock contention).
     - Snapshot `prev_remote_sha = git -C {lead-workspace} rev-parse --verify --quiet refs/remotes/origin/{branch-name}` (empty if absent).
     - Check `remote_head_sha` via `git -C {lead-workspace} ls-remote --heads origin refs/heads/{branch-name}` (exact ref bare SHA) **before** updating refs. On failure, empty/ambiguous output, or `remote_head_sha != {expected-head-sha}`, touch no worktree/ref, label `needs-human-follow-up`, halt **that PR** (`needs-human`; zeroed counters initially, cumulative on mid-pipeline re-syncs), continue.
     - Fetch `git -C {lead-workspace} fetch --refmap="" origin refs/heads/{branch-name} +refs/heads/{base-branch}:refs/sdd/review-base/{pr-number}` (`{base-ref} = refs/sdd/review-base/{pr-number}`, protecting stacked parent `refs/remotes/origin/{base-branch}`); verify `FETCH_HEAD == {expected-head-sha}`.
     - Promote `git -C {lead-workspace} update-ref refs/remotes/origin/{branch-name} {remote_head_sha}` **only after** Case 1–4 guards and sync/`worktree add` succeed.
     - On every successful Case 2–4 Step 6a resolution (incl. Case 2 clean `HEAD == {remote_head_sha}` no-op) and every Responder push from `{target_path}`: write/refresh `{remote_head_sha}` (or pushed SHA) in `$(git -C {target_path} rev-parse --path-format=absolute --git-dir)/sdd-last-synced-sha` AND append/deduplicate (last `64` SHAs) into `$(git -C {lead-workspace} rev-parse --path-format=absolute --git-common-dir)/sdd-last-synced/<sha256("refs/heads/" + branch-name)>`.
     - Define `unpushed_count == 0` for `<sha>`: `git -C {lead-workspace} rev-list --count <sha> ^{remote_head_sha}` with optional negative exclusions appended independently: `^{prev_remote_sha}` (non-empty; Cases 2–4 & `prunable`) and `^{last_synced_sha}` (Cases 2–4 & `prunable`, **NEVER Case 1**) for every non-empty SHA from per-worktree `sdd-last-synced-sha` (in `prunable` cleanup, match `<git-common-dir>/worktrees/<id>/gitdir` resolving relative contents lexically via `normpath(join(entry_dir, raw_gitdir))` for Git 2.48+) and `<git-common-dir>/sdd-last-synced/<sha256>` where `git -C {lead-workspace} cat-file -e "${last_synced_sha}^{commit}"` exits `0`.
   - **Targeted `prunable` cleanup & broken/unregistered guard**: Inspect `git -C {lead-workspace} worktree list --porcelain` (never global `git worktree prune`). If `{target_path}` is `prunable` (not `locked`), `detached` or attached to `refs/heads/{branch-name}`, `! lexists(target_path)`, and `unpushed_count == 0` for `<registered-head-sha>`: unconditionally merge per-worktree `sdd-last-synced-sha` into `<git-common-dir>/sdd-last-synced/<sha256>` (last `64` SHAs), then run `git -C {lead-workspace} worktree remove --force <porcelain-worktree-path>` (exact porcelain string). Otherwise if `prunable` (still on disk per `lexists`, different branch, missing/unreadable `HEAD`, or unpushed/failed check), `locked` while missing on disk, or unregistered while `lexists(target_path)`, preserve untouched, label `needs-human-follow-up`, halt **that PR** (`needs-human`), continue.
   - **Cases 1–4** (NO `reset --hard` fallback anywhere; check `status --porcelain -unormal` exit `0` + empty AND no active sequencer [`rebase-merge`, `rebase-apply`, `MERGE_HEAD`, `CHERRY_PICK_HEAD`, `REVERT_HEAD`, `BISECT_LOG` under `--path-format=absolute --git-dir`] in Cases 1–2 even when `HEAD == {remote_head_sha}`):
     - **Case 1 (`{lead-workspace}` on `refs/heads/{branch-name}`)**: Guards above; if `HEAD == {remote_head_sha}`, no-op. Else strictly fast-forward only (`rev-list --count HEAD ^{remote_head_sha} == 0`, NO `prev_remote_sha`/`sdd-last-synced-sha`), check `diff --name-only --no-renames --diff-filter=A HEAD {remote_head_sha}` for untracked/ignored/parent-dir collisions via `lexists`, and run `merge --ff-only --no-overwrite-ignore {remote_head_sha}`. `{pr-worktree-path} = {lead-workspace}`.
     - **Case 2 (`{target_path}` registered)**: Check wrong-branch attachment **first** (neither `refs/heads/{branch-name}` nor `detached` → hold untouched `needs-human`); verify `rev-parse --show-toplevel == resolved {target_path}`; run clean/sequencer guards above. If `HEAD == {remote_head_sha}`, refresh `sdd-last-synced-sha` and per-branch list (no-op). Else verify `unpushed_count == 0` for `{target_path}`'s `HEAD` + added-path collision check (`lexists`), then sync with `--no-overwrite-ignore`: `detached` → `checkout --detach --no-overwrite-ignore {remote_head_sha}`; attached ancestor → `merge --ff-only --no-overwrite-ignore {remote_head_sha}`; attached non-ancestor (clean force-push) → `checkout -B {branch-name} --no-overwrite-ignore {remote_head_sha}`. `{pr-worktree-path} = {target_path}`.
     - **Case 3 (not checked out anywhere, `{target_path}` absent)**: If local `refs/heads/{branch-name}` exists, guard `unpushed_count == 0`. Run `git -C {lead-workspace} worktree add -B {branch-name} {target_path} {remote_head_sha}` (never `--force`).
     - **Case 4 (checked out in external `W`, `{target_path}` absent)**: Do NOT inspect `W`'s working tree; guard `unpushed_count == 0` for `refs/heads/{branch-name}`. Run `git -C {lead-workspace} worktree add --detach {target_path} {remote_head_sha}` (never `--force`).
   - **On any guard, sync, or `worktree add` failure**: NEVER run `reset --hard`, `checkout -B`, `checkout --detach`, `worktree add --force`, or `clean`. Preserve worktree/ref untouched, report path + reason (colliding path or unpushed/diverged SHAs), label `needs-human-follow-up` (when reachable), halt **that PR** (`review_outcome: "needs-human"`; zeroed counters initially, cumulative on mid-pipeline re-syncs), continue.

7. **Form adaptive pairs & enforce cold-context isolation** (Governing: SPEC-0009 REQ "Pair Orchestration, PR Distribution, and Cold-Context Isolation"):
   - **Pair count**: `min(PR count, Review > Max Pairs)` (default `2`; single PR uses `1` pair). Up to `Max Pairs` PR pipelines MAY run concurrently across pairs, including concurrent Stage 2 runs isolated in per-PR `{pr-worktree-path}`.
   - **Cold-context isolation**: Both Stage 1 and Stage 2 MUST run in separate cold-context subagents/processes — NEVER inline inside `sdd-work` (including `N == 1`). Pass only cold diff, absolute `{pr-worktree-path}`, and artifact pointers with zero author narrative or happy-path summaries.
   - **Single-lead budget ownership**: Under an active `--loop` budget, only the top-level loop lead writes `budget.json` or manages `.sdd/loop/*.lock`, reserving equal share `reserved_share_usd = available_dollars / launching_pairs` across idle slots concurrently receiving a new share in that dispatch.
   - **Degraded comment-only sequential fallback** (when subagent spawning fails): Emit a visible warning that cold-context isolation was unavailable; obey context hygiene (`--name-only` plus targeted per-file excerpts, not full inline diffs); post findings strictly as `COMMENT` reviews (never `APPROVE`); MUST NOT auto-fix or merge; apply `needs-human-follow-up`; exit with `review_outcome: "needs-human"` (`bug_catcher_backend: "skipped"`).
   - Do **not** invoke `swarm` unless the user explicitly requested `/swarm`. Track pairs via `update_steps` / `update_focus` and manage helpers via `manage_subagents`.

8. **Distribute PRs**: Assign PRs round-robin (`PR 1 → Pair 1`, `PR 2 → Pair 2`, `PR 3 → Pair 1`, ...). Pass each assigned batch — including absolute `{pr-worktree-path}`, `{base-ref}`, and `{expected-head-sha}` — to its pair.

9. **Stage 1 — SDD Ritual Reviewer protocol** (Governing: ADR-0039, SPEC-0009 REQ "Stage 1 — SDD Ritual Reviewer Protocol"):

   Before **each Stage 1 round**, check active `--loop` wall-clock (`minutes_elapsed >= max_minutes`) and dollar ceilings: halt returning `review_outcome: "interrupted"` if `minutes_elapsed >= max_minutes`, or when `max_dollars > 0` if `(dollars_estimate is not None and dollars_estimate >= max_dollars)` or (when `#### Loop Cost Rates` is configured) `remaining_share_usd <= 0`. When `#### Loop Cost Rates` is unconfigured, `$0`-rate in-harness Stage 1 rounds remain eligible while `(max_dollars == 0 or dollars_estimate is None or dollars_estimate < max_dollars)` and `minutes_elapsed < max_minutes`.

   Spawn a cold, read-only Stage 1 subagent via `invoke_subagent` (`TypeName: "self"`, `Workspace: "inherit"`, `Model: {Review > Ritual Model}` default `"flash"`), explicitly passing absolute `{pr-worktree-path}` (`Workspace: "inherit"` starts with `pwd == {lead-workspace}`). Stage 1 MUST target `{pr-worktree-path}` on every `read_file`, search, and `run_command` call.

   **Stage 1 checks** (conflict markers and entry CI are already gated by Steps 3a–3b):
   1. **Spec & ADR compliance**: Check the PR diff against linked issue `## Requirements` / `## Acceptance Criteria` and governing ADR decisions.
   2. **`qmd` missing-reference retrieval** (SPEC-0019): Hybrid-query per `qmd-helpers.md` § "Hybrid Retrieval" (`lex`: PR title + basenames + symbols; `vec`: one-sentence summary; `intent`: `"sdd-review — find ADRs and prior issues this PR should reference"`; `collections: ["{repo}-adrs", "{repo}-issues"]`; `limit: 8`, `minScore: 0.4`). Unreferenced ADR match → finding citing ADR ID & score; unreferenced issue match → informational note. On `qmd` unreachable/timeout, surface error and **stop** (hard-stop per ADR-0024; `review_outcome: "errored"` + `chain-failed-pre-autofix` when reachable).
   3. **Constitution citation verification** (ADR-0037, only when `{constitution}` exists):
      | Condition | Finding |
      |-----------|---------|
      | Diff contradicts/misapplies Rule N | `Owner rule misapplied: Rule N ({title}) — {what diff did}` — **blocking** |
      | Rule N does not exist | `Owner rule misapplied: Rule N not in {constitution-path}` — **blocking** |
      | Rule N is `retired` | `Owner rule misapplied: Rule N is retired` (cite replacement if stated) — **blocking** |
      | Rule's `Governs` ADR/spec contradicted | Cite that ADR/spec alongside the misapplication — **blocking** |
      | Needed rule not cited | Non-blocking note only (never a blocker) |
      Unanswered `## Always ask the owner` decision → **blocking** (`Standing rule says ask: {bullet}`).
   4. **Cross-artifact ripple analysis**: Inspect `{pr-worktree-path}` to verify whether touched code, CLI flags, schemas, or skills contradict or omit matching updates in governing specs, ADRs, `references/*`, `evals/*`, or `docs-site/*`.

   **Prompt hygiene**: Do NOT instruct Stage 1 to hunt for regressions or general code quality, and forbid non-spec style nits. Do NOT forbid opportunistic defect reports — any real bug caught during Stage 1 is a valid blocking finding fixed before Stage 2 runs.

   **Gating, declined-item digest, & `1..Max Rounds` loop**:
   - Stage 2 MUST NOT start until Stage 1 reports `CLEAN` (recording `stage1_approved_sha = current_head_sha`) with green CI.
   - On blocking findings: lead posts review (Step 10), dispatches Responder in `{pr-worktree-path}` (Step 10), and launches a fresh cold Stage 1 subagent for Round `k + 1`.
   - On Round `k > 1`, pass a concise Stage-1 **declined-item digest** (`file:line` or artifact ID + 1–2 sentence factual rebuttal) for waivable declined items. Hard non-waivable checks (conflict markers, failing CI, misapplied/nonexistent/retired constitution citations, unanswered `## Always ask the owner` items) MUST NOT be declined via digest.
   - If Round `Max Rounds` (default `10`) remains unresolved: interactive → `ask_question` (`continue +5` / `stop and mark needs-human-follow-up` / `override and proceed to Stage 2`, setting `stage1_approved_sha = current_head_sha`); unattended `--loop` → apply `needs-human-follow-up`, return `review_outcome: "needs-human"` (`gates[]` `name: "max-rounds-reached"`, `answer: "hold"`) without launching Stage 2.
   - Once `stage1_approved_sha` is recorded with green CI, proceed to Step 9a (Stage 2 Adversarial Bug Catcher).

9a. **Stage 2 — Cold-Context Adversarial Bug Catcher & Ripple Check** (Governing: ADR-0039, SPEC-0009): Load `{plugin-root}/references/review-bug-catcher.md` on-demand (verbatim prompt, `--disallowedTools`, wrapper flags, JSON invariants, fallback matrix). Run per pair in `{pr-worktree-path}` (SDD-free, read/probe-only, `/tmp` fixtures; no repo mutations or tracker API calls):
    - **Integrity (all backends/exits/timeouts, BEFORE envelope checks)**: Verify clean `status --porcelain -unormal` and `pre_local_head_sha == pre_remote_head_sha == {expected-head-sha}` (`+ pre_branch_ref_sha` if attached); re-check after reaping. SHA drift/unreadable remote discards verdict (no fallback, zero `reset`/ref move/force-push/`clean`) → `needs-human` (beats `interrupted`/`errored`, returns cost deltas). Matching SHAs + dirty/failed status: Case 1 (`== <canonical-lead-workspace>`) or failed status preserves untouched (`needs-human`); Cases 2–4 clean probe residue via `reset --hard {pre_local_head_sha}` + `clean -ffd` (no `-x`) and re-verify.
    - **Backends & budget**: Default `carbon-then-claude-code` (Phase 2a cold `Gemini Carbon (High)` `1..effective_max_rounds` → `carbon_clean_sha`; Phase 2b literal `{plugin-root}/scripts/sdd-bug-catcher.py run`, `BypassSandbox: true`, `1..effective_opus_max` default `3`, carrying `{digest}`; accepts `carbon_clean_sha` on fallback when `HEAD == carbon_clean_sha`). Single-phase `claude-code`, `carbon`, `inherit` selectable. Expected `--disallowedTools` hits kept; unexpected denials/errors/timeouts/bad JSON follow `Bug Catcher Fallback` (`ask-on-error` prompt or `--loop` `answer: "hold"`; `always` latched Carbon; `never` → `errored` + `chain-failed-pre-autofix`). In-harness runs: max `1` retry on bad JSON (else no self-fallback, prompt or `answer: "hold"` `+1`). Under `--loop`: when `max_dollars > 0`, `round_budget_usd = min(effective_max_round_usd, remaining_share_usd)` if `effective_max_round_usd > 0` else `remaining_share_usd`; when `max_dollars == 0` and `effective_max_round_usd > 0`, `round_budget_usd = effective_max_round_usd` (omit `--max-budget-usd` only when both are `0`); no-envelope timeouts charge `round_budget_usd`; share-exhausted `error_max_budget_usd` (`max_dollars > 0 and round_budget_usd == remaining_share_usd`) returns `interrupted` (nested never touches `work.budget.json`/`work.lock`).
    - **Convergence & ripple**: Pass declined-item digest; enforce per-backend caps post- and pre-review (`continue +5` / `needs-human-follow-up` / `approve and merge anyway` via ripple if commits pushed); set `stage2_approved_sha = current_head_sha` on every active `CLEAN` exit. If `HEAD == stage1_approved_sha`, skip Stage 1 (`post_stage2_ripple_checked: false`) → Step 11. Else run bounded cold `flash` ripple checks (`p = 0`, `ripple_pass_cap = 2`, `re_entry = 0`, `re_entry_cap = 1`, `post_stage2_ripple_checked: true`; `Passive Doc Globs` edits exempt from re-entry; non-passive edits allow max `1` Stage 2 re-entry).

10. **Lead-owned tracker review submission & Responder protocol** (Governing: ADR-0039, SPEC-0009 REQ "Tracker Review Submission, Responder Protocol, and Merge"):

    **Tracker review submission (lead-only; Stage 2 MUST NOT submit reviews directly):**
    - **GitHub**: Cache viewer identity once per run via `gh api user --jq .login` (`HTTP 403` = GitHub App token) and fetch `pr.author` (`gh pr view {number} --json author`). When `viewer == pr.author.login` OR (`HTTP 403` AND (`pr.author.is_bot == true` or `pr.author.login` matches `app/*` / `*[bot]`)), submit `event=COMMENT` **directly** with first-line header `## SDD Review Verdict: APPROVE` or `## SDD Review Verdict: REQUEST_CHANGES` (never call `APPROVE`/`REQUEST_CHANGES` first — avoids HTTP 422). Otherwise submit native `APPROVE`, `COMMENT`, or `REQUEST_CHANGES` via `gh api repos/{owner}/{repo}/pulls/{number}/reviews`.
    - **Gitea**: `tea api --login {login} -X POST repos/{owner}/{repo}/pulls/{number}/reviews -d @-` with `{"event":"APPROVED"|"COMMENT"|"REQUEST_CHANGES","body":"...","comments":[...]}`; re-read `.../reviews` to confirm.
    - **GitLab**: `glab mr note create {number} -R {owner}/{repo} --file {path} --line {n} -m "..."` + summary thread, `glab mr approve {number}` for `APPROVE` or `glab mr revoke {number}` (leaving unresolved threads) for `REQUEST_CHANGES`; confirm via `glab mr note list` (`tracker-gitlab.md`).
    - **Direct hold/error labels (ALL modes — standalone, `--loop`, Post-PR Chain)**: `sdd-review` directly applies `needs-human-follow-up` on `review_outcome: "needs-human"` and `chain-failed-pre-autofix` on `review_outcome: "errored"` (when reachable; try-then-create per `shared-patterns.md` § "Try-Then-Create Label Pattern").

    **Responder protocol** (`TypeName: "self"`, `Workspace: "inherit"`, `Model: "inherit"`, targeting `{pr-worktree-path}`):
    1. Operate inside `{pr-worktree-path}` synced via Step 6a (never `git pull`). Unconditionally verify Case 2 wrong-branch attachment first, `rev-parse --show-toplevel`, clean `status --porcelain -unormal` (exit `0`), and `--path-format=absolute --git-dir` sequencer checks even when `HEAD == {remote_head_sha}`; when `HEAD != {remote_head_sha}`, verify `unpushed_count == 0` and added-path collision checks (`--diff-filter=A` via `lexists`) before `--no-overwrite-ignore` sync (**no `reset --hard` fallback**). Hold untouched as `needs-human` (preserving cumulative counters) on any failure.
    2. Read review comments, apply fixes in `{pr-worktree-path}`, run relevant tests.
    3. Commit and push via `git -C {pr-worktree-path} push origin HEAD:refs/heads/{branch-name}`. Update `{expected-head-sha}` and (in Cases 2–4) refresh per-worktree `sdd-last-synced-sha` plus `<git-common-dir>/sdd-last-synced/<sha256("refs/heads/" + branch-name)>` (last `64` SHAs).
    4. Reply to each comment (e.g., `"Fixed in abc1234"`). For waivable findings declined (false positive / conflicting req / trade-off), reply with a factual reason and return a concise stage-scoped rebuttal to the lead for the declined-item digest.
    5. **Post-push gates**: Lead re-runs `sdd-check-conflicts.py --diff -` and verifies CI (30s registration grace window if workflows exist). On red post-push CI, Responder owns up to **`2` bounded CI-fix attempts** (`gh run view --log-failed` / Gitea / GitLab trace); if still failing or pending past `CI Wait Minutes`, apply `needs-human-follow-up` and halt **that PR** with `review_outcome: "needs-human"`.

11. **Approval, head-SHA-guarded merge, Tier 1 updates, and epic closure** (Governing: SPEC-0009):
    1. Submit `APPROVE` (per Step 10 same-author/bot pre-check) after convergence with green CI. If `--no-merge` is set, report `"approved, pending manual merge"` and skip merge.
    2. **Draft / GitHub `BLOCKED` handoff**: Check `gh pr view {number} --json mergeStateStatus,mergeable,isDraft` (GitLab/Gitea: `.draft`). If `mergeStateStatus == "BLOCKED"` OR the PR is a draft (`isDraft == true` / `draft == true`), skip merge cleanly and report `"Approved — ready for human merge (draft/BLOCKED)"`.
    3. **Head-SHA-guarded merge** (`Review > Merge Strategy`, default `squash`):
       - **GitHub**: `gh pr merge {number} --squash --match-head-commit {expected-head-sha}` (or `--merge` / `--rebase`).
       - **Gitea**: Verify `.head.sha == {expected-head-sha}` immediately before `tea pulls merge --login {login} --repo {owner}/{repo} --style squash {number}` (pass `head_commit_id` where supported); confirm `.merged`.
       - **GitLab**: `glab mr merge {number} -R {owner}/{repo} --yes --auto-merge=false --squash --sha {expected-head-sha}`; confirm `.state == "merged"`.
       - **Race push on merge**: MUST NOT retry unguarded. Post a note (and `glab mr revoke {number}` on GitLab) stating prior approval was invalidated by unreviewed push `{new-sha}`, leave PR open/unmerged with `head_sha_at_iteration_end = {expected-head-sha}`, and return `review_outcome: "interrupted"`.
    4. **Split-host close keywords**: When tracker host differs from code host (`shared-patterns.md` § "PR Close Keywords" → "Split-Host"), rewrite any colliding close keyword to `Tracker: {tracker-owner}/{tracker-repo}#{issue-number}` before merge and close the linked tracker issue explicitly after confirmed merge.
    5. **Tier 1 index updates** (Governing: ADR-0026, SPEC-0019): After merge, run best-effort narrow re-syncs of `{repo}-code` and `{repo}-issues` per `qmd-helpers.md` § "Update Patterns". Append a one-line warning on failure without failing the merge.
    6. **Epic closure**: Parse PR body for `PR Conventions > Ref Keyword` (default `"Part of"`) + `#{epic-number}`; skip silently if absent. Query open child issues (GitHub search; Gitea URL-encoded `q={Ref Keyword}%20%23{epic-number}&type=issues&state=open`; GitLab `glab issue list --search "{Ref Keyword} #{epic-number}" --in description --output json --per-page 100`). If zero open child stories remain, close the epic (`gh issue close` / `tea issues close` / `glab issue close`) and post `"All child stories have been merged. Closing epic automatically."`. Log API errors without failing the merge.

12. **Cleanup and report** (Governing: SPEC-0009 REQ "Reporting"):
    - **12.1**: Terminate helper subagents via `manage_subagents` (`kill` / `kill_all`).
    - **12.2**: Run best-effort `git -C {lead-workspace} update-ref -d refs/sdd/review-base/{pr-number}` once `sdd-review` finishes with each PR. Restrict worktree and branch removal **strictly to confirmed-merged PRs (`state == "merged"`)** in non-nested runs when `Review > Auto Cleanup` is `true` — skip worktree/branch removal for nested Post-PR Chain calls (forcing effective `Review > Auto Cleanup = false` so `sdd-work` Step 12.2 retains exclusive ownership) and for **all** unmerged PRs (`--no-merge`, draft/`isDraft`, `mergeStateStatus == "BLOCKED"`, Post-Feedback-Merge hold/stop, race-push `interrupted`, `blocked-ci`, `needs-human`, `errored`, `changes-requested`, including per-PR in mixed batches). Guard removal by `<canonical-pr-worktree-path> != <canonical-lead-workspace>` (`shared-patterns.md` § "Worktree Cleanup"), preserving Case 1 and skipping branch deletion for detached worktrees (Case 4 / Case 2 `detached`).
    - **12.3**: Emit summary report (`Results`: `PR, Title, CI, Review, Merge, Status`; `Stage Metrics`: `S1 Rounds, S2 Rounds, Backend / Fallback, Ripple, Expected Denials`; `Needs Human Follow-up`; `Skipped (CI failing)`; `Epics`; `Worktrees`: `Reused | Created | Cleaned up`):
      ```
      ## Review Complete: SPEC-0003
      | PR | Title | CI | Review | Merge | Status |
      |----|-------|----|--------|-------|--------|
      | #101 | JWT Gen | Pass | Approved | Merged (squash) | Complete |
      ### Stage Metrics
      | PR | S1 | S2 | Backend / Fallback | Ripple | Expected Denials |
      |----|----|----|--------------------|--------|------------------|
      | #101 | 1 | 1 | carbon-then-claude-code (—) | skipped | 0 |
      ### Needs Human Follow-up / Skipped (CI failing) / Epics / Worktrees
      - **#103**: {reason} | **Skipped CI**: (none) | **Closed**: #50 | **Worktrees**: Reused 2, Created 1, Cleaned 0
      ```

## Error Handling

| Condition | Behavior |
|-----------|----------|
| Single PR API error / merge conflict | Log actionable details, leave PR unmerged for human, continue batch |
| Subagent spawn fails / unavailable | Degraded comment-only sequential fallback (warning, `--name-only` + excerpts, `COMMENT` only, no auto-fix/merge, `needs-human`, `bug_catcher_backend: "skipped"`) |
| No open PRs / no PR-capable tracker | Suggest `sdd-work` / error requiring GitHub, GitLab, or Gitea |
| Responder cannot resolve / push fails | Reply with reason, preserve worktree, apply `needs-human-follow-up`, halt PR as `needs-human` |
| Worktree guard / sync / fork failure | Step 6a: never `git pull`, `reset --hard`, or `worktree add --force`; preserve untouched, label `needs-human-follow-up`, halt PR as `needs-human` |
| Stage 2 integrity / drift / cleanup fail | Discard verdict (no reset/clean/ref move on drift or Case 1); label `needs-human-follow-up`, return `needs-human` + cost deltas |
| Stage 2 denials / `claude` errors / budgets | Per Step 9a & `references/review-bug-catcher.md` (expected hits kept; share-exhausted `error_max_budget_usd` → `interrupted`; `never` → `errored` + `chain-failed-pre-autofix`) |
| Entry CI fail / timeout | Halt PR with `blocked-ci` (zeroed counters, `bug_catcher_backend: "skipped"`) |
| Post-push CI red after 2 attempts | Apply `needs-human-follow-up`, halt PR as `review_outcome: "needs-human"` |
| Conflict markers (`exit 1`) / bad diff (`exit 2`) | `exit 1`: `REQUEST_CHANGES` (Step 10) + `changes-requested`; `exit 2`: `chain-failed-pre-autofix` + `errored` |
| Same-author / bot PR | `event=COMMENT` directly with `## SDD Review Verdict:` header (Step 10) |
| `mergeStateStatus: BLOCKED` | Skip `gh pr merge`, report `"Approved — ready for human merge (branch protection: BLOCKED)"` |
| Race push on guarded merge | No unguarded retry; note/revoke, keep `head_sha_at_iteration_end = {expected-head-sha}`, return `interrupted` |
| `qmd` unreachable / timeout | Hard-stop per ADR-0024 (`errored`, apply `chain-failed-pre-autofix` when reachable) |
| Epic closure API error / no epic ref | Warn without failing merge / skip silently |

## Rules

- Read `spec.md`/`design.md` before Stage 1; read config via `shared-patterns.md` § "Config Resolution" (consumer-only; never `.claude-plugin-design.json`).
- Resolve `{constitution}` once in Step 0a and pass strictly to Stage 1 (ADR-0037). Misapplied/nonexistent/retired citations and unanswered `## Always ask the owner` decisions are blocking; absent citations are notes only.
- Run conflict-marker gate (Step 3a) first and after every Responder push; run entry CI gate (Step 3b) before Step 6a and Stage 1; never merge with failing CI.
- Form `min(PR count, Max Pairs)` adaptive pairs round-robin; keep Stage 1 and Stage 2 in separate cold-context subagents/processes (never inline in `sdd-work`, including `N == 1`). Under `--loop`, only the top-level loop lead writes `budget.json` / `.sdd/loop/*.lock` and reserves `available_dollars / launching_pairs` across idle slots concurrently receiving a new share.
- Stage 1 (`Review > Ritual Model`, default `"flash"`) targets absolute `{pr-worktree-path}`, runs spec/ADR, `qmd` (`{repo}-adrs`, `{repo}-issues`, `minScore: 0.4`, ADR-0024 hard-stop), constitution, and cross-artifact ripple checks, iterates `1..Max Rounds` with stage-scoped declined-item digest (non-waivable checks excluded), checks `--loop` ceilings before each round (`interrupted`), and gates Stage 2 via `stage1_approved_sha`.
- Stage 2 (Step 9a, `references/review-bug-catcher.md`): default `carbon-then-claude-code` (`{plugin-root}/scripts/sdd-bug-catcher.py run` for Phase 2b), non-destructive 3-SHA + clean checks, expected `--disallowedTools` hits kept, bounded `flash` ripple checks, and preserve unresolved/failed worktrees even when `Auto Cleanup = true`.
- Lead owns all tracker submissions (GitHub same-author/bot `event=COMMENT` header, Gitea, GitLab) and applies `needs-human-follow-up` / `chain-failed-pre-autofix` directly in all modes. Responders (`Model: "inherit"`) obey Step 6a guards (no `git pull`, no `reset --hard`, push `HEAD:refs/heads/{branch-name}`, refresh last-synced SHAs in Cases 2–4, max 2 post-push CI-fix attempts).
- Merge only converged PRs with green CI (unless `--no-merge`), using `mergeStateStatus` check and head-SHA-guarded merge (`--match-head-commit` / `--sha` / `.head.sha`); race push returns `interrupted`. After merge, run best-effort Tier 1 `{repo}-code`/`{repo}-issues` updates and auto-close parent epic if all stories are closed.
- `--dry-run` has zero side effects. Never invoke `swarm` unless `/swarm` was requested. On subagent spawn failure, enter degraded comment-only sequential fallback (`needs-human`, `bug_catcher_backend: "skipped"`).

## Loop Mode (autonomous)

<!-- Governing: ADR-0028 (/loop Autonomous Mode for sdd-work and sdd-review), ADR-0010 (Parallel PR Review and Response Skill), ADR-0039 (Two-Stage PR Review Ritual and Bug Catcher), SPEC-0020 REQ "Bounded Review Pipeline Preservation per Loop Iteration" -->

On-demand autonomous loop support paired with Antigravity's `schedule` tool (multi-PR or single-PR `--pr <N>` watch mode), preserving ADR-0039's bounded two-stage review pipeline per PR per loop tick.

- **When `--loop`, `--resume`, `--status`, or `--cancel` is passed**: Read `{plugin-root}/references/loop-mode-review.md` (along with `loop-primitives.md` and `loop-telemetry.md`) before executing.
- **Without those flags**: Do **not** load `loop-mode-review.md`, `loop-primitives.md`, or `loop-telemetry.md`, and create no `.sdd/loop/` lock, budget, or history files.
