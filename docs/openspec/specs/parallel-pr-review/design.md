# Design: Parallel PR Review and Response

## Context

`sdd-review` closes the SDD spec-to-merge pipeline by reviewing, fixing, and merging PRs produced by `sdd-work` (or targeted explicitly by PR number). ADR-0010 introduced adaptive reviewer-responder pairs, worktree reuse, round-robin distribution, and automatic epic closure, capped at a single review-response round. Later ADRs layered Antigravity-native runtime conventions (ADR-0038), conflict-marker gating (ADR-0017 / SPEC-0015), `qmd` missing-reference checks and Tier 1/4 sync (ADR-0024 / ADR-0026 / SPEC-0019), and constitution citation verification (ADR-0037).

ADR-0039 reshapes the reviewer half of `sdd-review` after four recurring classes of substantive bugs slipped past single-pass review: (1) unverified CLI flags and runtime/tool contracts, (2) shell, OS, and git-topology traps, (3) silent false negatives and parser/boundary edge cases, and (4) auth/API edge cases plus cross-artifact ripple omissions. This design aligns SPEC-0009 with Antigravity-native runtime conventions, v5 `qmd` requirements, and ADR-0039's two-stage cold-context review pipeline. See ADR-0010, ADR-0037, ADR-0038, ADR-0039, and SPEC-0009.

## Goals / Non-Goals

### Goals
- Separate mechanical SDD governance rituals (Stage 1, cheap `flash` tier) from SDD-free adversarial bug catching (Stage 2, frontier tier) so neither dilutes the other
- Guarantee fresh cold context for both reviewer roles across every PR and every round — including single-issue (`N == 1`) `sdd-work` Post-PR Chains
- Provide cross-model and cross-harness diversity via headless `claude -p --model opus --effort high`, with policy-gated fallback to `Gemini Carbon (High)`
- Iterate both stages to convergence up to `Max Rounds` (default `10`), passing only a concise declined-item digest across Stage 2 rounds, and pause for human input at the round cap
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

**Choice**: Resolve `{pr-worktree-path}` **before Stage 1 Round 1** by first rejecting cross-repository fork PRs (before any fetch, preventing fork branch-name collisions such as `main`), then running `git -C {lead-workspace} fetch origin +refs/heads/{branch-name}:refs/remotes/origin/{branch-name}` and verifying `remote_head_sha` equals `{expected-head-sha}` (initialized to the PR's discovered head SHA `headRefOid` / `.head.sha` / `.diff_refs.head_sha` on initial pre-Stage-1 resolution and updated to the pushed commit SHA after each Responder push, catching post-CI pushes and missing refs), then inspecting `git -C {lead-workspace} worktree list --porcelain` without ever running global `git worktree prune` (using single-entry `git worktree remove --force {target_path}` only when `{target_path}` is `prunable`, not `locked`, `detached` or attached to `refs/heads/{branch-name}`, missing on disk, and its registered `HEAD` has zero unpushed commits vs `refs/remotes/origin/{branch-name}`; preserving `prunable`-on-disk, unreadable/unpushed `prunable`, `locked`-missing, unregistered, or wrong-branch `{target_path}` entries untouched and holding as `needs-human`), and finally reusing `{lead-workspace}` on `sdd-work` `N == 1` in-place checkouts, reusing `{target_path}` (after confirming `git -C {target_path} rev-parse --show-toplevel` equals resolved `{target_path}`), adding a worktree with `-B` if absent, or using `git worktree add --detach` if the branch is already checked out in any other worktree `W` (`W != {lead-workspace}` and `W != {target_path}`, without inspecting `W`'s working-tree status). Before **any** `merge --ff-only`, `checkout --detach`, or `worktree add -B`: **always** verify empty `git status --porcelain -unormal` (exit `0`) and no active git sequencer operation (`rebase-merge`, `rebase-apply`, `MERGE_HEAD`, `CHERRY_PICK_HEAD`, `REVERT_HEAD`, `BISECT_LOG` under `git rev-parse --git-dir`) on `{lead-workspace}` (Case 1) or `{target_path}` (Case 2), even when `HEAD == {remote_head_sha}`; skip only `rev-list`, collision check, and sync command when `HEAD == {remote_head_sha}`. Otherwise (`HEAD != {remote_head_sha}`), check `rev-list --count refs/remotes/origin/{branch-name}..HEAD == 0` (detached Case 2 checks `{target_path}`'s own `HEAD`; a pre-force-push diverged `HEAD` holds untouched as `needs-human`) AND newly-added tracked paths (`diff --name-only --no-renames --diff-filter=A HEAD {remote_head_sha}`) for existing/ignored local file collisions, then run `merge --ff-only --no-overwrite-ignore` (attached) or `checkout --detach --no-overwrite-ignore` (detached) with **no `reset --hard` fallback**; in Cases 3–4 check `..refs/heads/{branch-name} == 0` when the local ref exists. Treat any non-zero guard, sync, or `git worktree add` exit (never retrying `worktree add` with `--force`) as a failure; if dirty, colliding, ahead/diverged, or failed, preserve the worktree/ref untouched, apply `needs-human-follow-up`, and halt with `review_outcome: "needs-human"`. Target `{pr-worktree-path}` explicitly in Stage 1 and Stage 2 prompts (because Antigravity `Workspace: "inherit"` starts in `{lead-workspace}`), run Stage 2 strictly as a read-and-probe analyzer emitting structured JSON (`verdict`, `findings[]`), verify empty `git status --porcelain -unormal` and `pre_local_head_sha == pre_remote_head_sha == {expected-head-sha}` (parsing `ls-remote` as the bare first-field SHA of the exact `refs/heads/{branch-name}` line, plus `pre_branch_ref_sha` when attached) **immediately before** each Stage 2 run (halting untouched as `needs-human` without launching Stage 2 on failure), verify pre/post local `HEAD`, local branch ref, and fresh `ls-remote` bare SHAs **plus** `git status --porcelain -unormal` immediately afterward across all backends **before** envelope `subtype` classification (so integrity holds take precedence over `error_max_budget_usd` while still returning `total_cost_usd`; reverting uncommitted probe residue via `reset --hard` + `clean -ffd` and re-verifying empty `status --porcelain -unormal` only in plugin-managed `{target_path}` worktrees under Cases 2–4 that are exclusively owned by `sdd-review` during active Stage 2 execution and passed the pre-run cleanliness check, while never running `reset --hard` or `clean` on `{lead-workspace}` in Case 1 or on any non-zero status exit — discarding the verdict, preserving `{lead-workspace}` untouched, and holding as `needs-human` with cumulative counters preserved), and allow up to `Max Pairs` concurrent Stage 2 runs isolated by worktree (with single-lead budget ownership and reserved per-run dollar shares).
**Rationale**: Stage 1 ripple analysis and Stage 2 empirical probing both need the PR HEAD tree on disk, not the lead's `main` checkout. Four-case worktree resolution prevents git's `"already used by worktree"` failure when `sdd-work` reused a linked worktree. Keeping tracker submission in the `sdd-review` lead ensures identical Bug Catcher prompts across Claude Code and Carbon fallback.
**Alternatives considered**:
- Bug Catcher posts directly to GitHub/GitLab/Gitea: Leaks tracker API quirks and bot `HTTP 422` rules into the SDD-free analyzer prompt
- Serializing Stage 2 across pairs: Sacrifices pair parallelism when each PR already has its own isolated worktree
- Inspecting only the diff without a worktree checkout: Blocks reading callers/callees and dynamic local probing

### 3. Headless Claude Code (Opus, High effort) primary with policy-gated `Gemini Carbon (High)` fallback

**Choice**: Default Stage 2 to `claude -p --model opus --effort high --output-format json --json-schema '<verdict-schema>' --no-session-persistence --safe-mode --allowedTools "Read,Grep,Glob,Bash" --disallowedTools "Edit,Write,NotebookEdit,WebFetch,WebSearch,<mutating git & gh/glab/tea rules>"` (full rule list in `spec.md`; `git worktree` denies only mutating subcommands `add/remove/prune/move`; evaluates `Deny > Ask > Allow`, backed by non-destructive pre/post local & remote HEAD SHA checks) plus `--max-budget-usd <remaining_share_usd>` under any active `--loop` budget when `max_dollars > 0` (`remaining_share_usd = reserved_share_usd - chain_spent_usd`, where `reserved_share_usd = available_dollars / k` is managed solely by the top-level loop lead; if `<= 0` before launching a round, halt immediately and return `"interrupted"`). Timeout is enforced via Python `subprocess.run` (`Bug Catcher Timeout Minutes = 15`). Expected deny-list refusals matching `--disallowedTools` are recorded in the report while keeping a valid verdict; only unexpected `permission_denials` (outside `--disallowedTools`), `is_error`, `subtype != "success"`, or missing `structured_output` are rejected as runtime errors (never accepting `"CLEAN"` on exit `0`). Map `error_max_budget_usd` (or `remaining_share_usd <= 0`) to `review_outcome: "interrupted"` returned to the top-level lead (nested `sdd-review` never touches `work.budget.json` or `work.lock`; `cost_budget` fires when global `dollars_estimate >= max_dollars` or a solo `k == 1` run hit the cap). Under `ask-on-error`, auto-fall back to `Gemini Carbon (High)` when `claude` is absent, prompt interactively (or apply `needs-human-follow-up` with `gates[]` `answer: "hold"` in unattended `--loop`) when installed `claude` fails; under `never`, apply `chain-failed-pre-autofix` and return `review_outcome: "errored"`.
**Rationale**: Antigravity's `invoke_subagent.Model` enum does not currently expose Claude models, so a Gemini or Orchestrator parent cannot cross-spawn an in-harness Claude Opus subagent. Invoking `claude -p` headlessly delivers cross-model and cross-harness diversity. Differentiating "not installed" (smooth auto-fallback) from "installed but broken" (explicit visibility) prevents silently masking auth expiry, quota exhaustion, or misconfiguration while keeping zero-config installs functional.
**Alternatives considered**:
- Always auto-fallback on any failure: Silently masks expired auth or exhausted Claude Code quota
- Hard-fail when `claude` is absent: Breaks users running purely inside Antigravity without Claude Code CLI

### 4. Multi-round convergence (`1..Max Rounds`), declined-item digest, and bounded ripple check

**Choice**: Allow both Stage 1 and Stage 2 to iterate up to `Max Rounds` (default `10`, overridable via `--max-rounds N`) using a fresh cold reviewer instance each round. Pass a stage-scoped declined-item digest (`file:line` or artifact ID + 1–2 sentence factual rebuttal) on Round `k > 1` for **both** Stage 1 and Stage 2 (hard non-waivable checks excluded). Pause at Round `Max Rounds` (defaulting to `needs-human-follow-up` with `gates[]` `answer: "hold"` in unattended `--loop`). Track `stage1_approved_sha` and `stage2_approved_sha`: skip the post-Stage-2 ripple check whenever `current_head_sha == stage1_approved_sha`; when commits were pushed, run at most `2` post-Stage-2 `flash` ripple passes (only edits strictly matching `Passive Doc Globs` are exempt from re-running Stage 2 on pass `2`; edits to `skills/**`, `references/**`, or code/scripts/tests/config trigger at most `1` re-entry into Stage 2 continuing cumulative `bug_catcher_rounds`).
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
    BE -->|"remaining_share &lt;= 0"| CostStop["Return interrupted (cost_budget / slice)"]
    BE -->|"claude-code &amp; ready"| Opus["claude -p (Opus, High, JSON, scoped deny, reserved $, timeout)"]
    BE -->|"claude-code absent (never)"| Err["Return errored (+ label)"]
    BE -->|"claude-code absent (fallback)"| FallWarn["Warn + fallback_reason: claude-cli-absent"]
    BE -->|"carbon"| Carbon["invoke_subagent: Gemini Carbon (High)"]
    FallWarn --> Carbon
    BE -->|"inherit"| Inherit["invoke_subagent: inherit"]

    Opus --> CleanWT{"Post-Stage-2 SHAs unchanged &amp; status/cleanup OK?"}
    Carbon --> CleanWT
    Inherit --> CleanWT
    CleanWT -->|"SHA drift / Case 1 dirty / status or cleanup fail"| Human
    CleanWT -->|"Pass"| Env{"Envelope / verdict"}
    Env -->|"error_max_budget_usd"| CostStop
    Env -->|"Runtime error / unexpected denials (never)"| Err
    Env -->|"Runtime error / unexpected denials (always)"| SetCarbon["Set active backend = carbon (round or run) + fallback_reason"]
    SetCarbon --> PreS2
    Env -->|"Runtime error / unexpected denials (ask)"| ErrMode{"Interactive?"}
    ErrMode -->|"No (--loop)"| Human
    ErrMode -->|"Yes"| AskErr["Ask User (Carbon / retry / hold)"]
    AskErr -->|"Carbon"| SetCarbon
    AskErr -->|"Retry Claude"| PreS2
    AskErr -->|"Stop / hold"| Human
    Env -->|"Valid structured_output"| S2Ok{"Stage 2 CLEAN?"}
    S2Ok -->|"BUGS_FOUND, round &lt; Max"| S2Fix["Lead posts -> Responder fixes + CI (&lt;= 2) + Digest (reset per-round fallback)"]
    S2Fix --> PreS2
    S2Ok -->|"BUGS_FOUND, round == Max"| S2Gate["Ask User (continue +5 / hold / merge anyway)"]
    S2Gate -->|"Continue"| S2Fix
    S2Gate -->|"Needs human / hold"| Human
    S2Gate -->|"Merge anyway"| Pushed

    S2Ok -->|"Yes (0 bugs)"| Pushed{"HEAD != stage1_approved_sha?"}
    Pushed -->|"No (0 commits)"| MergeGate{"--no-merge or BLOCKED?"}
    Pushed -->|"Yes (pass &lt;= 2)"| Ripple["Final cold Stage 1 ripple check (flash)"]
    Ripple --> RipOk{"Ripple clean?"}
    RipOk -->|"Yes"| MergeGate
    RipOk -->|"Passive doc only (pass &lt; 2)"| Ripple
    RipOk -->|"Non-passive edit (re-entry &lt; 1 &amp; cum &lt; Max)"| PreS2
    RipOk -->|"Cap reached"| Human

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
    participant Catcher as Stage 2 Bug Catcher (Opus High / Carbon High)
    participant Responder as Responder ({pr-worktree-path})
    participant Tracker as Tracker API (GH / GL / Gitea)

    Lead->>Tracker: Conflict-marker gate + Entry CI gate (wait &lt;= CI Wait Min)
    Lead->>Lead: Tier 4 sync + resolve {pr-worktree-path} (reuse / add / --detach)
    loop Stage 1 rounds 1..Max Rounds
        Lead->>Ritual: Cold diff, {pr-worktree-path}, specs, ADRs, constitution, qmd refs, digest
        Ritual-->>Lead: Ritual/ripple findings or CLEAN
        opt Blocking findings
            Lead->>Tracker: Post Stage 1 review (COMMENT header if same-author/bot)
            Lead->>Responder: Fix findings, push, reply, post-push CI (&lt;= 2)
            Responder-->>Lead: Updated HEAD SHA + declined digest + CI green
        end
    end

    loop Stage 2 rounds 1..Max Rounds (cumulative)
        Lead->>Catcher: Fresh cold SDD-free prompt + {pr-worktree-path} + supporting specs/ADRs + digest
        Catcher-->>Lead: JSON verdict (CLEAN or BUGS_FOUND + findings[] + cost)
        Lead->>Lead: Verify pre/post local/remote SHAs + status --porcelain clean
        opt BUGS_FOUND
            Lead->>Tracker: Post Bug Catcher findings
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
- **Bug Catcher Backend**: claude-code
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
- **Dynamic probes or unauthorized commands during Stage 2** → Scoped `--disallowedTools` blocks mutating `git` subcommands (leaving read-only `git worktree list` allowed), `WebFetch`/`WebSearch`, and tracker CLIs (`Deny > Ask > Allow`; expected deny-list hits are recorded without voiding a valid verdict). Mandatory **pre-Stage-2** verification requires empty `git status --porcelain -unormal` (exit `0`) and `pre_local_head_sha == pre_remote_head_sha == {expected-head-sha}` (bare first-field SHA of the exact `refs/heads/{branch-name}` `ls-remote` line, plus `pre_branch_ref_sha` when attached), halting untouched as `needs-human` before launching Stage 2 on any mismatch or dirty tree; mandatory post-run verification of local `HEAD`, local branch ref, fresh `ls-remote` bare SHA, and `git status --porcelain -unormal` across all backends runs **before** envelope `subtype` classification (so integrity holds take precedence over `error_max_budget_usd` while still returning `total_cost_usd`) and discards any verdict on SHA drift **without resetting, moving refs, force-pushing, or running `git clean`** (leaving everything as-is, reporting before/after SHAs, and holding as `needs-human` with cumulative counters preserved). When all SHAs match and `status --porcelain -unormal` is non-empty (or exits non-zero), Case 1 (`{pr-worktree-path}` resolves to `{lead-workspace}`, or any failed status check) MUST NOT run `reset --hard` or `clean` — it discards the verdict without falling back, leaves `{lead-workspace}` untouched, reports the dirty files (or status failure), and holds as `needs-human` (preserving cumulative counters) — whereas plugin-managed `{target_path}` worktrees (Cases 2–4, owned exclusively by the active `sdd-review` pipeline during Stage 2 execution — concurrent user/agent editing inside `{target_path}` during Stage 2 is unsupported — and verified clean immediately before Stage 2) revert uncommitted probe residue via `reset --hard` + `clean -ffd` (never `-x`) and re-verify empty `status --porcelain -unormal` afterward (holding as `needs-human` if cleanup exits non-zero or leaves residue).
- **Looping forever on disputed findings** → Defect-only threshold, declined-item digest on Round `k > 1`, and the Round-`Max Rounds` (`10`) user escalation valve bound every PR.
- **Worktree drift, fork collisions, or uncommitted/unpushed state** → Lead rejects cross-repository forks before fetching, verifies `remote_head_sha` equals `{expected-head-sha}` (discovered SHA initially; pushed SHA after Responder commits), never runs global `git worktree prune` (removing only a missing `prunable` `{target_path}` that is `detached` or attached to `refs/heads/{branch-name}` with zero unpushed registered `HEAD` commits via `worktree remove --force` and holding `prunable`-on-disk, unreadable/unpushed `prunable`, `locked`-missing, unregistered, or wrong-branch paths untouched), verifies `rev-parse --show-toplevel` matches resolved `{target_path}` in Case 2, fetches with `+refs/heads/...`, guards **every** `merge --ff-only`, `checkout --detach`, and `worktree add -B` by **always** checking empty `git status --porcelain -unormal` (exit `0`) in Cases 1–2 even when `HEAD == {remote_head_sha}` (skipping only `rev-list`, collision check, and sync command when SHAs match), and otherwise checking `rev-list --count refs/remotes/origin/{branch-name}..HEAD == 0` and added-path collisions against existing/ignored local files (`diff --name-only --no-renames --diff-filter=A HEAD {remote_head_sha}`) before `merge --ff-only --no-overwrite-ignore` / `checkout --detach --no-overwrite-ignore` with **no `reset --hard` fallback** (detached Case 2 checking its own `HEAD`; pre-force-push diverged `HEAD` holds untouched) or `..refs/heads/{branch-name} == 0` when local ref exists in Cases 3–4 (without inspecting external `W`'s working-tree status; treating any non-zero guard, sync, or `git worktree add` exit — never retrying with `--force` — as a failure, preserving dirty, colliding, or unpushed/diverged worktrees/refs untouched, and halting as `needs-human`), never runs `git pull`, and pushes via `HEAD:refs/heads/{branch-name}`; failed/unresolved PR worktrees are always preserved even when `Auto Cleanup = true`.
- **Tracker API rate limits and merge conflicts** → Per-pair sequential handling naturally paces API calls; single-PR failures and merge conflicts are isolated and reported without halting the batch.

## Migration Plan

All new `#### Review` keys are optional and default to conservative values matching ADR-0039. Existing repositories without the new keys continue working immediately: environments without `claude` CLI auto-fall back to `Gemini Carbon (High)` with a visible warning, and `sdd-review --no-merge` / `--dry-run` retain their existing safety semantics. Implementation updates `skills/sdd-review/SKILL.md`, `skills/sdd-work/SKILL.md`, `references/antigravity-runtime.md`, `references/shared-patterns.md`, `references/loop-telemetry.md`, `scripts/sdd-telemetry.py`, and `evals/`.

## Open Questions

- Should `sdd-review` expose a `--no-ripple-recheck` escape hatch for pure-formatting Stage 2 fixes, or is keeping the conditional check automatic preferable?
- Should a future ADR explore Antigravity's local `ConversationService` (`CreateConversation`) to draw on Antigravity-bundled Claude Opus quota once its programmatic model-slug contract is verified stable?
