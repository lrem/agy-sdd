---
name: sdd-review
description: Review and merge pull requests produced by sdd-work using reviewer-responder subagent pairs, including adversarial pre-merge PR review and autonomous --loop PR watching until merge. Use when the user asks to review PRs, run an adversarial or spec-aware review before merging, merge reviewed PRs from a spec or branch batch, watch a PR autonomously until it merges, or resume a PR review loop. Do NOT use when the request is still implementing code or opening a PR, or for meta questions about how sdd-review, adversarial review, or its flags work.
---

<!-- Governing: ADR-0017, SPEC-0015 REQ "Conflict-Marker CI Gate" -->
<!-- Governing: ADR-0015 (Markdown-Native Configuration), SPEC-0014 REQ "Config Resolution Pattern" -->
<!-- Governing: ADR-0039 (Two-Stage PR Review), SPEC-0009 -->

# Review and Merge PRs

> **Antigravity Runtime.** Resolve `{plugin-root}` as two directories up from this `SKILL.md` (`{plugin-root}/skills/sdd-review/SKILL.md`). Tool conventions, project memory resolution (`AGENTS.md`, `GEMINI.md`, then `CLAUDE.md`), and subagent/worktree rules live in `{plugin-root}/references/antigravity-runtime.md`. Citations of the form `shared-patterns.md § "Section"` refer to a single `##` heading in `{plugin-root}/references/shared-patterns.md` — read only that section, not the entire file. Extract targets and flags directly from the user's request.

You are reviewing PRs produced by `sdd-work` using reviewer-responder subagent pairs. Each pair processes PRs through exactly one review-response round: the reviewer checks the diff against spec acceptance criteria, the responder addresses feedback, and the reviewer re-evaluates. Approved PRs are merged; unresolved PRs are left with comments for human follow-up. See ADR-0010 and SPEC-0009.

<!-- Governing: ADR-0028 (/loop Autonomous Mode), SPEC-0020 REQ "Lockfile Schema and Acquisition", SPEC-0020 REQ "Budget Schema and Persistence", SPEC-0020 REQ "Telemetry Schema", SPEC-0020 REQ "Resume Contract", SPEC-0020 REQ "Resume Contract Reconciliation" -->

> **Loop Mode (opt-in).** Load `{plugin-root}/references/loop-mode-review.md` (plus `loop-primitives.md` and `loop-telemetry.md`) **only** when `--loop`, `--resume`, `--status`, or `--cancel` is passed. Without those flags, do not load them and create no `.sdd/loop/` artifacts.

## Process

<!-- Governing: ADR-0016 (Workspace Mode), SPEC-0014 REQ "Artifact Path Resolution" -->

0. **Resolve artifact paths**: Follow the **Artifact Path Resolution** pattern from `{plugin-root}/references/shared-patterns.md` § "Artifact Path Resolution" to determine the spec directory. If the user's request contains `--module <name>`, resolve paths relative to that module. The resolved spec directory is `{spec-dir}`.

   <!-- Governing: ADR-0037 (SDD Constitution), ADR-0015 (Markdown-Native Configuration) -->

   0a. **Resolve the project constitution**: Follow `{plugin-root}/references/shared-patterns.md` § "Constitution Resolution" once for the run; resolved rules become `{constitution}` and are passed **strictly to Stage 1** (never Stage 2, keeping Stage 2 SDD-free). Stage 1 verifies citations; it never applies rules to decide a PR. No constitution means every constitution step below is skipped silently, with no prompt and no mention in the review (Governing: ADR-0037).

1. **Parse arguments**: Extract targets and flags from the user's request.

   **Target resolution:**
   - If a SPEC number is provided (e.g., `SPEC-0003`), find all open PRs whose branch names match the spec's issue branch patterns or whose bodies reference the spec number.
   - If PR numbers are provided (e.g., `101 102 105`), fetch exactly those PRs.
   - If no target is provided (ignoring flags), list available specs via `run_command` (`find {spec-dir} -mindepth 2 -maxdepth 2 -name spec.md`), read the title from each with `read_file`, and use `ask_question` to ask which spec's PRs to review.

   **Flag parsing:**
   - `--pairs N`: Number of reviewer-responder pairs. Default: `2` (or `Review > Max Pairs`).
   - `--backend {claude-code|carbon|inherit}`: Stage 2 Adversarial Bug Catcher backend. Default: `claude-code` (or `Review > Bug Catcher Backend`).
   - `--max-rounds N`: Per-stage round cap before prompting the user. Default: `10` (or `Review > Max Rounds`).
   - `--bug-catcher-timeout N`: Per-invocation wall-clock timeout in minutes for `claude -p`. Default: `15` (or `Review > Bug Catcher Timeout Minutes`).
   - `--ci-wait-minutes N`: Bounded wait ceiling for pending CI checks before returning `blocked-ci`. Default: `10` (or `Review > CI Wait Minutes`).
   - `--no-merge`: Approve PRs but do not merge them. Default: off.
   - `--dry-run`: Preview which PRs would be reviewed without taking any action. Default: off.
   - `--module <name>`: Resolve artifact paths relative to the named module. Default: none.

2. **Detect tracker**: Follow the "Tracker Detection" flow in `{plugin-root}/references/shared-patterns.md` § "Tracker Detection", but only GitHub, GitLab, and Gitea are supported (PR/MR capability required). If the saved tracker is Beads, Jira, or Linear, inform the user that `sdd-review` requires a tracker with PR support.

   Use connected Antigravity MCP tools for the tracker if available; otherwise use the tracker CLI (`gh`, `glab`, or `tea`) via `run_command`.

3. **Discover target PRs**: Search the tracker for open PRs matching the target via `run_command` (or connected MCP tools).
   - **GitHub**: `gh pr list --search "SPEC-XXXX" --json number,title,headRefName,headRefOid,isCrossRepository,body,url --limit 50` or `gh pr view {number} --json number,title,headRefName,headRefOid,isCrossRepository,body,url` for explicit PR numbers.
   - **Gitea**: `tea api --login {login} 'repos/{owner}/{repo}/issues?q=SPEC-XXXX&type=pulls&state=open'` (per `{plugin-root}/references/tracker-gitea.md`). For each PR (search or explicit), also fetch `repos/{owner}/{repo}/pulls/{number}` for `.head.sha`, `.head.ref`, and fork check (`.head.repo.id != .base.repo.id`).
   - **GitLab**: `glab mr list -R {owner}/{repo} --search "SPEC-XXXX" --output json --per-page 100`, or `glab mr view {number} -R {owner}/{repo} --output json` for explicit MR numbers (per `{plugin-root}/references/tracker-gitlab.md`); inspect `.diff_refs.head_sha` (or `.sha`), `.source_branch`, and fork check (`.source_project_id != .target_project_id`).

   Read Step 5 config (`#### Review` and `#### Worktrees`) before running Steps 3a–3b so `CI Wait Minutes` and `Worktrees > Base Dir` are available. If no open PRs are found, inform the user and suggest running `sdd-work` to create PRs from planned issues.

3a. **Conflict-marker CI gate** (Governing: ADR-0017, SPEC-0015 REQ "Conflict-Marker CI Gate"):

   Before any review logic runs, scan ALL files in every target PR diff for unresolved merge conflict markers. This is a zero-tolerance gate — any file type, any conflict marker means instant rejection.

   **For each target PR:**

   1. Fetch the full diff via `run_command`:
      - **GitHub**: `gh pr diff {number}`
      - **Gitea**: `tea api --login {login} repos/{owner}/{repo}/pulls/{number}.diff`
      - **GitLab**: `glab mr diff {number} -R {owner}/{repo} --raw`

   2. Scan every line of the diff deterministically with `python3 {plugin-root}/scripts/sdd-check-conflicts.py --diff -` (e.g., `gh pr diff {number} | python3 {plugin-root}/scripts/sdd-check-conflicts.py --diff -`; exit `0` = clean, `1` = conflict markers found, rendering the Markdown file/line table, `2` = error/no diff). Do not improvise inline Python one-liners. The script flags any line beginning with `<<<<<<<` or `>>>>>>>`, and flags `=======` **only when it appears between a `<<<<<<<` line and a `>>>>>>>` line in the same file** — standalone seven-equals lines (e.g., Markdown setext H1 underlines) are never flagged.

   3. **Exit `1` (conflict markers found):** Collect offending paths/lines. Under `--dry-run`, record `"Conflict markers"` for Step 6 without posting. Otherwise submit `REQUEST_CHANGES` immediately (on GitHub, resolve viewer identity once via `gh api user --jq .login` — `HTTP 403` means a GitHub App token — and fetch `pr.author` via `gh pr view {number} --json author`; treat as **same-author / bot** when `viewer == pr.author.login` OR (`HTTP 403` AND (`pr.author.is_bot == true` or `pr.author.login` matches `app/*` / `*[bot]`)), sending `event=COMMENT` **directly** with `## SDD Review Verdict: REQUEST_CHANGES` on line 1 to avoid HTTP 422):
      - **GitHub (other)**: `gh api repos/{owner}/{repo}/pulls/{number}/reviews -f event=REQUEST_CHANGES -f body="..."`
      - **GitHub (same-author/bot)**: `gh api repos/{owner}/{repo}/pulls/{number}/reviews -f event=COMMENT -f body="..."` (first line `## SDD Review Verdict: REQUEST_CHANGES`)
      - **Gitea**: `tea pulls reject --login {login} --repo {owner}/{repo} {number} "..."` (or `POST .../pulls/{number}/reviews` with `event:"REQUEST_CHANGES"`)
      - **GitLab**: `glab mr note create {number} -R {owner}/{repo} -m "..."`, plus `glab mr revoke {number}` if approved earlier (see `tracker-gitlab.md`).
      - Body: `## Conflict Markers Detected`, table `| File | Line(s) |` listing `{file-path}` and `{line-numbers}`, and `"Please resolve all conflicts and push again."`
      - Skip Stage 1, Stage 2, and Responder; record `review_outcome: "changes-requested"` (`ritual_rounds: 0`, `bug_catcher_rounds: 0`, `bug_catcher_backend: "skipped"`, `post_stage2_ripple_checked: false`) and report `"Rejected: conflict markers"`.

   4. **Exit `2` (empty/malformed diff stream):** Report a diff-fetch/input error — **never** treat exit `2` as clean. Under `--dry-run`, note `"Error (diff)"` for Step 6. Otherwise apply `chain-failed-pre-autofix` (ADR-0030, amended by ADR-0039; when reachable; try-then-create per `shared-patterns.md` § "Try-Then-Create Label Pattern"), skip Stage 1/2/Responder, halt review for **that PR** with `review_outcome: "errored"` (zeroed counters, `bug_catcher_backend: "skipped"`, `post_stage2_ripple_checked: false`), and continue remaining PRs in the batch.

   5. **Post-Responder-push rescan:** Re-run `sdd-check-conflicts.py --diff -` after **every Responder push** before the next Stage 1/2/ripple round or merge (within the 2-attempt post-push fix cap; markers block approval/merge).

   6. **Exit `0` (clean):** Proceed to step 3b.

3b. **Entry CI gate** (lead-owned; Governing: ADR-0039, SPEC-0009): Runs before Step 6a and Stage 1, using `Review > CI Wait Minutes` loaded in Step 5 (default `10`, `--ci-wait-minutes N`).

   - **Check**: GitHub `gh pr view {number} --json statusCheckRollup` (note `gh pr checks` exits `1` on `"no checks reported"`, same as failure); Gitea `repos/{owner}/{repo}/commits/{sha}/status` (using `.head.sha` from Step 3); GitLab `glab mr view {number} -R {owner}/{repo} --output json` (`.head_pipeline`).
   - **Under `--dry-run`**: Read current CI status non-blockingly for Step 6 without polling/waiting/halting early; skip Steps 3c, 4, and 4a and exit at Step 6.
   - **Empty checks list (check BEFORE pass/pending/fail)**: GitHub `statusCheckRollup` length `== 0`; Gitea `.total_count == 0` or `(.statuses | length) == 0` (before `.state`, which defaults to `"pending"`); GitLab `.head_pipeline == null`. Check for CI workflows (`.github/workflows/*.{yml,yaml}`, `.gitlab-ci.yml`, `.gitea/workflows/*.{yml,yaml}`) in **both** `{lead-workspace}` **and** file paths in the Step 3a PR diff, or required branch-protection checks. If **none** exist, treat as passing immediately. If they **do** exist, poll ~every `5s` up to a **30-second check-registration grace window** (within `CI Wait Minutes`); zero registered checks after 30s counts as non-triggered/passing.
   - **Pending/queued/in-progress**: Wait up to `CI Wait Minutes` (no unbounded sleep).
   - **Failing on entry OR still pending after `CI Wait Minutes`**: Stop without spawning Stage 1/2/Responder; record `review_outcome: "blocked-ci"` (`ritual_rounds: 0`, `bug_catcher_rounds: 0`, `bug_catcher_backend: "skipped"`, `post_stage2_ripple_checked: false`), halt review for **that PR**, and continue remaining PRs in the batch.
   - **Passing** (or non-triggered after grace window): Proceed to step 3c.

3c. **Tier 4 issues sync** (v5.0.0+; skipped under `--dry-run`):

   <!-- Governing: ADR-0026 (Tiered Index Freshness), SPEC-0019 REQ "Tier 4 Always-Sync Issues for Sprint Skills" -->

   Before computing the topological merge order and before reviewers query for missing ADR/issue references (Step 4a), sync the `{repo}-issues` qmd collection from the tracker. Subject to the 5-min dedup window per `{plugin-root}/references/tracker-sync.md` § "Cursor Management".

   1. Check freshness with `python3 {plugin-root}/scripts/sdd-tracker-sync.py --check-freshness` (reads `{sdd-root}/.sdd/issues/_meta.json`; exit `0` = fresh within 5 min, skip silently).
   2. Otherwise, pipe tracker JSON into `python3 {plugin-root}/scripts/sdd-tracker-sync.py --tracker {tracker} --input -` per `{plugin-root}/references/tracker-sync.md`. Print: "Syncing N issues from {tracker}…".
   3. On sync failure, surface a one-line warning per `tracker-sync.md` § "Failure Modes and Degradation" and proceed with live tracker queries (the pre-v5 path) for this run. Do NOT block; PR review is the user's primary intent.

4. **Load architecture context** (Governing: SPEC-0009 REQ "Architecture Context Loading"; skipped under `--dry-run`):
   - If a spec identifier is provided or can be inferred from PR metadata (e.g., PR body contains "SPEC-XXXX"), read `spec.md`, `design.md`, and any referenced ADRs from the resolved spec directory with `read_file`. Validate spec pairing per `{plugin-root}/references/shared-patterns.md` § "Spec Pairing Validation".
   - If no governing spec can be inferred (e.g., PRs specified by number with no spec reference), proceed with general code review only and note in the report that spec compliance could not be verified.
   - This context will be sent to all reviewer subagents.

4a. **qmd-aware missing-reference retrieval** (v5.0.0+; skipped under `--dry-run`):

   <!-- Governing: ADR-0024 (qmd as hard dependency), SPEC-0019 REQ "qmd-Smart Sprint Skills" -->

   Reviewers MUST search `{repo}-adrs` and `{repo}-issues` to identify ADRs the PR should reference and prior issues the PR touches. The point: a PR that modifies authentication code should reference the auth ADR (ADR-0011 in the SPEC-0019 example). Without a qmd assist, this requires the reviewer to remember the entire ADR/issue corpus. With qmd, the reviewer surfaces missing references as findings.

   For each PR being reviewed:

   1. Construct a hybrid query per `{plugin-root}/references/qmd-helpers.md` § "Hybrid Retrieval" derived from the PR's diff:
      - `lex`: keywords from the PR title + file path basenames + named symbols touched
      - `vec`: a one-sentence summary of what the PR changes
      - `intent: "sdd-review — find ADRs and prior issues this PR should reference"`
      - `collections: ["{repo}-adrs", "{repo}-issues"]`
      - `limit: 8`, `minScore: 0.4`

   2. For each match above the threshold:
      - **ADR match**: Check whether the PR body or any modified file's governing comment block already references the matched ADR. If NOT, raise as a finding ("Should this PR reference ADR-{XXXX} ({title})?") with the relevant ADR section that suggests the connection.
      - **Issue match**: Check whether the PR body already references the matched issue (via `Closes #N`, `Fixes #N`, `Part of #N`, or `Related: #N`). If NOT, surface as informational note rather than a blocking finding ("PR appears related to open issue #{N} ({title}) — consider linking").

   3. Inject the missing-reference findings into the reviewer's review (alongside the spec-acceptance-criteria findings already in Step 9). Each finding cites the qmd retrieval evidence (matched ADR/issue ID + score) so the reviewer's responder can evaluate whether the connection is real.

   4. On qmd unreachable / timeout per `qmd-helpers.md` § "Error Handling", surface the error and stop. Per ADR-0024, no fallback in v5.

5. **Read review config from project memory file** (consumer-only; Governing: SPEC-0009 REQ "Configuration Resolution"): Follow `{plugin-root}/references/shared-patterns.md` § "Config Resolution" against the active project memory file (`AGENTS.md`, then `GEMINI.md`, then `CLAUDE.md`) and read `### SDD Configuration` → `#### Review`. **Never** write to the project memory file and **never** read `.claude-plugin-design.json`.

   | Key | Default | Values / CLI Override |
   |-----|---------|-----------------------|
   | `Max Pairs` | `2` | Max concurrent pairs (`--pairs N`) |
   | `Merge Strategy` | `squash` | `squash`, `merge`, or `rebase` |
   | `Auto Cleanup` | `false` | Auto-remove merged worktrees and branch refs when `true` |
   | `Ritual Model` | `flash` | Antigravity subagent tier for Stage 1 SDD Ritual Reviewer |
   | `Bug Catcher Backend` | `claude-code` | `claude-code`, `carbon`, or `inherit` (`--backend`) |
   | `Bug Catcher Model` | `opus` | Model passed to `claude -p --model` |
   | `Bug Catcher Effort` | `high` | Effort passed to `claude -p --effort` |
   | `Bug Catcher Fallback` | `ask-on-error` | `ask-on-error`, `always`, or `never` (`errored`) |
   | `Bug Catcher Timeout Minutes` | `15` | Per-invocation `claude -p` timeout (`--bug-catcher-timeout N`) |
   | `CI Wait Minutes` | `10` | Pending CI wait ceiling (`--ci-wait-minutes N`) |
   | `Passive Doc Globs` | `docs/**, README.md, CHANGELOG.md, LICENSE*` | Passive-doc allowlist exempt from Stage 2 re-run after ripple fix |
   | `Max Rounds` | `10` | Per-stage round cap before prompting (`--max-rounds N`) |

   `--no-merge` overrides merge behavior to approve without merging.

6. **Dry-run gate**: If `--dry-run` is set, output a preview table (columns `#, PR, Title, Branch, CI, Pair`, assigned round-robin) and **exit before Step 6a worktree resolution** — creating no worktrees, spawning zero subagents and zero `claude -p` processes, submitting no reviews, and merging nothing:

   ```
   ## Dry Run: sdd-review SPEC-0003

   Would review {N} PRs using {pair-count} reviewer-responder pairs.

   | # | PR | Title | Branch | CI | Pair |
   |---|-----|-------|--------|-----|------|
   | 1 | #101 | JWT Token Generation | feature/42-jwt-token-generation | Pass | Pair 1 |
   | 2 | #102 | Token Validation | feature/43-token-validation | Pass | Pair 2 |
   | 3 | #103 | Token Refresh | feature/44-token-refresh | Fail | Skipped |

   No reviews submitted. No merges performed.
   ```

6a. **Pre-Stage-1 worktree resolution (`{pr-worktree-path}`)** (after Step 6; Governing: ADR-0039, SPEC-0009):

    First reject cross-repository forks (`isCrossRepository == true` on GitHub, `.head.repo.id != .base.repo.id` on Gitea, `.source_project_id != .target_project_id` on GitLab) before fetching: apply `needs-human-follow-up`, halt **that PR** (`review_outcome: "needs-human"`, zeroed counters, `bug_catcher_backend: "skipped"`, `post_stage2_ripple_checked: false`) noting fork PRs are unsupported on `origin`, and continue remaining PRs.

    Run `git -C {lead-workspace} fetch origin +refs/heads/{branch-name}:refs/remotes/origin/{branch-name}` (`+` allows force-pushes) and `remote_head_sha=$(git -C {lead-workspace} rev-parse refs/remotes/origin/{branch-name})`. On fetch failure or `remote_head_sha` mismatch vs Step 3's PR head SHA (`headRefOid` / `.head.sha` / `.diff_refs.head_sha`), touch no worktree/ref, apply `needs-human-follow-up`, halt **that PR** (`review_outcome: "needs-human"`, zeroed counters) citing the failure or expected vs fetched SHA, and continue.

    Set `target_path = {lead-workspace}/{Worktrees > Base Dir}/{branch-name}` (default `.sdd/worktrees/`) and inspect `git -C {lead-workspace} worktree list --porcelain` (never run global `git worktree prune`): if `{target_path}` is `prunable` (not `locked`) and `[ ! -e "{target_path}" ]`, run `git -C {lead-workspace} worktree remove --force {target_path}`; if unregistered yet `[ -e "{target_path}" ]` exists, preserve it, apply `needs-human-follow-up`, halt **that PR** (`review_outcome: "needs-human"`), and continue.

    - **Case 1 (`{lead-workspace}` on `refs/heads/{branch-name}`, e.g. `sdd-work` `N == 1` in-place)**: Guard `git -C {lead-workspace} status --porcelain` empty AND `git -C {lead-workspace} rev-list --count refs/remotes/origin/{branch-name}..HEAD == 0`. Sync to `{remote_head_sha}` (`merge --ff-only` / `reset --hard`); never call `git worktree add`; `{pr-worktree-path} = {lead-workspace}`.
    - **Case 2 (`target_path` registered, attached or `detached`)**: Guard `git -C {target_path} status --porcelain` empty AND `git -C {target_path} rev-list --count refs/remotes/origin/{branch-name}..HEAD == 0`. Attached to `refs/heads/{branch-name}`: `git -C {target_path} reset --hard {remote_head_sha}`; attached to a **different** branch: preserve untouched and halt **that PR** (`needs-human-follow-up`, `review_outcome: "needs-human"`); `detached`: `git -C {target_path} checkout --detach {remote_head_sha}`. Never re-run `git worktree add`; `{pr-worktree-path} = {target_path}`.
    - **Case 3 (branch not checked out anywhere, `target_path` absent)**: If local ref exists (`git -C {lead-workspace} show-ref --verify --quiet refs/heads/{branch-name}`), guard `git -C {lead-workspace} rev-list --count refs/remotes/origin/{branch-name}..refs/heads/{branch-name} == 0`. Run `git -C {lead-workspace} worktree add -B {branch-name} {target_path} {remote_head_sha}`.
    - **Case 4 (`refs/heads/{branch-name}` checked out in any other worktree `W != {lead-workspace}` and `W != {target_path}`, `target_path` absent)**: Guard `git -C {lead-workspace} rev-list --count refs/remotes/origin/{branch-name}..refs/heads/{branch-name} == 0`. Run `git -C {lead-workspace} worktree add --detach {target_path} {remote_head_sha}` (Responder pushes `HEAD:refs/heads/{branch-name}`).

    **Guard failure (all 4 cases):** If dirty or `rev-list --count != 0`, **never** run `merge --ff-only`, `reset --hard`, `checkout --detach`, `git worktree add -B`, or `clean`. Preserve untouched, report path and dirty files or unpushed count/SHAs, apply `needs-human-follow-up` when reachable, halt **that PR** (`review_outcome: "needs-human"`, zeroed counters, `bug_catcher_backend: "skipped"`, `post_stage2_ripple_checked: false`), and continue remaining PRs.

7. **Spawn reviewer-responder pairs** (Governing: SPEC-0009 REQ "Team Formation"):

   **Adaptive pair count**: If the number of PRs is less than the configured pair count, reduce to `min(PR count, configured pairs)` to avoid idle subagents. If only 1 PR, use 1 pair.

   Use `invoke_subagent` (and `send_message` to coordinate handoffs between reviewer and responder by `conversationId`), or `run_workflow` when orchestrating a large batch of independent PRs. Select `Model` per `{plugin-root}/references/antigravity-runtime.md` § "Subagent Model Selection":
   - N **reviewer** subagents (`Workspace: "inherit"` — read-only diff inspection and review submission) — default `Model: "flash"` for Stage 1 conflict-marker checks and `size/S`–`size/M` PRs; `Model: "inherit"` for `size/L+` or contested architectural findings
   - N **responder** subagents (`Workspace: "share"` or `"branch"`, or operating in `.sdd/worktrees/{branch-name}`) — `Model: "inherit"` for code fixes
   - Do **not** invoke `swarm` unless the user explicitly requested `/swarm`.
   - Manage lifecycle and status with `manage_subagents` (`list` / `kill`). Track pair progress in the lead session with `update_steps` / `update_focus`.

   If spawning subagents fails or is unavailable, fall back to single-agent sequential mode: for each PR, review the diff against acceptance criteria, then address any issues directly (acting as both reviewer and responder). In sequential mode, skip the separate response round — if issues are found, leave review comments for human follow-up instead of auto-fixing.

   **Context hygiene in sequential mode** (per `{plugin-root}/references/antigravity-runtime.md` § "Subagent & Sequential Fallback Hygiene"): everything read in the lead session is resent on every later turn, so inline diff-reading is the dominant token cost of a multi-PR session. When subagents are available, delegate each PR's diff-read-and-verify step to a subagent that returns only a verdict + compact summary — never the raw diff. Without subagents, default to `gh pr diff {N} --name-only` plus targeted per-file excerpts, escalating to a full inline diff only when the targeted read is genuinely insufficient. After each PR, carry forward only the verdict and a few-line summary.

8. **Distribute PRs** (Governing: SPEC-0009 REQ "PR Distribution"):

   Assign PRs to pairs using round-robin:
   - PR 1 → Pair 1, PR 2 → Pair 2, PR 3 → Pair 1, PR 4 → Pair 2, ...

   Record the distribution and per-PR status with `update_steps` / `update_focus`, and pass each assigned batch to its pair's reviewer subagent via `invoke_subagent` / `send_message`.

9. **Phase 1 — Review** (Governing: SPEC-0009 REQ "Review Protocol"):

   Each reviewer receives their assigned PRs and processes them sequentially:

   **Reviewer steps** (Entry CI is already gated by Step 3b before Stage 1):
   1. Fetch the PR diff using the tracker's API or CLI via `run_command`.
   2. Read the linked issue body to extract acceptance criteria.
   3. Check the diff against:
      - Spec acceptance criteria (from the issue body's `## Requirements` or `## Acceptance Criteria` section)
      - Governing ADR compliance
      - General code quality (tests, regressions, clean diffs)
      - Owner rule citations, when `{constitution}` exists and the PR body carries a `### Owner Rules Applied` section (step 3a)

   3a. **Verify cited owner rules** (Governing: ADR-0037).

       For each `Owner rule applied: Rule N — {title}` line in the PR body, read Rule N in `{constitution}` and check the citation against what the diff actually does:

       | Condition | Finding |
       |-----------|---------|
       | The diff does the opposite of, or something the rule was not about, what the decision says | `Owner rule misapplied: Rule N ({title}) — {what the diff did instead}` — **blocking** |
       | Rule N does not exist in the constitution | `Owner rule misapplied: Rule N is cited but no such rule exists in {constitution-path}` — **blocking** |
       | Rule N is marked `retired` | `Owner rule misapplied: Rule N is retired` (plus "retired by Rule M" when the file states a replacement) — **blocking** |
       | The rule carries a `Governs` pointer whose ADR or spec requirement the diff contradicts | Add the misapplication finding and cite that ADR or requirement alongside it, so the author can argue with the source and not only the number |
       | The change clearly needed a rule and did not cite it | Non-blocking note: "Consider citing Rule N — this looks like the decision it records." Never a blocker: no citation is not evidence of a wrong decision |

       Where the diff makes a decision that appears under the constitution's `## Always ask the owner` and no owner answered it in the thread, raise a **blocking** finding: `Standing rule says ask: {bullet}`. The list exists precisely so that no rule citation can talk past it.

       A blocking owner-rule finding is submitted as `REQUEST_CHANGES` with the rule number, the decision text quoted, and the file/line evidence, like any other blocking finding; it is not a comment on the side.
   4. Submit a review via the tracker's review API:
      - **GitHub**: Compare the cached viewer identity (`gh api user --jq .login`, fetched once per run; `HTTP 403` indicates a GitHub App installation token) against `pr.author` (`gh pr view {number} --json author`) **before** submitting. When `viewer == pr.author.login` OR (`gh api user` returned `HTTP 403` AND (`pr.author.is_bot == true` or `pr.author.login` matches `app/*` / `*[bot]`)), submit `event=COMMENT` **directly** with a standardized first-line verdict header (`## SDD Review Verdict: APPROVE` or `## SDD Review Verdict: REQUEST_CHANGES`) — never call `event=APPROVE` or `event=REQUEST_CHANGES` first (avoids HTTP 422). Otherwise submit native `APPROVE`, `COMMENT`, or `REQUEST_CHANGES` via `gh api repos/{owner}/{repo}/pulls/{number}/reviews` (line-level comments where applicable; same header optional for consistency).
      - **Gitea**: `tea api --login {login} -X POST repos/{owner}/{repo}/pulls/{number}/reviews -d @-` with `{"event":"APPROVED"|"COMMENT"|"REQUEST_CHANGES","body":"...","comments":[...]}` on stdin; re-read `.../reviews` to confirm it posted.
      - **GitLab**: line comments with `glab mr note create {number} -R {owner}/{repo} --file {path} --line {n} -m "..."`, a summary thread with `glab mr note create {number} -m "..."`, then `glab mr approve {number}` for `APPROVE`, or for `REQUEST_CHANGES` leave the findings as unresolved threads (and `glab mr revoke {number}` any earlier approval). Re-read `glab mr note list {number} --output json` to confirm they posted (see `{plugin-root}/references/tracker-gitlab.md`).
   5. If the PR is clean (no issues found), submit `APPROVE` (or `event=COMMENT` with `## SDD Review Verdict: APPROVE` when same-author / bot per Step 9.4) and skip the response round for that PR.
   6. Report outcome to lead via `send_message`.

   **Review quality rules:**
   - Reviews MUST reference specific spec acceptance criteria or ADR decisions when identifying issues.
   - Reviews MUST NOT raise stylistic concerns that are not spec-relevant.
   - Line-level comments SHOULD be used for specific code issues.

10. **Phase 2 — Response** (Governing: SPEC-0009 REQ "Response Protocol"):

    For PRs that received `REQUEST_CHANGES`, the lead routes the review findings to the pair's responder subagent via `send_message`:

    **Responder steps:**
    1. **Reuse `{pr-worktree-path}`**: Operate inside `{pr-worktree-path}` resolved by Step 6a (never run `git pull`; if creating or syncing a worktree, follow Step 6a's fetch, SHA, and dirty/unpushed guards).
    2. Read each review comment from the tracker API.
    3. Make the requested code changes in `{pr-worktree-path}` using `read_file`, `edit_file`, and `write_file`.
    4. Commit with a descriptive message and push via `git -C {pr-worktree-path} push origin HEAD:refs/heads/{branch-name}` (safe for bare-SHA / detached worktrees with no upstream branch).
    5. Reply to each review comment indicating how it was addressed (e.g., "Fixed in commit abc1234") using the tracker's comment reply API.
    6. If a comment cannot be resolved (conflicting requirements, unclear feedback), reply explaining why and report to the lead via `send_message`.
    7. Report outcome to lead via `send_message`.

11. **Phase 3 — Re-evaluation and Merge** (Governing: SPEC-0009 REQ "Re-evaluation and Merge"):

    After the responder pushes fixes, the lead notifies the pair's reviewer subagent via `send_message` to re-evaluate:

    1. Fetch the updated PR diff.
    2. **Re-check CI status**: Verify all status checks are green after the responder's push. If checks are failing, report as blocked (do not approve or merge).
    3. If all issues are addressed and CI is green, submit `APPROVE` (using the same viewer-vs-author / bot pre-check as Step 9.4 — `event=COMMENT` directly with `## SDD Review Verdict: APPROVE` on same-author / bot PRs, never calling `APPROVE` first).
    4. If unresolved issues remain or CI is failing, leave a summary comment listing what remains (include `## SDD Review Verdict: REQUEST_CHANGES` on same-author PRs) and report to the lead that the PR requires human follow-up.
    5. If approved and `--no-merge` is NOT set:
       - **GitHub pre-check**: Before calling `gh pr merge`, inspect `gh pr view {number} --json mergeStateStatus,mergeable`. If `mergeStateStatus == "BLOCKED"` (e.g., branch protection requires non-author approval or external checks), **skip** `gh pr merge` cleanly and report `"Approved — ready for human merge (branch protection: BLOCKED)"`.
       - Otherwise merge the PR using the configured strategy (default: squash).
       - **GitHub**: `gh pr merge {number} --squash` (or `--merge` / `--rebase` per config).
       - **Gitea**: `tea pulls merge --login {login} --repo {owner}/{repo} --style squash {number}` (or `merge` / `rebase`), then confirm `.merged` from `tea api .../pulls/{number}`.
       - **GitLab**: `glab mr merge {number} -R {owner}/{repo} --yes --auto-merge=false --squash` (or `--rebase`, or neither for a merge commit, per config), with `--sha {reviewed-head-sha}`; then confirm `.state == "merged"` from `glab mr view {number} --output json`. `--auto-merge` defaults to on and would only *schedule* the merge (see `{plugin-root}/references/tracker-gitlab.md`).
       - Same-host: the tracker's native close-on-merge behavior will automatically close the linked story issue.
       - Split-host (tracker on a different host than the PR's, per `{plugin-root}/references/shared-patterns.md` § "PR Close Keywords" → "Split-Host"): close-on-merge never reaches the tracker. Before merging, verify the PR body carries no close keyword with a tracker number that resolves to an open issue or PR on the code host (rewrite any that does to `Tracker: {tracker-owner}/{tracker-repo}#{issue-number}`). After a confirmed merge, close the linked story issue explicitly via the tracker's API (GitHub: `gh issue close`, Gitea: `tea issues close --login {login} --repo {owner}/{repo}`, GitLab: `glab issue close` on the tracker's host).
    5a. **Tier 1 mutation update on merge** (v5.0.0+, Governing: ADR-0026, SPEC-0019 REQ "Tier 1 Mutation-Aware Updates"): After a successful merge, trigger narrow re-syncs of BOTH `{repo}-code` (the merge changed code) AND `{repo}-issues` (the linked story issue closed). Use the canonical update pattern from `{plugin-root}/references/qmd-helpers.md` § "Update Patterns". Best-effort and silent on success. On failure of either, append a one-line warning to the run log ("Index refresh failed for `{collection}` after merging PR #{N} — run `sdd-index update` manually") but the merge itself is reported as successful.
    6. **Close parent epic if all stories are done**: After a successful merge, check whether the closed story's parent epic should also be closed:
       a. Parse the PR body for an epic reference (e.g., `Part of #XX` or the configured `Ref Keyword` from project memory file `PR Conventions`). If no epic reference is found, skip this step.
       b. Fetch the epic issue and extract its child story references. Read `PR Conventions > Ref Keyword` from the project memory file config (default: "Part of") and use it to find child issues:
          - **GitHub**: Search for open issues that reference the epic number in their body using the configured ref keyword (e.g., `{Ref Keyword} #{epic-number}`), or list issues in the same project/milestone.
          - **Gitea**: `tea api --login {login} 'repos/{owner}/{repo}/issues?q={Ref Keyword}%20%23{epic-number}&type=issues&state=open'` (URL-encode the query: a bare `#` starts a fragment and drops the rest), or `tea issues ls --login {login} --repo {owner}/{repo} --milestones {epic milestone}`.
          - **GitLab**: `glab issue list -R {owner}/{repo} --search "{Ref Keyword} #{epic-number}" --in description --output json --per-page 100` (open issues only, which is what this check wants), or `glab issue list --milestone "{epic milestone}"` when epics are grouped as milestones.
       c. If **all** child story issues are now closed (no open stories remain), close the epic issue:
          - **GitHub**: `gh issue close {epic-number}`
          - **Gitea**: `tea issues close --login {login} --repo {owner}/{repo} {epic-number}`
          - **GitLab**: `glab issue close {epic-number} -R {owner}/{repo}`, and the comment below with `glab issue note {epic-number} -R {owner}/{repo} --message "..."`.
          - Add a comment on the epic: "All child stories have been merged. Closing epic automatically."
       d. If some child stories are still open, do nothing — the epic remains open.
       e. Report epic closure (or not) to the lead via `send_message`.
    7. If approved and `--no-merge` IS set, report as "approved, pending manual merge".

12. **Cleanup and report** (Governing: SPEC-0009 REQ "Reporting"):

    **12.1: Finish subagents.** Once all pairs report completion, terminate active helper subagents if needed via `manage_subagents` (`kill` or `kill_all`).

    **12.2: Offer worktree cleanup.** If the project memory file `Review > Auto Cleanup` is `true`, clean up worktrees for successfully-processed PRs automatically, following the **Worktree Cleanup** pattern in `{plugin-root}/references/shared-patterns.md` § "Worktree Cleanup" (remove the worktree, then delete the branch ref — removing the worktree alone leaves the branch behind permanently, and since the default squash merge strategy makes `git branch -d` refuse, the pattern's tracker check is what actually clears merged branches). Otherwise, preserve them.

    **12.3: Final report.**

    ```
    ## Review Complete: SPEC-0003

    Reviewed {N} PRs using {pair-count} reviewer-responder pairs.

    ### Results

    | PR | Title | CI | Review | Merge | Status |
    |----|-------|----|--------|-------|--------|
    | #101 | JWT Token Generation | Pass | Approved | Merged (squash) | Complete |
    | #102 | Token Validation | Pass | Approved | Merged (squash) | Complete |
    | #103 | Token Refresh | Pass | Changes requested | — | Needs human follow-up |

    ### Needs Human Follow-up
    - **#103 Token Refresh**: Reviewer found unresolved issue after response round. Comment left on PR: "Token expiry edge case not covered by tests."

    ### Skipped (CI failing)
    - (none in this example)

    ### Epics
    - Closed: #50 Implement Auth Module (all 2 stories merged)
    - Still open: (none in this example)

    ### Worktrees
    - Reused: 2
    - Created: 1
    - Cleaned up: 0

    ### Next Steps
    - Review unresolved PR #103 and address remaining feedback
    - Run `sdd-check` to verify implementation alignment
    - Run `sdd-audit` for comprehensive drift analysis
    ```

## Error Handling

| Condition | Behavior |
|-----------|----------|
| Single PR review fails (API error) | Log failure, skip that PR, continue with remaining PRs |
| Merge conflict on merge | Report conflict, leave PR unmerged for human resolution |
| Subagent orchestration fails or is unavailable | Fall back to single-agent sequential mode with the context-hygiene rules from step 7 (delegate diff reads to subagents when available, or `--name-only` + targeted excerpts) |
| No open PRs found | Suggest `sdd-work` to create PRs |
| No tracker detected | Error: tracker with PR/MR support is required |
| Responder cannot resolve feedback | Reply explaining why, report to lead, leave for human |
| Push fails during response | Responder reports error, PR skipped for that round |
| Worktree in unexpected state | Follow Step 6a's dirty/unpushed guards (never `git pull` or reset dirty/unpushed state); preserve untouched and hold that PR as `needs-human-follow-up` (`review_outcome: "needs-human"`) |
| CI checks failing or pending | Skip review for that PR; report as blocked until checks pass |
| CI checks pass after re-evaluation but code issues remain | Report as "CI green, code changes requested" — do not merge |
| Epic closure fails (API error) | Log warning, report in final summary — epic remains open for manual closure |
| Cannot determine parent epic from PR body | Skip epic closure check for that PR — no error |
| Conflict markers detected in PR diff | Reject with `REQUEST_CHANGES` (or `event=COMMENT` with `## SDD Review Verdict: REQUEST_CHANGES` if same-author / bot per Step 9.4) listing file paths and line numbers; skip all further review for that PR |
| Same-author / bot PR (`viewer == pr.author.login`, or `gh api user` HTTP 403 + `is_bot` / `app/*` / `*[bot]`) | Submit `event=COMMENT` directly with `## SDD Review Verdict: APPROVE` or `REQUEST_CHANGES` header — never call `APPROVE` / `REQUEST_CHANGES` first |
| Branch protection blocks merge (`mergeStateStatus: BLOCKED`) | Skip `gh pr merge` cleanly and report `"Approved — ready for human merge (branch protection: BLOCKED)"` |

## Rules

- Read `spec.md` and `design.md` before dispatching reviewers; read config via `shared-patterns.md` § "Config Resolution" (never write to the project memory file — consumer only, SPEC-0009).
- Resolve the constitution once in step 0a (`shared-patterns.md` § "Constitution Resolution") and pass `{constitution}` to reviewers. Verify citations only (do not extend rules): misapplied, nonexistent, or retired rule citations are blocking `REQUEST_CHANGES` findings (no `APPROVE` while unresolved); a missing citation is a note only (ADR-0037).
- Prefer connected Antigravity MCP tools for the tracker, falling back to `gh` / `glab` / `tea` via `run_command`.
- Conflict-marker gate runs **first**, before CI checks and before any review logic, across every file in every PR diff: `<<<<<<<` and `>>>>>>>` always flag; `=======` flags only between a pair in the same file. Reject hits with `REQUEST_CHANGES` listing file paths and line numbers, and skip all further review for that PR (SPEC-0015).
- Verify all CI/CD checks are green before reviewing and re-verify after responder pushes; never merge with failing checks.
- Distribute PRs round-robin across adaptive pairs (`min(PR count, configured pairs)`); limit to **exactly one** review-response round per PR (ADR-0010).
- Reviewers evaluate against spec acceptance criteria (no non-spec style nits); responders reuse existing `sdd-work` worktrees and reply to each comment with how it was addressed.
- Merge only reviewer-approved PRs with passing CI, unless `--no-merge` is set (default strategy: `squash`). On GitHub, check `mergeStateStatus` before `gh pr merge` and skip cleanly when `BLOCKED` (hand off for human merge). After each merge, auto-close the parent epic only if all child stories are closed.
- Check viewer identity (`gh api user --jq .login`, cached once per run; `HTTP 403` indicates a GitHub App installation token) against `pr.author` (`{is_bot, login}`) before submitting any GitHub review: when `viewer == pr.author.login` OR (`HTTP 403` AND (`pr.author.is_bot == true` or `pr.author.login` matches `app/*` / `*[bot]`)), submit `event=COMMENT` directly with first-line header `## SDD Review Verdict: APPROVE` or `## SDD Review Verdict: REQUEST_CHANGES` (zero HTTP 422 retries).
- Route subagent `Model` per `antigravity-runtime.md` § "Subagent Model Selection": default `Model: "flash"` for Stage 1 and `size/S`–`size/M` read-only reviewers; `Model: "inherit"` for `size/L+`, contested reviews, and responder fixes.
- Trigger Tier 4 issues sync on entry (5-min dedup, warn-and-fallback), run qmd missing-reference retrieval in step 4a (`{repo}-adrs`, `{repo}-issues`; ADR-0024), and trigger Tier 1 updates of `{repo}-code` and `{repo}-issues` after merge (best-effort; ADR-0026, SPEC-0019).
- `--dry-run` submits no reviews, pushes no commits, creates no team, and merges nothing. Report all failures with actionable details.
- Do NOT invoke `swarm` unless the user explicitly requested `/swarm`. If subagents are unavailable, fall back sequentially per `antigravity-runtime.md` § "Subagent & Sequential Fallback Hygiene".

## Loop Mode (autonomous)

<!-- Governing: ADR-0028 (/loop Autonomous Mode for sdd-work and sdd-review), ADR-0010 (Parallel PR Review and Response Skill), SPEC-0020 -->

On-demand autonomous loop support paired with Antigravity's `schedule` tool (multi-PR or single-PR `--pr <N>` watch mode).

- **When `--loop`, `--resume`, `--status`, or `--cancel` is passed**: Read `{plugin-root}/references/loop-mode-review.md` (along with `{plugin-root}/references/loop-primitives.md` and `{plugin-root}/references/loop-telemetry.md`) before executing. That reference defines the CLI surface (`--pr`, `--max-iterations`, `--max-prs`, `--max-minutes`, `--max-dollars`, `--lock`, `--resume`, `--budget-file`), per-tick flow, stop conditions, gates (including Post-Feedback-Merge), head-SHA defer invariant, single-PR semantics, ADR-0010 one-round preservation, final report, resume reconciliation, and Loop Mode Rules.
- **Without those flags**: Do **not** load `loop-mode-review.md`, `loop-primitives.md`, or `loop-telemetry.md`, and create no `.sdd/loop/` lock, budget, or history files.
