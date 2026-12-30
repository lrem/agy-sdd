<!-- Governing: ADR-0039 (Two-Stage PR Review — Cheap SDD Ritual Gate and Iterative Cold-Context Bug Catcher), SPEC-0009 REQ "Stage 2 — Cold-Context Adversarial Bug Catcher Protocol", SPEC-0009 REQ "Bug Catcher Backend Selection and Fallback Policy", SPEC-0009 REQ "Stage 2 Iterative Convergence, Declined-Item Digest, and Post-Stage-2 Ripple Check" -->

# Stage 2 Adversarial Bug Catcher Reference

On-demand reference loaded by `skills/sdd-review/SKILL.md` Step 9a after Stage 1 (`Model: "flash"` / `Review > Ritual Model`) reports `CLEAN` (recording `stage1_approved_sha = current_head_sha`) or is overridden interactively at Stage 1 Round `Max Rounds`, with green CI.

Stage 2 is **strictly SDD-free** (no governing-comment rules, frontmatter DAG rules, MADR/OpenSpec formatting, constitution tables, `qmd` reference-linking ceremony, or tracker API instructions) and **read/probe-only** (no tracked file edits, commits, pushes, mutating git commands against the repo, or live tracker API calls — put test fixtures in `/tmp`).

## 1. Canonical System-Scope Stage 2 Prompt

Substitute exactly four per-round placeholders:

- `{pr-worktree-path}`: canonical absolute path of the resolved PR worktree.
- `{base-ref}`: `refs/sdd/review-base/{pr-number}`, fetched fresh per PR in Step 6a (never overwriting `refs/remotes/origin/{base-branch}`).
- `{focus}`: at most 3 lines naming areas to inspect rather than suspected bugs; `"None."` when nothing specific applies.
- `{digest}`: `file:line` plus 1–2 sentences of factual reasoning per declined item; `"None."` on Round 1 (carried forward from Phase 2a into Phase 2b under `carbon-then-claude-code`).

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

**Structured JSON invariants** (all backends):
- `"verdict"` in `{"CLEAN", "BUGS_FOUND"}`, `"findings"` is an array of `{file, line, title, evidence, fix_guidance}` (`line` is an integer; strings non-empty).
- `findings == []` iff `verdict == "CLEAN"`; `len(findings) >= 1` iff `verdict == "BUGS_FOUND"`.

## 2. Bundled Wrapper Invocation (`{plugin-root}/scripts/sdd-bug-catcher.py run`)

Invoke headless `claude -p` strictly through the installed plugin's executable wrapper resolved to its literal absolute path (`BypassSandbox: true`, required for `~/.claude` auth and Anthropic API access):

```text
{plugin-root}/scripts/sdd-bug-catcher.py run --worktree <abs-pr-worktree-path> --lead-workspace <abs-lead-workspace> --branch <branch-name> --base-ref refs/sdd/review-base/<pr-number> --expected-head-sha <sha> --focus-file <path> --digest-file <path> --model opus --effort high --timeout-minutes 15 [--max-budget-usd <round_budget_usd>]
```

- **Prefix-match stability & safety**: NEVER invoke relative `./scripts/sdd-bug-catcher.py` from `{lead-workspace}` or `{pr-worktree-path}` (breaks outside `agy-sdd` and would run unreviewed PR-branch code unsandboxed in Case 1). Do not wrap in `python3 -c`, `cd ... &&`, `;`/`&&` chains, `$VAR`, or `$(...)`.
- **Flags passed inside `sdd-bug-catcher.py`**: `claude -p --model <Bug Catcher Model> --effort <Bug Catcher Effort> --output-format json --json-schema '<verdict-schema>' --no-session-persistence --safe-mode --allowedTools "Read,Grep,Glob,Bash" --disallowedTools "<45 rules>"` plus `--max-budget-usd <round_budget_usd>` when active (`> 0`).
- **Exact `--disallowedTools` boundary** (`Deny > Ask > Allow`; `git worktree` denies only `add`/`remove`/`prune`/`move` so `git worktree list` stays usable):
  `Edit,Write,NotebookEdit,WebFetch,WebSearch,Bash(git push),Bash(git push *),Bash(git commit),Bash(git commit *),Bash(git reset),Bash(git reset *),Bash(git checkout *),Bash(git switch *),Bash(git merge *),Bash(git rebase *),Bash(git cherry-pick *),Bash(git revert *),Bash(git tag *),Bash(git branch -d *),Bash(git branch -D *),Bash(git branch -f *),Bash(git branch -m *),Bash(git branch -M *),Bash(git stash),Bash(git stash *),Bash(git clean *),Bash(git worktree add *),Bash(git worktree remove *),Bash(git worktree prune *),Bash(git worktree move *),Bash(git am *),Bash(git apply *),Bash(git pull),Bash(git pull *),Bash(git fetch *),Bash(git remote *),Bash(git update-ref *),Bash(git config --global *),Bash(git config --system *),Bash(gh),Bash(gh *),Bash(glab),Bash(glab *),Bash(tea),Bash(tea *)`
  Note: `--disallowedTools` is a **guardrail / friction layer, NOT a security boundary** (for example, `git -C <path> tag ...` can bypass literal prefix rules); the mandatory pre/post integrity verification in § 4 is the authoritative enforcement gate.
- **Denial classification**: Expected `permission_denials` matching `--disallowedTools` (e.g., `gh pr checks --help`) are recorded in the review report without voiding a valid verdict. Only **unexpected** denials outside `--disallowedTools`, `is_error == true`, `subtype != "success"` (excluding `error_max_budget_usd`), non-zero exit code, or invalid/missing `structured_output` are rejected as runtime errors.
- **Timeout & detached descendant reaping**: Uses `subprocess.Popen(..., start_new_session=True)` (`sid = pgid = proc.pid`) with daemon stdin/stdout/stderr pump threads and `proc.wait(timeout=Bug Catcher Timeout Minutes * 60)` (never blocking on `communicate()` EOF if a background child inherits pipes) plus unique env token `SDD_BUG_CATCHER_RUN_ID=<uuid4>`. A background thread polls own-UID processes every `50–100ms` recording `(pid, lstart)`, `pgid`, and `os.getsid(pid)` (never macOS `ps sess=`, which always prints `0` on Darwin; on macOS, prefers native `libSystem` `proc_listallpids` / `proc_pidinfo(PROC_PIDTBSDINFO)` / `KERN_PROCARGS2` so process/env inspection works inside Seatbelt without setuid `/bin/ps`, with `ps -ww -E -u <uid> -o pid=,pgid=,state=,command=` fallback). On timeout, on `SIGTERM`/`SIGHUP` to the wrapper (reaping all children/descendants before exiting with `128 + signum`), **and unconditionally after exit (including exit `0`) before post-run integrity checks**, it terminates and reaps all live non-zombie own-UID matches for `(a)` `SDD_BUG_CATCHER_RUN_ID` in `/proc/<pid>/environ` (Linux) or `KERN_PROCARGS2` / `ps -ww -E -u` (macOS/BSD — exposes env on non-SIP binaries; Apple platform binaries are covered by `(b)`/`(c)` when observed during polling), `(b)` recorded `pgid`/`sid`, and `(c)` recorded `(pid, lstart)` plus recursive `ppid` descendants (`SIGTERM`, wait up to `2s`, `SIGKILL` survivors, `proc.wait()`). Any surviving `unreaped_pids` halts with `integrity_error` (`needs-human`, exit `3`) before `reset`/`clean`.
- **Per-round USD cap & conservative timeout charging**:
  - Under an active `--loop` budget (`max_dollars > 0`), the top-level loop lead initializes `spent_dollars = dollars_estimate ?? 0.0`, reserves `reserved_share_usd = available_dollars / launching_pairs` (or `launching_chains` in parallel Post-PR Chains — the count of idle slots concurrently receiving a new share in that dispatch, since `in_flight_reserved_dollars` already deducts running siblings), and tracks `chain_spent_usd`.
  - Compute `remaining_share_usd = reserved_share_usd - chain_spent_usd` and `round_budget_usd = min(effective_max_round_usd, remaining_share_usd)` when `effective_max_round_usd > 0` (default `Bug Catcher Max Round USD = 5.00`, `--max-round-usd X`; `0` disables), else `remaining_share_usd`.
  - When `max_dollars > 0`, if `remaining_share_usd <= 0` or `(dollars_estimate is not None and dollars_estimate >= max_dollars)` before a `claude -p` round — or before an in-harness round when `#### Loop Cost Rates` is configured — do NOT launch; return `review_outcome: "interrupted"` plus deltas. When `#### Loop Cost Rates` is NOT configured, `$0`-rate in-harness rounds (Carbon fallback when `HEAD != carbon_clean_sha`, `flash` ripple checks) remain eligible while `(max_dollars == 0 or dollars_estimate is None or dollars_estimate < max_dollars)` and `minutes_elapsed < max_minutes`.
  - Under `--loop`, when `max_dollars == 0` and `effective_max_round_usd > 0`, `round_budget_usd = effective_max_round_usd` is still passed via `--max-budget-usd` and conservatively charged on no-envelope timeout or post-launch crash (excluding pre-exec `claude-cli-absent` at `$0`).
  - On timeout or post-launch non-JSON crash when `--max-budget-usd <round_budget_usd>` was passed (excluding pre-exec `claude-cli-absent` at `$0`), conservatively charge `effective_round_cost_usd = round_budget_usd` (`cost_estimated_from_max_budget: true`, non-reclaimed). Remaining unspent `reserved_share_usd - chain_spent_usd` is still reclaimed when the review exits (when `max_dollars > 0`).
- **Wrapper exit codes**: `0` (`ok`), `2` (`runtime_error`), `3` (`integrity_error` → `needs-human`, takes precedence over all envelope errors while returning cost deltas), `4` (`claude_cli_absent` at `$0`), `5` (`timeout`), `6` (`error_max_budget_usd`).

## 3. Backend Selection & Fallback Policy

Precedence: `--backend` > `Review > Bug Catcher Backend` > default **`carbon-then-claude-code`**.

- `effective_max_rounds`: `--max-rounds N` if passed, else `Review > Max Rounds` (default `10`).
- `effective_opus_max`: `--opus-max-rounds M` (`>= 1`) if passed, else `min(Bug Catcher Opus Max Rounds, effective_max_rounds)` (default `3`; ignored on single-phase backends).
- `effective_max_round_usd`: `--max-round-usd X` (`>= 0`) if passed, else `Review > Bug Catcher Max Round USD` (default `5.00`; `0` disables).

### Backends

1. **`carbon-then-claude-code` (default)**:
   - **Phase 2a**: Cold `invoke_subagent` (`TypeName: "self"`, `Workspace: "inherit"`, `Model: "Gemini Carbon (High)"`, targeting absolute `{pr-worktree-path}`) for `1..effective_max_rounds` (`carbon_rounds`, `$0` Claude USD, `0` unsandboxed shell prompts) until `CLEAN` (`carbon_clean_sha = current_head_sha`).
   - **Phase 2b**: Once Phase 2a is `CLEAN` (and `opus_rounds < effective_opus_max`), invoke `{plugin-root}/scripts/sdd-bug-catcher.py run` for `1..effective_opus_max` (`opus_rounds`), carrying `{digest}` forward from Phase 2a.
   - **Zero-duplicate-rerun fallback**: When fallback to `Gemini Carbon (High)` is active AND `current_head_sha == carbon_clean_sha` (and post-run integrity passed), accept `carbon_clean_sha` directly (`stage2_approved_sha = current_head_sha`) without re-running Carbon; emit a visible warning, record `fallback_reason`, and set `bug_catcher_backend: "gemini-carbon-high"` (if `opus_rounds == 0`). When `current_head_sha != carbon_clean_sha`, verify pre-run cleanliness/SHA and `carbon_rounds < effective_max_rounds` before running cold Carbon (counting against `effective_max_rounds` via `carbon_rounds`).
2. **`claude-code`**: Runs `{plugin-root}/scripts/sdd-bug-catcher.py run` directly for `1..effective_max_rounds`.
3. **`carbon`**: Runs cold `invoke_subagent` (`TypeName: "self"`, `Workspace: "inherit"`, `Model: "Gemini Carbon (High)"`, targeting `{pr-worktree-path}`) for `1..effective_max_rounds`.
4. **`inherit`**: Runs cold `invoke_subagent` (`TypeName: "self"`, `Workspace: "inherit"`, `Model: "inherit"`, targeting `{pr-worktree-path}`) for `1..effective_max_rounds`.

### Canonical `tracked_prs[].bug_catcher_backend` Telemetry Mapping (SPEC-0020)

- `"skipped"`: whenever `bug_catcher_rounds == 0` (Stage 1 halt, `blocked-ci`, `claude` absent under `Bug Catcher Fallback: never`, or Round 1 pre-run integrity/budget halt).
- `"gemini-carbon-high"`: `--backend carbon` (`>= 1` round), any `carbon-then-claude-code` run where only Carbon rounds executed (`carbon_rounds >= 1, opus_rounds == 0`, including Phase 2a halts and Phase 2b Round-1 fallbacks), or single-phase `claude-code` that fell back to Carbon on Round 1 (`opus_rounds == 0`).
- `"carbon-then-claude-code"`: `carbon_rounds >= 1` and `opus_rounds >= 1`.
- `"claude-code-opus-high"` (default Opus High) or `"claude-code"` (non-default model/effort): single-phase `claude-code` (`opus_rounds >= 1`).
- `"inherit"`: `--backend inherit` (`>= 1` round).

### In-Harness Stage 2 JSON Validation & Error Policy

For all in-harness Stage 2 runs (Phase 2a Carbon, Phase 2b Carbon fallback, `carbon`, `inherit`), evaluated **after** the mandatory post-run 3-SHA and `status --porcelain -unormal` check passes:

- Require schema-valid `{verdict, findings}` (`findings == []` iff `CLEAN`, `len(findings) >= 1` iff `BUGS_FOUND`). Never treat missing output, prose, truncated JSON, or inconsistent verdicts as `CLEAN`.
- On malformed output without an explicit quota/unavailability/spawn error, allow **at most `1` fresh cold retry** on the same round and model after re-verifying pre-run cleanliness and SHAs (the retried malformed attempt is not double-counted).
- On explicit quota/unavailability/spawn error, OR if the retry also fails: MUST NOT route into Carbon/self-fallback or switch models silently.
  - **Interactive**: `ask_question` with *(1) Retry this in-harness Stage 2 round* or *(2) Stop and apply `needs-human-follow-up` (`review_outcome: "needs-human"`)*.
  - **Unattended `--loop`**: Apply `needs-human-follow-up` (`review_outcome: "needs-human"`), do NOT merge, record `gates[]` `name: "bug-catcher-runtime-error"`, `answer: "hold"` (counting the terminal halting attempt as `+1` toward `carbon_rounds` or `bug_catcher_rounds`).

### `Bug Catcher Fallback` Matrix (for `claude -p` backends; `sdd-review` applies hold/error labels directly in ALL modes)

| Condition | Policy | Required Behavior |
|-----------|--------|-------------------|
| `claude` absent (exit `4`) | `ask-on-error` / `always` | Under `carbon-then-claude-code` with `HEAD == carbon_clean_sha`, accept `carbon_clean_sha` without re-run; else auto-fallback to `Gemini Carbon (High)` (checking active cap). Warn, set `bug_catcher_backend: "gemini-carbon-high"` (if `opus_rounds == 0`), `fallback_reason: "claude-cli-absent"`. |
| `claude` absent (exit `4`) | `never` | Halt PR with `review_outcome: "errored"` + apply `chain-failed-pre-autofix` (never `"needs-human"`). |
| `error_max_budget_usd` (exit `6`), share exhausted (`max_dollars > 0 and round_budget_usd == remaining_share_usd`; integrity passed) | any | Return `total_cost_usd` and `review_outcome: "interrupted"` to top-level loop lead (never write `work.budget.json` or release `work.lock` when nested; no fallback; no retry on `cost_budget`). Top-level lead fires `cost_budget` when `dollars_estimate >= max_dollars` or an unshared run (zero sibling `in_flight_reserved_dollars`) hit share exhaustion. |
| `error_max_budget_usd` (exit `6`), per-round cap (`max_dollars == 0 or round_budget_usd < remaining_share_usd`; integrity passed) | per policy | Record `total_cost_usd`; do NOT return `"interrupted"` or fire `cost_budget` while `max_dollars == 0 or dollars_estimate < max_dollars`. Follow runtime-failure rows below (`always` uses `fallback_reason: "claude-round-budget-exceeded"`). |
| Runtime error (`timeout`, auth, quota, unexpected `permission_denials`, `is_error`, invalid/missing `structured_output`, non-zero exit) | `ask-on-error` (interactive) | `ask_question`: *(1) Fall back to `Gemini Carbon (High)` (this round or remainder of run)*, *(2) Retry Claude Code*, or *(3) Stop and apply `needs-human-follow-up` (`needs-human`)*. |
| Runtime error | `ask-on-error` (`--loop`) | Apply `needs-human-follow-up` (`needs-human`), no silent fallback, record `gates[]` `name: "bug-catcher-runtime-error"`, `answer: "hold"` (holds only this PR). |
| Runtime error | `always` | Auto-fallback to `Gemini Carbon (High)` with warning and `fallback_reason` naming the failure (latch permanent fallback for remainder of run). |
| Runtime error | `never` | Halt PR with `review_outcome: "errored"` + apply `chain-failed-pre-autofix` (never `"needs-human"`). |

## 4. Pre/Post SHA & Cleanliness Integrity Verification (All Backends)

1. **Before every Stage 2 round**: Verify `git -C {pr-worktree-path} status --porcelain -unormal` exits `0` empty; verify `--base-ref` resolves to a commit (`rev-parse --verify --quiet {base-ref}^{commit}`); snapshot all local refs (`git -C {pr-worktree-path} for-each-ref --format='%(refname) %(objectname)'`); record `pre_symbolic_head` (`symbolic-ref -q HEAD`, detached `None` or `refs/heads/{branch-name}` — reject any attached branch other than `refs/heads/{branch-name}`), `pre_local_head_sha`, `pre_branch_ref_sha` (when ref exists), and fresh `pre_remote_head_sha` (bare first field of exact `refs/heads/{branch-name}` `ls-remote` line). Require `pre_local_head_sha == pre_remote_head_sha == {expected-head-sha}` (plus `pre_branch_ref_sha == {expected-head-sha}` when attached). On any failure: do NOT launch Stage 2, do NOT `reset`/`clean`, leave untouched, apply `needs-human-follow-up`, halt PR as `needs-human` (preserving cumulative counters).
2. **After every Stage 2 round** (after reaping for `claude -p`, across ALL exit codes/timeouts/subtypes, BEFORE envelope classification): Re-read `post_symbolic_head`, all local refs (`for-each-ref`), all 3 SHAs (fresh `ls-remote`), and `status --porcelain -unormal`.
   - **Any SHA, symbolic HEAD, or local ref changed/added/removed (such as rogue tags or branches), or `post_remote_head_sha` / `post_symbolic_head` / `for-each-ref` unreadable**: Discard verdict (never accept `CLEAN`/`BUGS_FOUND`, never fall back), **NEVER `reset`, move refs, delete tags/branches, force-push, or `clean`**, report before/after SHAs, symbolic HEAD, and ref drift, apply `needs-human-follow-up`, halt PR as `needs-human` (precedence over `"interrupted"`/`"errored"`; still return reported `total_cost_usd`/`usage` or conservative `round_budget_usd` and counter deltas).
   - **SHAs match, dirty or non-zero status**:
     - **Case 1** (`<canonical-pr-worktree-path> == <canonical-lead-workspace>`) OR `status` exited non-zero: NEVER `reset` or `clean`; discard verdict, leave untouched, apply `needs-human-follow-up`, halt PR as `needs-human` (still returning cost deltas).
     - **Cases 2–4** (isolated `{target_path}`): revert probe residue via `git -C {pr-worktree-path} reset --hard {pre_local_head_sha}` and `git -C {pr-worktree-path} clean -ffd` (NEVER `-x`), re-verify `status --porcelain -unormal` exits `0` empty. On cleanup failure/residue, discard verdict and halt as `needs-human`; else emit a one-line warning and continue.

## 5. Convergence, Declined-Item Digest, Escalation, & Bounded Post-Stage-2 Ripple Check

Track `carbon_rounds`, `opus_rounds`, and `bug_catcher_rounds = carbon_rounds + opus_rounds` (retried/fallback attempts within a round do not double-count; terminal halting attempts count). On **every** active Stage 2 `CLEAN` exit (Phase 2b `CLEAN`, single-phase `CLEAN`, Phase 2b Carbon-fallback `CLEAN`, latched-fallback Phase 2a `CLEAN`), set `stage2_approved_sha = current_head_sha`.

1. On `BUGS_FOUND`: lead posts findings, dispatches Responder in `{pr-worktree-path}` (Step 10; up to `2` bounded post-push CI-fix attempts), then launches a fresh cold Stage 2 round with `{base-ref}...HEAD` and concise **declined-item digest** (`file:line` + 1–2 sentence factual rebuttal; carried from Phase 2a into Phase 2b).
2. **Per-backend cap gates** (checked both post-review on `BUGS_FOUND` AND pre-review on entry/ripple re-entry/Carbon fallback):
   - Phase 2a & Phase 2b Carbon fallback: `carbon_rounds >= effective_max_rounds`
   - Phase 2b Opus: `opus_rounds >= effective_opus_max`
   - Single-phase (`claude-code`, `carbon`, `inherit`): `bug_catcher_rounds >= effective_max_rounds`
   - Interactive `ask_question`: *(a) Continue `+5`* (post-review `BUGS_FOUND`: fix then re-review; pre-review entry-cap with zero open findings: raise cap and run blocked round directly without Responder or resetting fallback state), *(b) `needs-human-follow-up` (`review_outcome: "needs-human"`)*, *(c) Approve and merge anyway* (sets `stage2_approved_sha = current_head_sha` and routes through step 3 below if commits were pushed).
   - Unattended `--loop`: take `(b)` with `gates[]` `name: "max-rounds-reached"`, `answer: "hold"`.
3. **Bounded conditional post-Stage-2 ripple check**:
   - **Zero-commit fast path**: If `current_head_sha == stage1_approved_sha` (Round 1 `CLEAN`, declined-only `CLEAN`, or `"Approve and merge anyway"` with zero commits), skip Stage 1 (`post_stage2_ripple_checked: false`), ensure `stage2_approved_sha = current_head_sha`, and proceed to Step 11 merge checks.
   - **If `current_head_sha != stage1_approved_sha`**: Initialize `p = 0`, `ripple_pass_cap = 2`, `re_entry = 0`, `re_entry_cap = 1` once per pipeline; set `post_stage2_ripple_checked: true`. On every `Ripple` entry, increment `p += 1` and run a cold Stage 1 (`flash`) ritual & ripple check on `current_head_sha`:
     - **`CLEAN`**: Set `stage1_approved_sha = current_head_sha` (and `stage2_approved_sha = current_head_sha` if different, since commits since `stage2_approved_sha` were verified passive-doc-only) and proceed to Step 11.
     - **Not `CLEAN` and `p >= ripple_pass_cap`**: Escalate **before** dispatching Responder (`--loop`: `needs-human-follow-up`, `review_outcome: "needs-human"`, `gates[]` `name: "max-rounds-reached"`, `answer: "hold"`; interactive `ask_question`: `Override` sets `stage1_approved_sha = current_head_sha` [plus `stage2_approved_sha` only if unchanged or diff since `stage2_approved_sha` is strictly passive-doc-only]; `Continue` raises `ripple_pass_cap += 1` and dispatches Responder).
     - **After every Responder ripple fix push**: Inspect `git diff --name-only {stage2_approved_sha}..{current_head_sha}`:
       - If **every** path matches `Review > Passive Doc Globs` (default `docs/**, README.md, CHANGELOG.md, LICENSE*` — excluding `skills/**`, `references/**`, `scripts/**`, `evals/**`, `templates/**`, `docs-site/**`, `AGENTS.md`, `GEMINI.md`, `CLAUDE.md`, and all code/script/test/config files): loop to next `Ripple` pass (`p += 1`).
       - If **any** path falls outside `Passive Doc Globs`: if `re_entry < re_entry_cap`, increment `re_entry += 1`, ensure `ripple_pass_cap >= p + 1`, and re-enter Stage 2 continuing per-phase counters (bypassing Phase 2b if permanent Carbon fallback is latched, or routing directly to Carbon on latched single-phase `claude-code`). If `re_entry >= re_entry_cap`, pause at `RipCodeGate` (`--loop`: `needs-human-follow-up`, `review_outcome: "needs-human"`, `gates[]` `name: "max-rounds-reached"`, `answer: "hold"`; interactive: `Continue` increments `re_entry += 1`, raises `re_entry_cap += 1`, and ensures `ripple_pass_cap >= p + 1` before re-entry; dual `Override` sets `stage1_approved_sha = stage2_approved_sha = current_head_sha`).
