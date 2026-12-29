# Design: Parallel PR Review and Response

## Context

`sdd-review` closes the SDD spec-to-merge pipeline by reviewing, fixing, and merging PRs produced by `sdd-work` (or targeted explicitly by PR number). ADR-0010 introduced adaptive reviewer-responder pairs, worktree reuse, round-robin distribution, and automatic epic closure, capped at a single review-response round. Later ADRs layered Antigravity-native runtime conventions (ADR-0038), conflict-marker gating (ADR-0017 / SPEC-0015), `qmd` missing-reference checks and Tier 1/4 sync (ADR-0024 / ADR-0026 / SPEC-0019), and constitution citation verification (ADR-0037).

ADR-0039 reshapes the reviewer half of `sdd-review` after four recurring classes of substantive bugs slipped past single-pass review: (1) unverified CLI flags and runtime/tool contracts, (2) shell, OS, and git-topology traps, (3) silent false negatives and parser/boundary edge cases, and (4) auth/API edge cases plus cross-artifact ripple omissions. This design aligns SPEC-0009 with Antigravity-native runtime conventions, v5 `qmd` requirements, and ADR-0039's two-stage cold-context review pipeline. See ADR-0010, ADR-0037, ADR-0038, ADR-0039, and SPEC-0009.

## Goals / Non-Goals

### Goals
- Separate mechanical SDD governance rituals (Stage 1, cheap `flash` tier) from SDD-free system-scope adversarial bug catching (Stage 2, frontier tier) so neither dilutes the other
- Guarantee fresh cold context for both reviewer roles across every PR and every round — including single-issue (`N == 1`) `sdd-work` Post-PR Chains
- Provide cross-model and cross-harness diversity via default **`carbon-then-claude-code`** (Phase 2a `Gemini Carbon (High)` convergence, Phase 2b headless `claude -p --model opus --effort high` via bundled prefix-matchable `{plugin-root}/scripts/sdd-bug-catcher.py run` capped at `Bug Catcher Opus Max Rounds = 3`), with single-backend `claude-code`, `carbon`, and `inherit` selectable
- Iterate both stages to convergence up to `Max Rounds` (default `10`), passing only a concise declined-item digest across rounds (and from Phase 2a to Phase 2b), and pause for human input at the round cap
- Avoid paying for redundant Stage 1 re-runs on clean Round-1 Stage 2 passes, while verifying cross-artifact ripples whenever Stage 2 pushed fix commits
- Process up to `Max Pairs` PR pipelines concurrently using isolated per-PR `.sdd/worktrees/{branch-name}` checkouts with post-probe cleanliness checks
- Preserve ADR-0010 mechanics: adaptive pairs, round-robin distribution, worktree reuse, squash merge default, `--dry-run`, `--no-merge`, GitHub same-author/bot `COMMENT` verdict headers, `BLOCKED` handoff, and automatic parent epic closure

### Non-Goals
- Replacing human review for Round-10 deadlocks or branch-protected PRs (`mergeStateStatus: BLOCKED`)
- Allowing the Stage 2 Bug Catcher to edit tracked repository files, commit, push, or call tracker APIs
- Writing to the project memory file (`AGENTS.md` / `GEMINI.md` / `CLAUDE.md`) — `sdd-review` is a configuration consumer only
- Supporting trackers without PR/MR review APIs (Beads, Jira, Linear)

## Decisions

### 1. Two separate cold-context reviewer roles (Stage 1 Ritual Gate vs. Stage 2 Bug Catcher)

**Choice**: Replace the single combined reviewer with two sequential, cold-context roles: a cheap Stage 1 SDD Ritual Reviewer (`Model: "flash"`) that gates an SDD-free Stage 2 Adversarial Bug Catcher.
**Rationale**: Putting SDD rituals, constitution tables, `qmd` citation checks, and tracker API formatting in the same prompt as bug hunting biases the reviewer toward checking a compliance rubric instead of trying to break code. Splitting the roles also keeps frontier quota out of PRs that fail CI, carry conflict markers, miss acceptance criteria, or omit cross-artifact updates. Removing explicit regression-hunting instructions from Stage 1 (without forbidding opportunistic catches) keeps Stage 1 fast and cheap while accepting any real bug it spots early.
**Alternatives considered**:
- Single combined frontier reviewer: Retains ceremony dilution and burns frontier tokens on mechanical checks
- Parallel two-reviewer fan-out: Wastes Opus quota on PRs that fail Stage 1 gates

### 2. Tracker-agnostic read/test-only Bug Catcher boundary and unified worktree resolution

**Choice**: Resolve `{pr-worktree-path}` **before Stage 1 Round 1** by first rejecting cross-repository fork PRs (including Gitea deleted-fork PRs where `.head.repo == null`, before any fetch), capturing/refreshing `{expected-head-sha}` when starting that PR's own Step 1/2 Pre-Review Gates (so pushes while queued behind earlier PRs are reviewed normally), serializing Step 6 fetches in `{lead-workspace}` across concurrent pairs (preventing shared `.git/FETCH_HEAD` races and ref lock contention), snapshotting `prev_remote_sha = git rev-parse --verify --quiet refs/remotes/origin/{branch-name}`, verifying remote HEAD via `git ls-remote --heads origin refs/heads/{branch-name}` equals `{expected-head-sha}` **before** updating `refs/remotes/origin/{branch-name}`, fetching via `git fetch --refmap="" origin refs/heads/{branch-name} +refs/heads/{base-branch}:refs/sdd/review-base/{pr-number}` (suppressing opportunistic `remote.origin.fetch` updates to `refs/remotes/origin/{branch-name}` so aborted guards never clobber `prev_remote_sha`, and storing `{base-ref}` at per-PR `refs/sdd/review-base/{pr-number}` so stacked child PRs never overwrite a parent PR's `refs/remotes/origin/{base-branch}` tracking ref), promoting `refs/remotes/origin/{branch-name}` via `git update-ref` **only after** Case 1–4 guards and sync/worktree-add succeed (and recording `{remote_head_sha}` in `{target_path}`'s per-worktree `sdd-last-synced-sha` and appending/deduplicating into a bounded last-`64`-SHA list in `<git-common-dir>/sdd-last-synced/<sha256("refs/heads/" + branch-name)>` on Step 6 `worktree add`/sync and Responder push, unconditionally merging per-worktree SHA before `prunable` `worktree remove --force`, and allowing `^{last_synced_sha}` across Cases 2–4 and `prunable` cleanup so sibling linked-worktree rebases and deleted-then-pruned Case 3 worktrees never wedge review), canonicalizing `{lead-workspace}` and validating `{Base Dir}` top-down without bottom-up `isdir && !islink` guessing (for relative `{Base Dir}`, strip at most one trailing `/` from `{Base Dir}`, reject empty/`.`/`..` in both `{Base Dir}` and `{branch-name}`, and check every component below `<canonical-lead-workspace>` with `os.path.islink`/`[ -L ]`; for absolute `{Base Dir}`, strip the leading `/` and at most one trailing `/`, reject empty/`.`/`..` in both, and walk existing directory prefixes top-down from `/` resolving via `realpath` only while searching for `<canonical-lead-workspace>` — stopping `realpath` as soon as `<canonical-lead-workspace>` or the first non-existent component is reached and checking every remaining `{Base Dir}` and `{branch-name}` component with `os.path.islink`/`[ -L ]` so OS/home symlinks such as `/tmp -> /private/tmp` and `/var/folders -> /private/var/folders` work without ever calling `realpath` on `{target_path}` or symlinked workspace subdirectories; guarding `{target_path} == <canonical-lead-workspace>` or ancestor strictly to Case 1 / `needs-human`), matching `git worktree list --porcelain` entries by canonical path without ever running global `git worktree prune` (removing a missing unlocked `prunable` `{target_path}` using the matched porcelain `<porcelain-worktree-path>` only when `detached` or attached to `refs/heads/{branch-name}` with `unpushed_count == 0`, using `lstat`/`os.path.lexists` for all disk-existence and added-path collision checks), and entering Cases 1–4: Case 1 (`{lead-workspace}`) stays strictly fast-forward only (`rev-list --count HEAD ^{remote_head_sha} == 0`, `merge --ff-only --no-overwrite-ignore`, never `reset --hard` or `checkout -B`); Case 2 enters for **any** registered `{target_path}`, checks wrong-branch attachment first, verifies `rev-parse --show-toplevel`, clean `status --porcelain -unormal`, and no active sequencer, and syncs clean branches with `unpushed_count == 0` (allowing `prev_remote_sha` for clean force-pushed PR branches via `checkout -B {branch-name} --no-overwrite-ignore` when attached and non-ff, `merge --ff-only --no-overwrite-ignore` when attached and ff, or `checkout --detach --no-overwrite-ignore` when detached — zero `reset --hard` fallback); Cases 3–4 check `unpushed_count == 0` when local ref exists (without inspecting external `W`'s working-tree status). Treat any non-zero guard, sync, or `git worktree add` exit (never retrying `worktree add` with `--force`) as a failure; preserve dirty/colliding/ahead/diverged worktrees/refs untouched, apply `needs-human-follow-up`, and halt with `review_outcome: "needs-human"`. Also verify `remote_head_sha == {expected-head-sha}` before post-push Stage 1/ripple rounds and guard merge calls with `--match-head-commit` (`gh`) / `--sha` (`glab`) / `.head.sha` check (`tea`). Target `{pr-worktree-path}` explicitly in Stage 1 and Stage 2 prompts (canonical system-scope prompt starting from `{base-ref}...HEAD` and tracing aliases/destructive ops via trimmed `git grep`), verify empty `status --porcelain -unormal` and `pre_local_head_sha == pre_remote_head_sha == {expected-head-sha}` before each Stage 2 run, and verify pre/post local `HEAD`, local branch ref, fresh `ls-remote` bare SHAs, **and** `status --porcelain -unormal` immediately afterward across all backends **regardless of exit code, `subprocess.TimeoutExpired` timeout, or envelope `subtype`** (integrity holds take precedence over `error_max_budget_usd` while returning reported `total_cost_usd` or conservative `round_budget_usd` when `--max-budget-usd` was passed and no cost envelope was emitted; Cases 2–4 probe residue cleanup via `reset --hard` + `clean -ffd` only; never resetting/cleaning Case 1 `{lead-workspace}`).
**Rationale**: Stage 1 ripple analysis and Stage 2 system-scope probing both need the PR HEAD tree and fresh `{base-ref}` on disk. Canonical path matching, `lexists` symlink checks, unconditional Case 2 wrong-branch guarding, and `prev_remote_sha` snapshots eliminate the worktree edge cases found during empirical review benchmarking. Keeping tracker submission in the `sdd-review` lead ensures identical Bug Catcher prompts across Carbon and Claude Code.
**Alternatives considered**:
- Bug Catcher posts directly to GitHub/GitLab/Gitea: Leaks tracker API quirks and bot `HTTP 422` rules into the SDD-free analyzer prompt
- Serializing Stage 2 across pairs: Sacrifices pair parallelism when each PR already has its own isolated worktree
- Inspecting only the diff without a worktree checkout: Blocks unchanged-line conflict checks and dynamic local probing

### 3. Carbon-first, Opus-second default (`carbon-then-claude-code`) via bundled `{plugin-root}/scripts/sdd-bug-catcher.py run`

**Choice**: Default Stage 2 to **`carbon-then-claude-code`** (Phase 2a cold `Gemini Carbon (High)` rounds `1..effective_max_rounds`, followed by Phase 2b cold headless Claude Code Opus High via bundled executable `{plugin-root}/scripts/sdd-bug-catcher.py run` rounds `1..effective_opus_max`, default `Bug Catcher Opus Max Rounds = 3`; single-backend `claude-code`, `carbon`, and `inherit` remain selectable). Under `carbon-then-claude-code`, if Phase 2b falls back to Carbon while `current_head_sha == carbon_clean_sha`, accept `carbon_clean_sha` directly without re-running a duplicate Carbon subagent. Headless `claude -p` inside `{plugin-root}/scripts/sdd-bug-catcher.py` uses `--model opus --effort high --output-format json --json-schema '<verdict-schema>' --no-session-persistence --safe-mode --allowedTools "Read,Grep,Glob,Bash" --disallowedTools "Edit,Write,NotebookEdit,WebFetch,WebSearch,<mutating git & gh/glab/tea rules>"` (plus `--max-budget-usd <round_budget_usd>` under any active `--loop` budget when `max_dollars > 0`, where `round_budget_usd = min(effective_max_round_usd, remaining_share_usd)` and `Bug Catcher Max Round USD = 5.00`; `$0`-rate in-harness rounds when `#### Loop Cost Rates` is unconfigured remain eligible while `dollars_estimate < max_dollars`), invoked as a single standalone prefix-matchable command using the installed plugin's literal absolute path (never relative `./scripts/sdd-bug-catcher.py`, inline `python3 -c`, `&&`/`;`, `$VAR`, or `$(...)`). Timeout is enforced via `subprocess.Popen(..., start_new_session=True)` + `communicate(timeout=...)` (`Bug Catcher Timeout Minutes = 15`), injecting `SDD_BUG_CATCHER_RUN_ID=<uuid4>` and polling own-UID descendants every `50–100ms` (recording `(pid, lstart)`, `pgid`, and `os.getsid(pid)`, never `ps sess=`) so detached Bash-tool children matching the env marker (`/proc/<pid>/environ` or `ps eww -u <uid>` for non-SIP binaries), recorded `pgid`/`sid`, or `(pid, lstart)` tree are terminated and reaped on timeout and unconditionally after exit before post-run SHA/status integrity checks or cleanup. On missing-envelope timeout/crash, conservatively charge `round_budget_usd` (not the entire `reserved_share_usd`). Expected deny-list refusals are recorded without voiding a valid verdict; unexpected `permission_denials`, `is_error`, `subtype != "success"`, or missing `structured_output` are handled under `Bug Catcher Fallback`. Map `error_max_budget_usd` with share exhausted (`round_budget_usd == remaining_share_usd`, or `remaining_share_usd <= 0` on `claude -p` / rated in-harness rounds) to `review_outcome: "interrupted"` returned to the top-level lead (nested `sdd-review` never touches `work.budget.json` or `work.lock`), while per-round cap hits (`round_budget_usd < remaining_share_usd`) follow `Bug Catcher Fallback` without halting the loop. Under `ask-on-error`, auto-fall back when `claude` is absent, prompt interactively (or hold via `answer: "hold"` in unattended `--loop`) when installed `claude` fails; under `never`, return `review_outcome: "errored"` (`chain-failed-pre-autofix`).
**Rationale**: Antigravity's `invoke_subagent.Model` enum does not expose Claude models, and running `claude -p` directly via an unstable inline command line forces an extra unsandboxed approval prompt on every round. Running Carbon first drains cheap defects at zero Claude Code USD and zero approval prompts, and wrapping `claude -p` in a bundled `chmod +x` helper script gives Antigravity's prefix-approval matcher a stable command line.
**Alternatives considered**:
- Always auto-fallback on any failure: Silently masks expired auth or exhausted Claude Code quota
- Hard-fail when `claude` is absent: Breaks users running purely inside Antigravity without Claude Code CLI

### 4. Multi-round convergence (`1..Max Rounds`), declined-item digest, and bounded ripple check

**Choice**: Allow Stage 1 and Stage 2 Phase 2a (or single-phase backends) to iterate up to `effective_max_rounds` (default `10`, overridable via `--max-rounds N`) and Stage 2 Phase 2b under `carbon-then-claude-code` up to `effective_opus_max` (default `Bug Catcher Opus Max Rounds = 3`, overridable via `--opus-max-rounds N`) using a fresh cold reviewer instance each round. Pass a stage-scoped declined-item digest (`file:line` or artifact ID + 1–2 sentence factual rebuttal) on Round `k > 1` (and from Phase 2a into Phase 2b) for **both** Stage 1 and Stage 2 (hard non-waivable checks excluded). Pause at the applicable round cap (defaulting to `needs-human-follow-up` with `gates[]` `answer: "hold"` in unattended `--loop`). Track `stage1_approved_sha` and `stage2_approved_sha`: skip the post-Stage-2 ripple check whenever `current_head_sha == stage1_approved_sha`; when commits were pushed, run at most `2` post-Stage-2 `flash` ripple passes (only edits strictly matching `Passive Doc Globs` are exempt from re-running Stage 2 on pass `2`; edits to `skills/**`, `references/**`, or code/scripts/tests/config trigger at most `1` re-entry into Stage 2 continuing cumulative `carbon_rounds` / `opus_rounds`).
**Rationale**: Fix commits pushed after a review frequently leave defects partially resolved or introduce new bugs; ADR-0010's 1-round cap stopped right when fresh verification mattered most. Starting each round cold avoids confirmation bias on the reviewer's prior narrative, while the declined-item digest prevents infinite loops over intentional spec-backed trade-offs. Skipping the post-Stage-2 ripple check when Stage 2 Round 1 made zero edits keeps the clean-PR fast path inexpensive.
**Alternatives considered**:
- Single round per ADR-0010: Leaves fix-commit regressions and secondary bugs uncaught
- Unbounded rounds: Risks runaway spend and oscillation on disputed findings
- Always re-run Stage 1 after Stage 2: Wastes a pass when HEAD SHA did not change
- Reuse one warm Stage 2 conversation across rounds: Risks anchoring the reviewer on its own Round 1 framing

### 5. Pair distribution, tracker identity handling, squash merge, and epic closure

**Choice**: Retain ADR-0010's adaptive pair count (`min(PR count, Max Pairs)`), round-robin distribution, Responder worktree reuse, squash merge default, and automatic parent epic closure; add GitHub same-author / App-bot `event=COMMENT` verdict-header pre-checks and `mergeStateStatus == "BLOCKED"` human-merge handoff.
**Rationale**: Round-robin fits independent issue-scoped PRs with minimal scheduling complexity. Detecting `viewer == pr.author.login` or GitHub App `HTTP 403` before submitting avoids guaranteed `HTTP 422` retries. Checking `mergeStateStatus` avoids noisy merge failures on branch-protected repos.

## Architecture

### Multi-pair pipeline flowchart

```mermaid
flowchart TD
    A["sdd-review (SPEC-XXXX or PR numbers)"] --> B["Resolve config (AGENTS.md -> GEMINI.md -> CLAUDE.md) + CLI flags"]
    B --> C["Pre-gates: Conflict-marker gate + Entry CI gate (wait &lt;= CI Wait Min)"]
    C -->|"Conflicts"| Rej["Reject: changes-requested"]
    C -->|"Pending/Red CI"| Blk["Return blocked-ci"]
    C -->|"Clean + CI green"| D["Tier 4 sync + Load specs/ADRs/constitution + Resolve {pr-worktree-path}"]

    D --> S1["Stage 1: Cold SDD Ritual Reviewer (flash, rounds 1..Max Rounds)"]
    S1 --> S1Ok{"Stage 1 CLEAN?"}
    S1Ok -->|"No, round &lt; Max"| S1Fix["Lead posts -> Responder fixes + CI (&lt;= 2) + Digest"]
    S1Fix --> S1
    S1Ok -->|"No, round == Max"| S1Gate["Ask User (continue / hold / override)"]
    S1Gate -->|"Needs human / hold"| Human["Label needs-human-follow-up (answer: hold)"]
    S1Gate -->|"Continue"| S1Fix
    S1Gate -->|"Override"| PreS2{"Pre-Stage-2 clean &amp; SHAs == expected?"}

    S1Ok -->|"Yes"| PreS2
    PreS2 -->|"Dirty / SHA drift"| Human
    PreS2 -->|"Clean"| BE{"Active Stage 2 Backend?"}
    BE -->|"global &gt;= max, minutes, or (rated &amp; share &lt;= 0)"| CostStop["Return interrupted (cost_budget / slice)"]
    BE -->|"carbon-then-claude-code"| P2aCap{"carbon_rounds &lt; effective_max_rounds?"}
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
    P2aEnv -->|"Valid"| P2aOk{"Phase 2a CLEAN?"}
    P2aOk -->|"BUGS_FOUND, round &lt; Max"| P2aFix["Lead posts -> Responder fixes + CI (&lt;= 2) + Digest"]
    P2aFix --> PreP2a{"Pre-P2a clean &amp; SHAs == expected?"}
    PreP2a -->|"Dirty / SHA drift"| Human
    PreP2a -->|"Clean"| P2a
    P2aOk -->|"BUGS_FOUND, round &gt;= Max"| P2aGate["Ask User (continue +5 / hold / merge anyway)"]
    P2aGate -->|"Continue"| P2aFix
    P2aGate -->|"Needs human / hold"| Human
    P2aGate -->|"Merge anyway"| Pushed
    P2aOk -->|"Yes (carbon_clean_sha)"| Latched{"Permanent Carbon fallback latched?"}
    Latched -->|"Yes (set S2 SHA)"| Pushed
    Latched -->|"No"| P2bCap{"opus_rounds &lt; effective_opus_max?"}
    P2bCap -->|"No (ripple entry cap)"| P2bCapGate["Ask User (raise opus cap / hold / merge anyway)"]
    P2bCapGate -->|"Raise cap"| PreP2b
    P2bCapGate -->|"Needs human / hold"| Human
    P2bCapGate -->|"Merge anyway"| Pushed
    P2bCap -->|"Yes"| OpusGate{"claude ready &amp; remaining_share &gt; 0?"}
    BE -->|"claude-code"| SingleOpusCap{"bug_catcher_rounds &lt; effective_max_rounds?"}
    SingleOpusCap -->|"No (entry cap)"| SingleCapGate["Ask User (raise max cap / hold / merge anyway)"]
    SingleCapGate -->|"Raise cap"| PreP2b
    SingleCapGate -->|"Needs human / hold"| Human
    SingleCapGate -->|"Merge anyway"| Pushed
    SingleOpusCap -->|"Yes"| SingleLatched{"Permanent Carbon fallback latched?"}
    SingleLatched -->|"Yes"| Carbon
    SingleLatched -->|"No"| OpusGate
    OpusGate -->|"remaining_share &lt;= 0"| CostStop
    OpusGate -->|"claude-code absent (never)"| Err["Return errored (+ label)"]
    OpusGate -->|"claude-code absent (fallback)"| FallWarn["Warn + fallback_reason: claude-cli-absent"]
    OpusGate -->|"Ready"| Opus["Phase 2b / claude-code: {plugin-root}/scripts/sdd-bug-catcher.py run (Opus, High)"]
    BE -->|"carbon"| SingleCarbonCap{"bug_catcher_rounds &lt; effective_max_rounds?"}
    SingleCarbonCap -->|"No (entry cap)"| SingleCapGate
    SingleCarbonCap -->|"Yes"| Carbon["invoke_subagent: Gemini Carbon (High)"]
    FallWarn --> FallPreCheck{"Pre-run clean &amp; SHAs == expected?"}
    FallPreCheck -->|"Dirty / SHA drift"| Human
    FallPreCheck -->|"Clean"| DupCheck{"HEAD == carbon_clean_sha?"}
    DupCheck -->|"Yes (skip dup)"| Pushed
    DupCheck -->|"No"| FallCarbon{"Active fallback counter &lt; effective_max_rounds?"}
    FallCarbon -->|"Cap reached"| FallCapGate["Ask User (raise max cap / hold / merge anyway)"]
    FallCapGate -->|"Raise cap"| PreP2b
    FallCapGate -->|"Needs human / hold"| Human
    FallCapGate -->|"Merge anyway"| Pushed
    FallCarbon -->|"Under cap"| Carbon
    BE -->|"inherit"| SingleInheritCap{"bug_catcher_rounds &lt; effective_max_rounds?"}
    SingleInheritCap -->|"No (entry cap)"| SingleCapGate
    SingleInheritCap -->|"Yes"| Inherit["invoke_subagent: inherit"]

    Opus --> CleanWT{"Post-Stage-2 SHAs unchanged &amp; status/cleanup OK (incl. timeout)?"}
    CleanWT -->|"SHA drift / Case 1 dirty / status or cleanup fail"| Human
    CleanWT -->|"Pass"| Env{"Envelope / verdict"}
    Carbon --> SubWT{"Post-Stage-2 SHAs &amp; status/cleanup OK?"}
    Inherit --> SubWT
    SubWT -->|"SHA drift / Case 1 dirty / status or cleanup fail"| Human
    SubWT -->|"Pass"| SubEnv{"Valid JSON verdict?"}
    SubEnv -->|"Valid"| S2Ok
    SubEnv -->|"Invalid JSON (1st retry)"| PreP2b
    SubEnv -->|"Quota/error or 2nd invalid"| SubErr{"Interactive?"}
    SubErr -->|"Retry"| PreP2b
    SubErr -->|"Hold / --loop (answer: hold)"| Human
    Env -->|"error_max_budget_usd (share exhausted)"| CostStop
    Env -->|"Runtime error / per-round cap / unexpected denials (never)"| Err
    Env -->|"Runtime error / per-round cap / unexpected denials (always)"| SetCarbon["Fallback: carbon + fallback_reason"]
    SetCarbon --> FallPreCheck
    Env -->|"Runtime error / per-round cap / unexpected denials (ask)"| ErrMode{"Interactive?"}
    ErrMode -->|"No (--loop)"| Human
    ErrMode -->|"Yes"| AskErr["Ask User (Carbon / retry / hold)"]
    AskErr -->|"Carbon"| SetCarbon
    AskErr -->|"Retry Claude"| PreP2b{"Pre-P2b clean &amp; SHAs == expected?"}
    AskErr -->|"Stop / hold"| Human
    Env -->|"Valid structured_output"| S2Ok{"Stage 2 CLEAN?"}
    S2Ok -->|"BUGS_FOUND, round &lt; cap"| S2Fix["Lead posts -> Responder fixes + CI (&lt;= 2) + Digest"]
    S2Fix --> PreP2b
    PreP2b -->|"Dirty / SHA drift"| Human
    PreP2b -->|"Clean (fallback)"| FallCarbon
    PreP2b -->|"Clean (carbon)"| SingleCarbonCap
    PreP2b -->|"Clean (inherit)"| SingleInheritCap
    PreP2b -->|"Clean (Phase 2b Opus)"| P2bCap
    PreP2b -->|"Clean (single claude-code)"| SingleOpusCap
    S2Ok -->|"BUGS_FOUND, round &gt;= cap"| S2Gate["Ask User (continue +5 / hold / merge anyway)"]
    S2Gate -->|"Continue"| S2Fix
    S2Gate -->|"Needs human / hold"| Human
    S2Gate -->|"Merge anyway"| Pushed

    S2Ok -->|"Yes (0 bugs; set S2 SHA)"| Pushed{"HEAD != stage1_approved_sha?"}
    Pushed -->|"No (0 commits)"| MergeGate{"--no-merge or BLOCKED?"}
    Pushed -->|"Yes"| Ripple["Final cold Stage 1 ripple check (flash; p += 1)"]
    Ripple --> RipOk{"Ripple clean?"}
    RipOk -->|"Yes (sync S1 &amp; passive S2 SHAs)"| MergeGate
    RipOk -->|"No &amp; p &gt;= ripple_pass_cap"| RipDocGate["Ask User (continue / override / hold) / Hold (--loop: answer: hold)"]
    RipDocGate -->|"Continue (ripple_pass_cap += 1)"| RipFix["Responder fixes + CI/conflicts"]
    RipDocGate -->|"Override (S1; S2 only if passive)"| MergeGate
    RipDocGate -->|"Hold / stop"| Human
    RipOk -->|"No &amp; p &lt; ripple_pass_cap"| RipFix
    RipFix --> RipDiff{"diff stage2..HEAD passive-only?"}
    RipDiff -->|"Yes"| Ripple
    RipDiff -->|"No &amp; re_entry &lt; re_entry_cap"| RipBump["re_entry += 1; ensure ripple_pass_cap &gt;= p+1"]
    RipBump --> PreS2
    RipDiff -->|"No &amp; re_entry &gt;= re_entry_cap"| RipCodeGate["Ask User (continue +1 / dual override / hold) / Hold (--loop: answer: hold)"]
    RipCodeGate -->|"Continue (re_entry/cap += 1; pass_cap &gt;= p+1)"| PreS2
    RipCodeGate -->|"Dual override (S1+S2 SHAs)"| MergeGate
    RipCodeGate -->|"Hold / stop"| Human

    MergeGate -->|"Yes"| Manual["Approved, pending manual merge / BLOCKED handoff"]
    MergeGate -->|"No"| Merge["Merge (squash default) + Tier 1 qmd update + epic close check"]
    Merge --> Report["Final Report"]
    Manual --> Report
    Human --> Report
    Rej --> Report
    Blk --> Report
    CostStop --> Report
    Err --> Report
```

### Per-PR sequence

```mermaid
sequenceDiagram
    participant Lead as sdd-review Lead
    participant Ritual as Stage 1 Ritual (flash)
    participant Carbon as Stage 2a Carbon (High)
    participant Catcher as Stage 2b Opus (sdd-bug-catcher.py)
    participant Responder as Responder ({pr-worktree-path})
    participant Tracker as Tracker API (GH / GL / Gitea)

    Lead->>Tracker: Conflict-marker gate + Entry CI gate (wait &lt;= CI Wait Min)
    Lead->>Lead: Tier 4 sync + resolve {pr-worktree-path} (canonical / prev_remote_sha / --no-overwrite-ignore)
    loop Stage 1 rounds 1..Max Rounds
        Lead->>Ritual: Cold diff, {pr-worktree-path}, specs, ADRs, constitution, qmd refs, digest
        Ritual-->>Lead: Ritual/ripple findings or CLEAN
        opt Blocking findings
            Lead->>Tracker: Post Stage 1 review (COMMENT header if same-author/bot)
            Lead->>Responder: Fix findings, push, reply, post-push CI (&lt;= 2)
            Responder-->>Lead: Updated HEAD SHA + declined digest + CI green
        end
    end

    loop Stage 2a Carbon rounds 1..Max Rounds (default carbon-then-claude-code)
        Lead->>Carbon: Fresh cold system-scope prompt + {pr-worktree-path} + {base-ref} + {focus} + {digest}
        Carbon-->>Lead: JSON verdict (CLEAN or BUGS_FOUND + findings[])
        Lead->>Lead: Verify pre/post local/remote SHAs + status --porcelain clean
        opt BUGS_FOUND
            Lead->>Tracker: Post findings
            Lead->>Responder: Fix defects, test, push, reply, post-push CI (&lt;= 2)
            Responder-->>Lead: Updated HEAD SHA + declined digest + CI green
        end
    end

    loop Stage 2b Opus rounds 1..effective_opus_max (default 3)
        Lead->>Catcher: {plugin-root}/scripts/sdd-bug-catcher.py run (same prompt + carried {digest})
        Catcher-->>Lead: JSON verdict + cost + post-run SHA/status integrity (incl. timeout)
        opt BUGS_FOUND
            Lead->>Tracker: Post findings
            Lead->>Responder: Fix defects, test, push, reply, post-push CI (&lt;= 2)
            Responder-->>Lead: Updated HEAD SHA + declined digest + CI green
        end
    end

    opt HEAD != stage1_approved_sha (max 2 passes, max 1 non-passive re-entry)
        Lead->>Ritual: Final cold ripple check on final HEAD SHA
        Ritual-->>Lead: CLEAN (or Passive Doc Globs pass 2; non-passive edit re-enters Stage 2 once)
    end

    Lead->>Tracker: Submit APPROVE verdict, check mergeStateStatus, merge if allowed
    Lead->>Lead: Tier 1 qmd update ({repo}-code, {repo}-issues) + parent epic closure check
```

### Project memory file configuration (`AGENTS.md` / `GEMINI.md` / `CLAUDE.md`)

```markdown
### SDD Configuration

#### Review
- **Max Pairs**: 2
- **Merge Strategy**: squash
- **Auto Cleanup**: false
- **Ritual Model**: flash
- **Bug Catcher Backend**: carbon-then-claude-code
- **Bug Catcher Opus Max Rounds**: 3
- **Bug Catcher Max Round USD**: 5.00
- **Bug Catcher Model**: opus
- **Bug Catcher Effort**: high
- **Bug Catcher Fallback**: ask-on-error
- **Bug Catcher Timeout Minutes**: 15
- **CI Wait Minutes**: 10
- **Passive Doc Globs**: docs/**, README.md, CHANGELOG.md, LICENSE*
- **Max Rounds**: 10
```

## Risks / Trade-offs

- **Higher latency and separate Claude Code quota** → Staged gating ensures Stage 2 runs only after Stage 1 and CI pass; clean Round-1 Stage 2 runs skip the final ripple pass; `--backend carbon` or `Bug Catcher Fallback = always` remain available when Claude Code quota is tight.
- **Headless `claude -p` requires `BypassSandbox: true` and auth/network health** → Differentiated `ask-on-error` policy auto-falls back when absent while surfacing installed-but-broken errors immediately (holding conservatively in unattended `--loop`).
- **Concurrent `claude -p` runs may trigger provider rate limits** → Users encountering throttling can reduce `Max Pairs` (or pass `--pairs 1`); errors follow the documented fallback policy cleanly rather than hanging or corrupting worktrees.
- **Dynamic probes or unauthorized commands during Stage 2** → Scoped `--disallowedTools` blocks mutating `git` subcommands (leaving read-only `git worktree list` allowed), `WebFetch`/`WebSearch`, and tracker CLIs (`Deny > Ask > Allow`; expected deny-list hits are recorded without voiding a valid verdict). Mandatory **pre-Stage-2** verification requires empty `git status --porcelain -unormal` (exit `0`) and `pre_local_head_sha == pre_remote_head_sha == {expected-head-sha}` (bare first-field SHA of the exact `refs/heads/{branch-name}` `ls-remote` line, plus `pre_branch_ref_sha` when attached), halting untouched as `needs-human` before launching Stage 2 on any mismatch or dirty tree; mandatory post-run verification of local `HEAD`, local branch ref, fresh `ls-remote` bare SHA, and `git status --porcelain -unormal` across all backends runs **before** envelope `subtype` classification (so integrity holds take precedence over `error_max_budget_usd` while still returning reported `total_cost_usd` or conservative `round_budget_usd` when `--max-budget-usd` was passed and no cost envelope was emitted) and discards any verdict on SHA drift **without resetting, moving refs, force-pushing, or running `git clean`** (leaving everything as-is, reporting before/after SHAs, and holding as `needs-human` with cumulative counters preserved). When all SHAs match and `status --porcelain -unormal` is non-empty (or exits non-zero), Case 1 (`{pr-worktree-path}` resolves to `{lead-workspace}`, or any failed status check) MUST NOT run `reset --hard` or `clean` — it discards the verdict without falling back, leaves `{lead-workspace}` untouched, reports the dirty files (or status failure), and holds as `needs-human` (preserving cumulative counters) — whereas plugin-managed `{target_path}` worktrees (Cases 2–4, owned exclusively by the active `sdd-review` pipeline during Stage 2 execution — concurrent user/agent editing inside `{target_path}` during Stage 2 is unsupported — and verified clean immediately before Stage 2) revert uncommitted probe residue via `reset --hard` + `clean -ffd` (never `-x`) and re-verify empty `status --porcelain -unormal` afterward (holding as `needs-human` if cleanup exits non-zero or leaves residue).
- **Looping forever on disputed findings** → Defect-only threshold, declined-item digest on Round `k > 1`, and the Round-`Max Rounds` (`10`) user escalation valve bound every PR.
- **Worktree drift, fork collisions, or uncommitted/unpushed state** → Lead rejects cross-repository forks (including Gitea null `.head.repo`) before fetching, captures `{expected-head-sha}` at gate time, serializes Step 6 fetches in `{lead-workspace}` across concurrent pairs, snapshots `prev_remote_sha`, verifies `ls-remote` == `{expected-head-sha}` **before** updating `refs/remotes/origin/{branch-name}`, fetches via `git fetch --refmap="" origin refs/heads/{branch-name} +refs/heads/{base-branch}:refs/sdd/review-base/{pr-number}` (suppressing opportunistic `remote.origin.fetch` updates and never overwriting a stacked parent PR's `refs/remotes/origin/{base-branch}` tracking ref; promoting `refs/remotes/origin/{branch-name}` via `update-ref` only after Case 1–4 guards succeed and recording per-worktree `sdd-last-synced-sha` plus `<git-common-dir>/sdd-last-synced/<sha256("refs/heads/" + branch-name)>` across Cases 2–4 and before `prunable` removal), never runs global `git worktree prune` (removing only a missing `prunable` `{target_path}` that is `detached` or attached to `refs/heads/{branch-name}` with `unpushed_count == 0` via `worktree remove --force <porcelain-worktree-path>` and holding `prunable`-on-disk, unreadable/unpushed `prunable`, `locked`-missing, symlinked, unregistered `lexists`, or wrong-branch paths untouched), verifies wrong-branch attachment first and `rev-parse --show-toplevel` matches resolved `{target_path}` in Case 2, guards **every** `merge --ff-only`, `checkout -B`, `checkout --detach`, and `worktree add -B` by **always** checking empty `git status --porcelain -unormal` (exit `0`) and no active sequencer in Cases 1–2 even when `HEAD == {remote_head_sha}` (skipping only `rev-list`, collision check, and sync command when SHAs match), and otherwise checking strict fast-forward `HEAD ^{remote_head_sha} == 0` in Case 1 or `unpushed_count == 0` (also allowing non-empty `prev_remote_sha`) in Cases 2–4 and added-path collisions against untracked/ignored local files via `lexists` (`diff --name-only --no-renames --diff-filter=A HEAD {remote_head_sha}`) before syncing with `--no-overwrite-ignore` (`merge --ff-only`, or Case 2 attached force-push `checkout -B`, or Case 2 detached `checkout --detach`) with **no `reset --hard` fallback** (without inspecting external `W`'s working-tree status; treating any non-zero guard, sync, or `git worktree add` exit — never retrying with `--force` — as a failure, preserving dirty, colliding, or unpushed/diverged worktrees/refs untouched, and halting as `needs-human`), guards merge calls with head-SHA checks, never runs `git pull`, and pushes via `HEAD:refs/heads/{branch-name}`; failed/unresolved PR worktrees are always preserved even when `Auto Cleanup = true`.
- **Tracker API rate limits and merge conflicts** → Per-pair sequential handling naturally paces API calls; single-PR failures and merge conflicts are isolated and reported without halting the batch.

## Migration Plan

All new `#### Review` keys are optional and default to conservative values matching ADR-0039. Existing repositories without the new keys continue working immediately: environments without `claude` CLI auto-fall back to `Gemini Carbon (High)` with a visible warning (zero duplicate re-run when `carbon-then-claude-code` Phase 2a already verified `current_head_sha`), and `sdd-review --no-merge` / `--dry-run` retain their existing safety semantics. Implementation updates (Stories `#41`–`#44`) touch `skills/sdd-review/SKILL.md`, `skills/sdd-work/SKILL.md`, `references/review-bug-catcher.md`, `references/antigravity-runtime.md`, `references/shared-patterns.md`, `references/loop-telemetry.md` (adding `"carbon-then-claude-code"` and newly-opened-PR `head_sha_at_iteration_start` wording), `references/loop-primitives.md` (updating `round_budget_usd`, conservative timeout charging, share-exhausted vs per-round-cap `error_max_budget_usd` in `record_claude_cli_cost` / `evaluate_cost_stop`, capped solo retry, and `$0`-rate unconfigured in-harness eligibility), `scripts/sdd-bug-catcher.py`, `scripts/sdd-telemetry.py` (adding `"carbon-then-claude-code"` to `VALID_BUG_CATCHER_BACKENDS`), and `evals/`.

## Open Questions

- Should `sdd-review` expose a `--no-ripple-recheck` escape hatch for pure-formatting Stage 2 fixes, or is keeping the conditional check automatic preferable?
- Should a future ADR explore Antigravity's local `ConversationService` (`CreateConversation`) to draw on Antigravity-bundled Claude Opus quota once its programmatic model-slug contract is verified stable?
