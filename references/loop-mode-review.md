<!-- Governing: ADR-0028 (/loop Autonomous Mode for sdd-work and sdd-review), ADR-0010 (Parallel PR Review and Response Skill), ADR-0038 (Antigravity-Native Port), ADR-0039 (Two-Stage PR Review — Cheap SDD Ritual Gate and Iterative Cold-Context Bug Catcher), SPEC-0020 REQ "Bounded Review Pipeline Preservation per Loop Iteration" -->

# sdd-review Loop Mode Reference

Load this reference on demand from `skills/sdd-review/SKILL.md` **only** when the user's request includes `--loop`, `--resume`, `--status`, or `--cancel`. Standard single-shot review runs without those flags must not load this file and create no `.sdd/loop/` lock or budget files.

## Loop Mode (autonomous)

<!-- Governing: ADR-0028 (/loop Autonomous Mode for sdd-work and sdd-review), ADR-0010 (Parallel PR Review and Response Skill), ADR-0038 (Antigravity-Native Port), ADR-0039 (Two-Stage PR Review Ritual and Bug Catcher), SPEC-0020 REQ "Loop Mode Opt-In", REQ "CLI Surface for Loop Controls", REQ "Terminal-PR Stop (Condition #2)", REQ "Iteration Budget Stop (Condition #3)", REQ "PR-Touch Budget Stop (Condition #4)", REQ "Wall-Clock Budget Stop (Condition #5)", REQ "Repeated-Failure Stop (Condition #6)", REQ "User Interrupt Stop (Condition #8)", REQ "Lockfile Contention Skip (Condition #9)", REQ "Prior-Gate-Stop Honor (Condition #10)", REQ "qmd-Unreachable Stop (Condition #11)", REQ "Cost Budget Stop (Condition #12)", REQ "Concurrency Invariants for /sdd:review", REQ "Ambiguous-Acceptance-Criteria Gate", REQ "Budget-Escalation Gate (80% Threshold, Multi-Budget Batching)", REQ "Post-Feedback-Merge Gate", REQ "Force-Unlock Gate", REQ "Repeated-Failure Gate", REQ "Gates Are Not Debounced Across Iterations", REQ "Budget Schema and Persistence", REQ "Budget Schema — comments_pushed Definition", REQ "Telemetry Schema", REQ "Resume Contract", REQ "Resume Contract Reconciliation", REQ "Single-PR Review Loop Semantics", REQ "Bounded Review Pipeline Preservation per Loop Iteration", REQ "Final Report on Stop" -->

When `sdd-review` is scheduled via Antigravity's `schedule` tool (one-shot timer or cron expression) with the `--loop` flag (e.g. `sdd-review --loop` or `sdd-review --loop --pr 142`), the skill enters autonomous mode and follows the contract below on every tick. Without `--loop`, the skill behaves exactly as `skills/sdd-review/SKILL.md` specifies and creates **no** `.sdd/loop/` artifacts (per SPEC-0020 REQ "Loop Mode Opt-In").

`schedule` triggers ticks; everything inside a tick is `sdd-review`'s concern. **ADR-0039's bounded two-stage convergence pipeline is preserved per PR per loop tick**: each `sdd-review` invocation executes at most **one** bounded two-stage pipeline per non-deferred PR (Stage 1 `1..effective_max_rounds` gating Stage 2 per-phase caps, plus at most `2` conditional post-Stage-2 ripple passes and `1` non-passive code re-entry per SPEC-0009), and standalone `sdd-review --loop` MUST NOT start a second pipeline on the same PR within the same tick — with the sole exception of at most one same-tick solo retry on a concurrent `k > 1` partial-slice `"interrupted"` PR when global budget remains (per SPEC-0020 REQ "Bounded Review Pipeline Preservation per Loop Iteration"). When nested inside `sdd-work --loop`'s Post-PR Chain, `sdd-review` obeys the same per-round budget/wall-clock checks and MUST return structured deltas rather than touching `work.budget.json` or `work.lock`.

### CLI surface

When `--loop` is set, `sdd-review` accepts the following loop-control flags alongside its standard review pipeline flags (per SPEC-0020 REQ "CLI Surface for Loop Controls" and `skills/sdd-review/SKILL.md` Step 1). Budgets are inclusive **across the entire loop run**, not per-iteration.

| Flag | Default | Purpose |
|------|---------|---------|
| `--loop` | off | Opt into autonomous mode |
| `--max-iterations N` | 5 | Iteration ceiling across the run |
| `--max-prs N` | 20 | Distinct-PR ceiling across the run (inactive in single-PR mode — see "Single-PR Review Loop Semantics") |
| `--max-minutes N` | 60 | Wall-clock ceiling across the run |
| `--max-dollars N` | 25 | Dollar-cost ceiling; `0` disables condition #12 (estimate still tracked) |
| `--lock={skip\|wait\|force}` | `skip` | Concurrency mode on lockfile contention |
| `--resume` | off | Recover state from `review.history.jsonl` (counters from latest active-run loop record; `tracked_prs[]` from latest active-run post-Step-5/6 loop record) |
| `--budget-file PATH` | `.sdd/loop/review.budget.json` | Override the budget-file location |
| `--lease-minutes N` | 30 | Lockfile lease TTL (size longer than the longest expected single blocking step; per `references/loop-primitives.md`) |
| `--pr N` | none | Single-PR watch mode — see "Single-PR Review Loop Semantics" below |
| `--pairs N` | `2` (`Review > Max Pairs`) | Max concurrent reviewer-responder pairs (`k`) |
| `--backend {carbon-then-claude-code\|claude-code\|carbon\|inherit}` | `carbon-then-claude-code` (`Review > Bug Catcher Backend`) | Stage 2 Adversarial Bug Catcher backend (per `references/review-bug-catcher.md`) |
| `--max-rounds N` | `10` (`Review > Max Rounds`) | Per-stage round cap for Stage 1 and Phase 2a / single-phase Stage 2 |
| `--opus-max-rounds N` | `3` (`Review > Bug Catcher Opus Max Rounds`) | Phase 2b Opus round cap under `carbon-then-claude-code` (`>= 1`; ignored on single-phase backends) |
| `--max-round-usd X` | `5.00` (`Review > Bug Catcher Max Round USD`) | Per-round `--max-budget-usd` cap under `--loop` (`min(effective_max_round_usd, remaining_share_usd)`; `0` disables per-round cap) |
| `--bug-catcher-timeout N` | `15` (`Review > Bug Catcher Timeout Minutes`) | Per-invocation `claude -p` wall-clock timeout in minutes |
| `--ci-wait-minutes N` | `10` (`Review > CI Wait Minutes`) | Bounded wait ceiling for pending CI before returning `blocked-ci` |

Stage 2 fallback policy is configured in the active project memory file under `#### Review > Bug Catcher Fallback` (`ask-on-error` default, `always`, or `never`) — there is no `--fallback` CLI flag.

The first write of `review.budget.json` records the active ceilings (per `{plugin-root}/references/loop-primitives.md` § First-write rule) so a later `--resume` cannot silently widen them.

### Per-tick flow

Standalone `sdd-review --loop` is the **single writer** of `review.lock`, `review.budget.json`, and `review.history.jsonl`. Subagents, responders, and nested `sdd-review` calls inside `sdd-work --loop`'s Post-PR Chain MUST return structured cost, counter, and telemetry deltas and MUST NOT write `budget.json`, append `history.jsonl`, or acquire/renew/release `.sdd/loop/*.lock`.

Each standalone tick follows this canonical flow:

1. **Acquire lease lockfile** at `{sdd-root}/.sdd/loop/review.lock` per `{plugin-root}/references/loop-primitives.md` § Acquisition flow (`lease_expires_at` heartbeat/lease check; skip / wait / force per `--lock`). Renew the lease atomically immediately before and after every blocking step (review rounds, `claude -p` calls, subagent fan-out).
2. **Read budget** from `{sdd-root}/.sdd/loop/review.budget.json`; on first write, initialize ceilings, `started_at`, and `rate_table_source`. Prefer `run_workflow` with `with_budget(max_tokens=..., max_agents=..., max_seconds=...)` for multi-iteration runs.
3. **Evaluate stop conditions on entry** (see "Stop conditions" below). Any matching condition halts the loop (cancel any active recurring `schedule` task via `manage_task`), writes the final telemetry line (`outcome: "halted"`, which may carry empty `tracked_prs: []` — skipped by `--resume` because `iterations_used` did not increment), emits the final report, and releases `review.lock` via owner-checked `release_lock("review", owner_id)`.
4. **Run the gate block** (see "Gates" below — all gates are re-evaluated on every tick).
5. **Discover or fetch the target PR(s)** — `skills/sdd-review/SKILL.md` Steps 3–5 run scoped to either the discovered PR set (multi-PR mode) or the single PR named by `--pr` (single-PR mode). Each PR runs Step 3a conflict-marker gate and Step 3b entry CI gate when its pair starts (CI mid-flight returns `review_outcome: "blocked-ci"`, NOT lock contention).
6. **Apply the head-SHA concurrency invariant via latest-record-per-PR lookup** (see below) — for each PR `#N`, scan `review.history.jsonl` for the **most recent record containing PR `#N`** (NOT solely `line[-1]`, because `skipped_lock` ticks carry an empty `tracked_prs[]`). Defer PRs whose unchanged remote HEAD is not eligible for re-admission; re-admit `"blocked-ci"`, `"interrupted"`, and `"needs-human"`/`"errored"` PRs whose hold label was removed by a human. **Carry forward** every skipped or deferred open PR's `tracked_prs[]` entry preserving all six ADR-0039 review telemetry fields (all-or-none).
7. **Reserve per-run dollar shares and run the bounded two-stage pipeline** for each non-deferred PR — execute at most one bounded two-stage convergence pipeline per PR per tick (Stage 1 gating Stage 2, bounded ripple check; per `references/review-bug-catcher.md` and "Bounded Review Pipeline Preservation per Loop Iteration" below). When `max_dollars > 0`, let `launching_pairs` be the count of idle pairs concurrently receiving a new share in this dispatch (since `in_flight_reserved_dollars` already deducts running siblings), initialize in-memory `spent_dollars = dollars_estimate ?? 0.0`, and reserve equal shares `reserved_share_usd = available_dollars / launching_pairs` (`available_dollars = max(0.0, max_dollars - spent_dollars - in_flight_reserved_dollars)`); **immediately as each PR pipeline settles**, unconditionally release `in_flight_reserved_dollars -= reserved_share_usd` and update `spent_dollars += chain_spent_usd`, but assign `dollars_estimate` (and promote `rate_table_source` away from `"none"`) **only** when a verified cost source reported or charged spend on that PR (or `rate_table_source != "none"` already) — keeping `dollars_estimate: null` and `dollars_this_iter: null` while `rate_table_source == "none"` and no cost source ran. Perform this settlement before dispatching the pair's next PR (computing fresh `available_dollars = max(0.0, max_dollars - spent_dollars - in_flight_reserved_dollars)`), evaluating post-settle `cost_budget` (`dollars_estimate is not None and dollars_estimate >= max_dollars`), or computing solo-retry `--max-budget-usd min(effective_max_round_usd, max_dollars - spent_dollars)`. When `max_dollars == 0`, skip share reservation and pass `--max-budget-usd <effective_max_round_usd>` only when `effective_max_round_usd > 0` (omitting when both are `0`). Re-evaluate Condition #5 (`minutes_elapsed >= max_minutes`) and, when `max_dollars > 0`, Condition #12 (`(dollars_estimate is not None and dollars_estimate >= max_dollars)` or `remaining_share_usd <= 0` for `claude -p` or rated in-harness rounds) **before every Stage 1 and Stage 2 round**. On a partial-slice `"interrupted"` (`reserved_share_usd < max_dollars - spent_dollars_at_launch`, post-run integrity passed) with remaining global budget after siblings settle, the lead MAY execute at most one solo retry with `--max-budget-usd min(effective_max_round_usd, max_dollars - spent_dollars)` (or full `max_dollars - spent_dollars` if `effective_max_round_usd == 0`), or leave the PR open/unmerged for next-tick drain without ending the loop.
8. **Before merging a converged PR with green CI** — check `mergeStateStatus`, evaluate the **Post-Feedback-Merge** gate if human review comments were addressed since the prior iteration, and perform a **head-SHA-guarded merge** (`--match-head-commit` / `.head.sha` / `--sha`). On a race push, MUST NOT retry unguarded: post a note (and `glab mr revoke` on GitLab), leave the PR open/unmerged with `head_sha_at_iteration_end = {expected-head-sha}`, and return `review_outcome: "interrupted"`.
9. **Update budget** (standalone lead only) — reconcile final tick budget (releasing any remaining `in_flight_reserved_dollars` reservations when `max_dollars > 0`; conservatively charged `round_budget_usd` stays accounted for once in `chain_spent_usd` / `spent_dollars`); fold only **unsettled** dual-source spend deltas (all deltas when `max_dollars == 0`, plus any final `run_workflow` `tokens_used()` × `#### Loop Cost Rates` overhead not yet settled at Step 7 — never double-counting already-settled PR spend) into `dollars_estimate`, **promoting `rate_table_source`** whenever a source contributes spend (`"none"` → `"claude-cli-json"` or `"{memory-file} SDD config"`, upgrading to `"{memory-file} SDD config + claude-cli-json"` when both contribute). Increment `iterations_used`, `comments_pushed` (top-level + replies both count, per SPEC-0020 REQ "Budget Schema — comments_pushed Definition"), `merges_attempted`, and `agents_dispatched`. Aggregate `qmd` status **once per iteration**: if `>= 1` `qmd` query failed with `qmd-unreachable` this tick, increment `qmd_failures_consecutive` by at most `+1` (never resetting in that tick) and trip Condition #11 when `qmd_failures_consecutive >= 2`; reset to `0` **only** when `>= 1` `qmd` query executed and succeeded AND zero `qmd-unreachable` failures occurred this tick. Evaluate exit-time stop conditions #3 / #5 / #11 / #12 (and #4 in multi-PR mode).
10. **Emit telemetry** — append via `python3 {plugin-root}/scripts/sdd-telemetry.py append --skill review --record-json -` (piping the complete loop JSON object on stdin with `"mode": "loop"` — never bare CLI flags, which default to `"single-shot"` and zero out `prs_touched_this_iter` / `agents_dispatched_this_iter`) to `{sdd-root}/.sdd/loop/review.history.jsonl` (per `{plugin-root}/references/loop-telemetry.md`). Each reviewed or carried-forward `tracked_prs[]` entry MUST include all six ADR-0039 fields (`review_outcome`, `ritual_rounds`, `bug_catcher_rounds`, `bug_catcher_backend`, `fallback_reason`, `post_stage2_ripple_checked`) using canonical `bug_catcher_backend` values (`"carbon-then-claude-code"`, `"claude-code-opus-high"`, `"claude-code"`, `"gemini-carbon-high"`, `"inherit"`, `"skipped"`). Strictly **omit** `work`-only `chain_invoked`, top-level `review_outcome`, `respond_invoked`, `respond_invocation_status`, and per-PR `respond_invoked` / `respond_invocation_status` on `skill == "review"` lines. Emit the stdout status block.
11. **Release lockfile** via owner-checked `release_lock("review", owner_id)` (unlink only when `lock.owner_id == owner_id`) and allow `schedule` to trigger the next tick (unless a stop condition halted the loop).

### Stop conditions

Active stop conditions for `sdd-review --loop`. Note: condition #1 (backlog empty) and #7 (dependency cycle) are work-side-only.

| # | Condition | Behavior |
|---|-----------|----------|
| 2 | Target PR reaches a terminal state (merged, closed, or labeled with the project's configured do-not-merge label) — single-PR mode only | Halt with `"PR #{N} reached terminal state: {state}"`; cancel schedule, emit final report, release `review.lock`; do NOT schedule another tick (SPEC-0020 REQ "Terminal-PR Stop") |
| 3 | `iterations_used >= max_iterations` (entry-time check) | `stop_conditions_fired: ["iteration_budget"]` (SPEC-0020 REQ "Iteration Budget Stop") |
| 4 | `len(prs_touched) >= max_prs` — **inactive in single-PR mode** (see "Single-PR Review Loop Semantics") | `stop_conditions_fired: ["prs_touched_budget"]` for multi-PR mode (SPEC-0020 REQ "PR-Touch Budget Stop") |
| 5 | `minutes_elapsed >= max_minutes` (clock anchored at `started_at`, persists across `--resume`) — checked on tick entry **AND before every Stage 1 and Stage 2 round** | `stop_conditions_fired: ["wall_clock_budget"]`. **Nested** (`sdd-work --loop` Post-PR Chain): halt before next round, return `review_outcome: "interrupted"` + deltas without touching `work.lock` or `work.budget.json`. **Standalone**: stop new dispatches, drain in-flight sibling pairs, leave interrupted PRs unmerged with `review_outcome: "interrupted"`, write `review.budget.json` / `review.history.jsonl`, emit final report, release `review.lock` (SPEC-0020 REQ "Wall-Clock Budget Stop") |
| 6 | Same PR failed twice consecutively with the same root cause | Fire the **Repeated-Failure** gate (does NOT silently halt) (SPEC-0020 REQ "Repeated-Failure Stop") |
| 8 | User interrupt (Ctrl-C / session close / canceling the `schedule` task via `manage_task`) | Drain in-flight responder pushes, emit final report, release `review.lock`, no half-states (SPEC-0020 REQ "User Interrupt Stop") |
| 9 | Lockfile holds an active lease (`now_utc <= lease_expires_at`, or unparseable treated as active) under `--lock=skip` | Emit one-line skip note, append `outcome: "skipped_lock"` line (`tracked_prs: []`), do NOT increment counters (SPEC-0020 REQ "Lockfile Contention Skip"). `--lock=wait` blocks bounded by `max_minutes`; `--lock=force` fires the Force-Unlock gate. |
| 10 | Any prior `gates[]` entry recorded `answer == "stop"` | `"Loop already stopped at gate {name} in iteration {N}"`; emit final report, release `review.lock`; do NOT increment counters. Per-PR holds (`max-rounds-reached`, `bug-catcher-runtime-error`) record `answer: "hold"` (NEVER `"stop"`) — `answer: "hold"` holds **only that PR** and MUST NOT trigger #10 (SPEC-0020 REQ "Prior-Gate-Stop Honor") |
| 11 | qmd unreachable for **2 consecutive** iterations | Halt with the ADR-0024 remediation message (`stop_conditions_fired: ["qmd_unreachable"]`, evaluated once per iteration at Step 9); signal via stderr token `qmd-unreachable` OR exit code `EX_QMD_UNREACHABLE=78`; if `>= 1` `qmd-unreachable` occurred this tick, increment `qmd_failures_consecutive` by at most `+1` (never reset in that tick) and trip Condition #11 when `qmd_failures_consecutive >= 2`; reset to `0` **only** when `>= 1` `qmd` query executed and succeeded AND zero `qmd-unreachable` failures occurred (and reset to `0` on `--resume` when the prior run halted on `qmd_unreachable` or `qmd_failures_consecutive >= 2`) (SPEC-0020 REQ "qmd-Unreachable Stop") |
| 12 | `dollars_estimate != null && max_dollars > 0 && dollars_estimate >= max_dollars` (or unshared run share-exhausted `error_max_budget_usd` / `remaining_share_usd <= 0`) — checked on tick entry **AND before every Stage 1 and Stage 2 round** | `"Cost budget reached: \$X / \$Y"`, `stop_conditions_fired: ["cost_budget"]`. Dual-source: `claude-cli-json` `total_cost_usd` (or `usage` × `#### Loop Cost Rates`) and/or `run_workflow` `tokens_used()` × `#### Loop Cost Rates`; `--max-dollars 0` disables (details below; SPEC-0020 REQ "Cost Budget Stop") |

#### Condition #12 dual-source & per-round share mechanics

When `max_dollars == 0`, skip per-run share reservation and `max_dollars` checks completely; when `effective_max_round_usd > 0`, still pass `--max-budget-usd <effective_max_round_usd>` (`round_budget_usd = effective_max_round_usd`) to `claude -p` (omitting `--max-budget-usd` only when both `max_dollars == 0` and `effective_max_round_usd == 0`), conservatively folding `round_budget_usd` into `dollars_estimate` on no-envelope timeout or post-launch crash (excluding `claude-cli-absent` at `$0`), and classifying any `error_max_budget_usd` (exit `6`, integrity passed) **unconditionally as per-round cap** (`Bug Catcher Fallback`) without returning `"interrupted"` or firing `cost_budget`. When `max_dollars > 0` (per `references/loop-primitives.md` § Single-Writer Ownership & Per-Run Share Reservation):

- **Initialization & equal shares**: The top-level lead initializes in-memory `spent_dollars = dollars_estimate if dollars_estimate is not None else 0.0` (persisted `dollars_estimate` stays `null` until actual spend is recorded), computes `available_dollars = max(0.0, max_dollars - spent_dollars - in_flight_reserved_dollars)`, and reserves `reserved_share_usd = available_dollars / launching_pairs` across `launching_pairs` (idle pairs concurrently receiving a new share in that dispatch, since `in_flight_reserved_dollars` already deducts running siblings; tracking per-chain `chain_spent_usd` starting at `0.0`). Immediately as each PR pipeline settles, unconditionally release `in_flight_reserved_dollars -= reserved_share_usd` and update `spent_dollars += chain_spent_usd`, but assign `dollars_estimate` (and promote `rate_table_source` away from `"none"`) **only** when a verified cost source reported or charged spend on that PR (or `rate_table_source != "none"` already), keeping `dollars_estimate: null` and `dollars_this_iter: null` while `rate_table_source == "none"` and no cost source ran. Do this before next-PR wave reservation or post-settle `cost_budget` / solo-retry calculation.
- **Per-round cap**: Before every Stage 1 or Stage 2 round, compute `remaining_share_usd = reserved_share_usd - chain_spent_usd` and `round_budget_usd = min(effective_max_round_usd, remaining_share_usd)` (when `effective_max_round_usd > 0` [default `5.00`, `--max-round-usd X`], else `remaining_share_usd`). Pass `--max-budget-usd <round_budget_usd>` to `claude -p`.
- **Pre-round eligibility**: For `claude -p` rounds — and for in-harness rounds (`flash`, `Gemini Carbon (High)`, `inherit`) **when `#### Loop Cost Rates` is configured** — if `remaining_share_usd <= 0` or `(dollars_estimate is not None and dollars_estimate >= max_dollars)`, do NOT launch: halt and return `review_outcome: "interrupted"` plus deltas. When `#### Loop Cost Rates` is **NOT** configured, `$0`-rate in-harness rounds (including `Bug Catcher Fallback: always` Carbon fallback at `HEAD != carbon_clean_sha` and post-Stage-2 `flash` ripple checks) remain eligible while `(max_dollars == 0 or dollars_estimate is None or dollars_estimate < max_dollars)` and `minutes_elapsed < max_minutes`.
- **No-envelope conservative charging**: When `claude -p` was launched with `--max-budget-usd <round_budget_usd>` and exits without a parseable cost envelope (timeout or post-launch crash, excluding pre-exec `claude-cli-absent` at `$0`), conservatively charge `effective_round_cost_usd = round_budget_usd` (`cost_estimated_from_max_budget: true`, NOT reclaimed) against `chain_spent_usd` and `dollars_estimate` (including when `max_dollars == 0` and `effective_max_round_usd > 0`).
- **`error_max_budget_usd` split (when post-run SHA/status integrity passed)**:
  - **Share/loop budget exhausted (`max_dollars > 0 and round_budget_usd == remaining_share_usd`)**: Return `chain_spent_usd` / `total_cost_usd` and `review_outcome: "interrupted"` to the top-level lead (no runtime fallback even under `Bug Catcher Fallback: always`; no retry prompt; nested never writes `work.budget.json` or releases `work.lock`). On a **partial-slice** run (`reserved_share_usd < max_dollars - spent_dollars_at_launch` due to concurrent sibling reservation) with remaining global budget after siblings settle (`(dollars_estimate is None or dollars_estimate < max_dollars)` and `minutes_elapsed < max_minutes`), the lead MAY run at most one solo retry with `--max-budget-usd min(effective_max_round_usd, max_dollars - spent_dollars)` (full `max_dollars - spent_dollars` if `effective_max_round_usd == 0`), **or** leave any remaining `"interrupted"` PR open/unmerged for next-tick drain **without** firing `stop_conditions_fired` or ending the loop. Only when global `dollars_estimate >= max_dollars` or an **unshared** run (`reserved_share_usd == max_dollars - spent_dollars_at_launch`, zero sibling `in_flight_reserved_dollars` — including an unshared solo retry) hit share exhaustion: stop new dispatches, drain siblings, fire `cost_budget`, emit final report, and release `review.lock`.
  - **Per-round cap hit (`max_dollars == 0 or round_budget_usd < remaining_share_usd`)**: Charge `total_cost_usd` against `chain_spent_usd` and `dollars_estimate`; MUST NOT return `"interrupted"` or fire `cost_budget` while `max_dollars == 0 or dollars_estimate < max_dollars`. Follow `Bug Catcher Fallback` (`ask-on-error` `--loop` holds **only that PR** with `bug-catcher-runtime-error` `answer: "hold"`; `always` falls back to Carbon with `fallback_reason: "claude-round-budget-exceeded"`; `never` returns `review_outcome: "errored"` + `chain-failed-pre-autofix`).
- **Integrity-over-budget precedence**: If SPEC-0009's post-run SHA/status integrity check failed on that run, hold the PR as `review_outcome: "needs-human"` (applying `needs-human-follow-up` when reachable) while **still** returning reported `total_cost_usd` (or conservative `round_budget_usd`) and counter deltas so Condition #12 is still evaluated.

### qmd-unreachable detection protocol

Identical contract as `sdd-work --loop`. The wrapped skill signals qmd-unreachable using either of these signals (per SPEC-0020 REQ "qmd-Unreachable Stop"):

1. **Stderr sentinel**: a line on stderr containing the literal token `qmd-unreachable`
2. **Reserved exit code**: `EX_QMD_UNREACHABLE = 78`

The loop reads exit status first; on non-zero, scans stderr for the sentinel as a fallback. Aggregate `qmd` status **once per iteration** at Step 9 (never per PR detection): if `>= 1` `qmd` query in the iteration failed with `qmd-unreachable`, increment `qmd_failures_consecutive` by at most `+1` for the entire iteration (never resetting to `0` on a mixed tick) and trip Condition #11 with `stop_conditions_fired: ["qmd_unreachable"]` when `qmd_failures_consecutive >= 2`. Reset `qmd_failures_consecutive` to `0` **only** when `>= 1` `qmd` query executed and succeeded AND zero `qmd-unreachable` failures occurred in that iteration. On `--resume`, reset `qmd_failures_consecutive` to `0` when the prior run halted with `"qmd_unreachable"` in `stop_conditions_fired` (or restored `qmd_failures_consecutive >= 2`).

### Gates

All gates are re-evaluated **on every tick** (per SPEC-0020 REQ "Gates Are Not Debounced Across Iterations") — the skill MUST NOT cache or reuse a prior iteration's answer. Each invocation is captured verbatim in the iteration's `gates[]` array per `{plugin-root}/references/loop-telemetry.md`.

In interactive sessions, prompt via `ask_question` (or plain text for simple yes/no). In non-interactive / unattended `schedule` runs where no user response is available, take the conservative default (`skip`, `hold`, `no`, or `stop` as documented) and record it in `gates[]` rather than hanging.

The six iteration-entry / resume gates are:

| Gate | Trigger | Prompt template | Options |
|------|---------|-----------------|---------|
| **Ambiguous Criteria** | The PR's underlying issue lacks `### Acceptance Criteria` OR contains TBD/TODO markers | "Issue #{N} has ambiguous criteria. Skip, escalate, or proceed with my best interpretation?" | `skip`, `escalate`, `proceed`, `stop` |
| **Budget Escalation (80%)** | One or more active budgets cross 80% on this tick. **In single-PR mode**, the gate evaluates only `max_iterations`, `max_minutes`, and `max_dollars` and MUST NOT mention `prs_touched`. | "Approaching {budget(s)} ({used}/{total} each). Continue, raise ceiling(s), or stop?" | `continue`, `raise`, `stop` |
| **Post-Feedback Merge** | The responder addressed *human* review comments (login is not an agent identity) since the previous iteration AND the loop is about to merge | "Responder addressed human feedback on PR #{N}. Merge now or hold for human re-review?" | `merge`, `hold`, `stop` |
| **Force-Unlock** | `--lock=force` AND lockfile is present | "Force-unlock previous iteration's lock? This may corrupt in-flight work." | `yes`, `no`, `stop` |
| **Repeated Failure** | Same PR failed in two consecutive iterations with the same root cause | "Issue/PR #{N} failed twice with: {root-cause}. Skip, retry once more, or stop the loop?" | `skip`, `retry`, `stop` |
| **Resume-Divergence** (resume only) | A `tracked_prs[]` entry's `head_sha_at_iteration_end` does not match the live remote HEAD | "PR #{N} has diverged since the prior iteration crashed — re-attach, skip, or stop the loop?" | `re-attach`, `skip`, `stop` |

Note: **Backlog-Drift** is an `sdd-work --loop` gate; it does NOT fire on the review side.

#### Unattended per-PR hold gates (ADR-0039 — non-halting)

These two `gates[]` records apply strictly to individual PRs in unattended `--loop` runs. They MUST record `answer: "hold"` (**never** `"stop"` — `scripts/sdd-telemetry.py` rejects `"stop"` on both gates) so they hold **only that PR** without triggering Condition #10 or halting sibling PRs / subsequent ticks:

| `name` | Trigger | Action |
|--------|---------|--------|
| `max-rounds-reached` | Unresolved at the applicable cap: Stage 1 (`effective_max_rounds`), Stage 2 (Phase 2a / Phase 2b Carbon fallback `carbon_rounds >= effective_max_rounds`, Phase 2b Opus `opus_rounds >= effective_opus_max` [default `3`], or single-phase `bug_catcher_rounds >= effective_max_rounds`), or post-Stage-2 ripple pass/re-entry caps | Apply `needs-human-follow-up`, record `review_outcome: "needs-human"`, do NOT merge, log `gates[]` with `answer: "hold"` |
| `bug-catcher-runtime-error` | **Both** (a) Phase 2b / single-phase `claude -p` runtime error or per-round cap (`round_budget_usd < remaining_share_usd`) under `Bug Catcher Fallback: ask-on-error`, **and** (b) in-harness Stage 2 backends (Phase 2a Carbon, Phase 2b Carbon fallback, `carbon`, `inherit`) on explicit quota/unavailability/spawn error or persistent malformed JSON after max `1` cold retry | Apply `needs-human-follow-up`, record `review_outcome: "needs-human"`, do NOT merge or silently fall back / switch models (in-harness terminal halting attempt counts `+1`), log `gates[]` with `answer: "hold"` |

Under `Bug Catcher Fallback: never`, absent or failing `claude` CLI does **not** record `bug-catcher-runtime-error` `answer: "hold"`; instead, halt that PR with `review_outcome: "errored"` and apply `chain-failed-pre-autofix` (never `"needs-human"`).

#### Multi-budget batching (gate 80%)

When two or more budgets cross 80% in the same tick, the gate fires **once** with a combined message listing every tripped budget. When any budget reaches 100% in the same tick that another crosses 80%, the **100%-stop wins** (conditions #3 / #5 / #12 — and #4 in multi-PR mode) and the gate is suppressed.

In single-PR mode, the gate's combined message MUST NOT mention `prs_touched` regardless of `--max-prs` (per SPEC-0020 REQ "Single-PR Review Loop Semantics").

#### Why the Post-Feedback-Merge gate exists

Under ADR-0010 and ADR-0039, each `sdd-review` invocation runs at most one bounded review pipeline per PR. Across loop iterations, a sequence of approve → next-iteration could approximate "infinite review rounds" if the responder kept pushing fixes. The Post-Feedback-Merge gate preserves bounded per-iteration review governance by inserting a human-mediated checkpoint whenever **human** review comments (not sibling-agent reviewer comments) have been addressed, ensuring the loop never silently merges work that humans expected to re-review.

The gate's "human vs. agent" detection compares the comment author's tracker login against known agent identities (for V1, treat the loop's own session identity and the configured `### SDD Configuration > Agent Logins` list as agent identities — everyone else is human).

### Concurrency invariants (head-SHA defer)

`sdd-review --loop` MUST NOT submit a new review on a PR whose previous-iteration responder has not yet pushed fixes (per SPEC-0020 REQ "Concurrency Invariants for /sdd:review"). For each open PR `#N`, look up its entry in the **most recent `review.history.jsonl` record containing PR `#N`** — NOT solely `line[-1]`, because `skipped_lock` ticks carry an empty `tracked_prs[]` array.

```
prior_entry  = most_recent_history_record_containing(pr.number).tracked_prs[#PR]
recorded_sha = prior_entry.head_sha_at_iteration_end

# Cross-repo fork PRs: compare against tracker-reported PR head SHA fetched in Step 5
# (headRefOid / .head.sha / .sha). Same-repo PRs: require `git ls-remote --heads origin
# refs/heads/{pr.branch}` to exit 0 with exactly one non-empty 40-char SHA (never treat
# empty output or remote error as new commits — skip with a warning and retry next tick).
current_sha, ok = resolve_remote_head_sha(pr)
if pr.number in resume_skipped_prs:
    # Excluded by resume-divergence "skip" for the remainder of the resumed run
    # (in --pr <N> single-PR mode, halt/exit without reviewing)
    continue
elif pr.number in deferred_resume_reconciliation:
    # Transient ls-remote status == "error" at resume entry — carry forward without enqueueing this tick
    skip_and_carry_forward(prior_entry)
elif pr.number in deferred_fork_resume_reconciliation:
    # Cross-repo fork PR deferred from resume entry: evaluate resume-divergence here before enqueueing
    # (if answer == "skip", add pr.number to resume_skipped_prs; if "stop", halt_loop)
    ...
elif not ok:
    skip_and_carry_forward(prior_entry)
elif not sha_prefix_equal(recorded_sha, current_sha):   # case-insensitive hex-prefix match
    # New commits pushed — review this PR
    enqueue_for_review(pr)
elif prior_entry.review_outcome in ("blocked-ci", "interrupted"):
    # Do NOT defer by SHA — re-check CI / resume once budget allows
    enqueue_for_review(pr)
elif prior_entry.review_outcome == "errored" and prior_entry.get("error_cause") == "qmd-unreachable":
    # This specific PR errored on qmd-unreachable (never bypass non-qmd holds like
    # Bug Catcher Fallback: never or diff errors). Re-admit despite chain-failed-pre-autofix
    # and preserve qmd_label_pending_clear=true across intervening blocked-ci/interrupted
    # ticks until Stage 1 qmd runs and succeeds on this PR, then remove chain-failed-pre-autofix.
    enqueue_for_review(pr)
elif prior_entry.review_outcome in ("needs-human", "errored"):
    hold_label = "needs-human-follow-up" if prior_entry.review_outcome == "needs-human" else "chain-failed-pre-autofix"
    if pr_has_label(pr.number, hold_label):
        skip_and_carry_forward(prior_entry)
    else:
        # Human cleared the hold label (e.g., fixed claude auth) — re-admit on same HEAD SHA
        enqueue_for_review(pr)
else:
    # "changes-requested", "approve", or absent (legacy pre-ADR-0039 record)
    emit_one_line(f"PR #{pr.number}: no new commits since iteration {prior_iter} (head_sha_at_iteration_end matches remote HEAD)")
    skip_and_carry_forward(prior_entry)
```

On a Stage 1 `qmd-unreachable` failure (`review_outcome: "errored"` + `chain-failed-pre-autofix`), record `"error_cause": "qmd-unreachable"` and `"qmd_label_pending_clear": true` on that PR's `tracked_prs[]` entry (NOT on non-`qmd` `"errored"` outcomes). Preserve `"qmd_label_pending_clear": true` across any intervening `"blocked-ci"` / `"interrupted"` ticks; once Stage 1 `qmd` runs and succeeds on that PR, remove `chain-failed-pre-autofix` and drop `"qmd_label_pending_clear"`.

Whenever an open in-scope PR is skipped or deferred without running a new review, **carry forward** its `tracked_prs[]` entry preserving its latest `review_outcome` and all six ADR-0039 review telemetry fields (all-or-none).

Out-of-band signals (e.g., responder commentary about fixes being incoming) MUST NOT be used. CI mid-flight is NOT a lock-contention condition; it remains under the pre-Stage-1 entry CI gate (`review_outcome: "blocked-ci"`) in `skills/sdd-review/SKILL.md` Step 3b.

### Single-PR Review Loop Semantics

When `--pr <N>` is provided, the loop watches a single PR across iterations (per SPEC-0020 REQ "Single-PR Review Loop Semantics"):

- `prs_touched` MUST be informational and MUST remain `["#N"]` for the life of the run
- Condition #4 (PR-touch budget) MUST be **inactive**
- Active stop conditions are: #2 (terminal PR), #3 (iterations), #5 (minutes), #6 (repeated failure), #8 (interrupt), #9 (lock), #10 (prior gate stop), #11 (qmd), #12 (dollars)
- `comments_pushed` and `merges_attempted` MUST remain visible counters — uncapped by default, reported on every tick in the status block
- The Budget-Escalation 80% gate MUST evaluate only `max_iterations`, `max_minutes`, and `max_dollars` and MUST NOT mention `prs_touched`

Single-PR mode is the canonical "watch this PR until it merges" shape. Multi-PR mode (no `--pr`) is the "review whatever is in the discovered PR set" shape and uses the full active-condition set.

### Bounded Review Pipeline Preservation per Loop Iteration

The core invariant preserved by the review-side loop (per ADR-0010, ADR-0039, SPEC-0009, and SPEC-0020 REQ "Bounded Review Pipeline Preservation per Loop Iteration"): **each `sdd-review` invocation executes at most one bounded two-stage convergence pipeline per PR**:

- **Stage 1 (SDD Ritual Reviewer)**: `1..effective_max_rounds` (default `10`), gating Stage 2 via `stage1_approved_sha`.
- **Stage 2 (Adversarial Bug Catcher)**:
  - Default `carbon-then-claude-code`: Phase 2a (`Gemini Carbon (High)`) `1..effective_max_rounds`, then Phase 2b (`{plugin-root}/scripts/sdd-bug-catcher.py run`) `1..effective_opus_max` (default `3`, carrying `{digest}` forward).
  - Single-phase backends (`claude-code`, `carbon`, `inherit`): `1..effective_max_rounds`, cumulative across any code-editing ripple re-entry.
  - Per-backend caps are checked both post-review on `BUGS_FOUND` and pre-review on entry, ripple re-entry, and Carbon fallback.
- **Conditional post-Stage-2 ripple check**: zero-commit fast path when `current_head_sha == stage1_approved_sha` (`post_stage2_ripple_checked: false`); otherwise at most **`2`** ripple passes (`ripple_pass_cap = 2`) and at most **`1`** non-passive code-editing re-entry into Stage 2 (`re_entry_cap = 1`), with `Passive Doc Globs` edits exempt from Stage 2 re-entry.
- **No second same-tick pipeline (sole exception)**: Standalone `sdd-review --loop` MUST NOT start a second two-stage pipeline on the same PR within the same tick — **except** at most one solo retry under remaining tick budget when a **partial-slice** run (`reserved_share_usd < max_dollars - spent_dollars_at_launch`) returned `review_outcome: "interrupted"` on its partial dollar reservation (after passing post-run integrity checks) while settled `spent_dollars` leaves global headroom (`max_dollars > 0` and `(dollars_estimate is None or dollars_estimate < max_dollars)`) and `minutes_elapsed < max_minutes`. (Nested inside `sdd-work --loop`'s Post-PR Chain, see `SPEC-0020` / `loop-mode-work.md` for its bounded `blocked-ci` fix + post-rebase re-review rules.)
- **Pre-round ceiling checks & standalone vs. nested breach handling**: Re-evaluate Condition #5 and (when `max_dollars > 0`) Condition #12 (with `remaining_share_usd` and `round_budget_usd`) before every Stage 1 and Stage 2 round.
  - **Nested (`sdd-work --loop` Post-PR Chain)**: Halt before launching the next round and return `review_outcome: "interrupted"` plus cost/counter deltas WITHOUT writing `work.budget.json` or releasing `work.lock`.
  - **Standalone (`sdd-review --loop`)**: On a **global ceiling exhaustion** (`(max_dollars > 0 and dollars_estimate is not None and dollars_estimate >= max_dollars)`, `minutes_elapsed >= max_minutes`) or an **unshared** share-exhausted run (`reserved_share_usd == max_dollars - spent_dollars_at_launch`, zero sibling `in_flight_reserved_dollars` — including if an unshared solo retry itself hits share-exhausted `error_max_budget_usd` / `remaining_share_usd <= 0`), stop new dispatches across pairs, drain in-flight sibling pair steps, leave interrupted PRs unmerged with `review_outcome: "interrupted"`, update `review.budget.json` and `review.history.jsonl` (`stop_conditions_fired`), emit the final report, and release `review.lock`. On a **partial-slice `"interrupted"`** settling with global budget remaining (`(max_dollars == 0 or dollars_estimate is None or dollars_estimate < max_dollars)` and `minutes_elapsed < max_minutes`), whether after the optional single solo retry (budgeted from settled `max_dollars - spent_dollars`) or without taking it, leave any remaining `"interrupted"` PR open/unmerged for next-tick drain **without** firing `stop_conditions_fired` or ending the loop.
- **Unattended per-PR holds (never `"stop"`)**: Reaching Stage 1, Stage 2, or ripple pass/re-entry caps unresolved records `max-rounds-reached` (`answer: "hold"`); runtime/schema-invalid errors on Phase 2b `claude -p` (under `ask-on-error`) or in-harness Stage 2 backends record `bug-catcher-runtime-error` (`answer: "hold"`). Both apply `needs-human-follow-up`, set `review_outcome: "needs-human"`, and skip merging. `Bug Catcher Fallback: never` instead records `review_outcome: "errored"` + `chain-failed-pre-autofix`.

Across iterations, the **Post-Feedback-Merge** gate (above) mediates merges after human review comments are addressed.

### Final report

When the loop halts for any reason, the wrapped skill MUST emit a final report **before** lockfile release (per SPEC-0020 REQ "Final Report on Stop"). The report covers:

- The stop cause (single line, machine-readable name + human prose)
- Total iterations used / max
- In multi-PR mode: total PRs touched (deduplicated count) / max. In single-PR mode: total comments pushed and merges attempted (informational, no max).
- Total minutes elapsed / max
- Total dollars estimated / max
- List of every gate fired with its answer (across all iterations)
- Path to `.sdd/loop/review.budget.json` and `.sdd/loop/review.history.jsonl` for further inspection

### Resume

`--resume` scopes recovery to **active-run loop records** in `{sdd-root}/.sdd/loop/review.history.jsonl` (`record.get("mode") != "single-shot"`, carrying `iteration` and `budget_snapshot`): when `review.budget.json` exists with `started_at`, require `record.started_at >= budget.started_at` as a **hard lower bound** (slicing from the latest fresh `iteration == 1` reset boundary within that range if needed, and preserving `budget.json`'s initialized zero counters / empty snapshots at `iteration = 1` when zero records satisfy `record.started_at >= budget.started_at`); use `"since the latest fresh iteration == 1 boundary"` alone **only** when `review.budget.json` is absent. Restore budget counters (including `rate_table_source`) per `{plugin-root}/references/loop-telemetry.md` § `--resume` Contract and § Resume Reconciliation, resetting `qmd_failures_consecutive` to `0` if the prior run halted with `"qmd_unreachable"` in `stop_conditions_fired` (or restored `qmd_failures_consecutive >= 2`). Gate evaluations are recomputed (no-replay rule); the lockfile is treated as stale strictly per lease expiry (`now_utc > lease_expires_at`, aborting if still active). Restore `tracked_prs[]` as the whole point-in-time snapshot from the **single most recent active-run post-Step-5/6 loop record** matching `outcome != "skipped_lock"` and `record.budget_snapshot.iterations_used > (prev_active_run_record.budget_snapshot.iterations_used if prev_active_run_record is not None else 0)` (baseline `0` for the first active-run loop record — ignoring pre-body Step 3/4 entry halts, skipping terminal `merged`/`closed`, and never resurrecting PRs merged/closed externally between ticks). For same-repo PRs (`not pr.is_cross_repository`), run exit-checked `git ls-remote --heads origin refs/heads/{pr.branch}`: **non-zero exit** is a transient remote read error (warn and add to `deferred_resume_reconciliation` so Step 6 carries forward `prior_entry` without enqueueing this tick), whereas **exit `0` with empty stdout or mismatched 40-char SHA** (deleted or force-pushed branch) fires the `resume-divergence` gate (case-insensitive hex-prefix `sha_prefix_equal` for silent re-attach; `"skip"` records `pr.number` in `resume_skipped_prs` so Step 5/6 excludes it for the remainder of the resumed run, halting without reviewing if sole target in `--pr <N>` mode). For cross-repo fork PRs (`pr.is_cross_repository == true`), defer SHA comparison to Step 5/6 (`deferred_fork_resume_reconciliation`, no tracker API probe on resume entry), firing `resume-divergence` before `enqueue_for_review` if remote HEAD diverged.

### Telemetry

Every iteration appends a line to `{sdd-root}/.sdd/loop/review.history.jsonl` and emits the stdout status block. Skipped ticks (lockfile contention) MUST also append a line with `outcome: "skipped_lock"`, `tracked_prs: []`, and MUST NOT increment `iterations_used`. On `skill == "review"` lines:

- Every reviewed or carried-forward `tracked_prs[]` entry MUST include all six ADR-0039 fields (`review_outcome`, `ritual_rounds`, `bug_catcher_rounds`, `bug_catcher_backend`, `fallback_reason`, `post_stage2_ripple_checked`) — all-or-none.
- `bug_catcher_backend` MUST be one of `"carbon-then-claude-code"`, `"claude-code-opus-high"`, `"claude-code"`, `"gemini-carbon-high"`, `"inherit"`, `"skipped"`.
- Top-level `chain_invoked`, `review_outcome`, `respond_invoked`, `respond_invocation_status` and per-PR `respond_invoked` / `respond_invocation_status` are `work`-only and MUST be **omitted** on `skill == "review"`.

Full schema details live in `{plugin-root}/references/loop-telemetry.md`.

### Loop Mode Rules

- Pair `sdd-review --loop` with Antigravity's `schedule` tool for tick cadence — the skill enforces only intra-iteration semantics
- MUST acquire `{sdd-root}/.sdd/loop/review.lock` on entry before any other work (standalone only); nested `sdd-work --loop` Post-PR Chain `sdd-review` calls MUST NOT write `work.budget.json`, append `work.history.jsonl`, or acquire/renew/release `work.lock` — return structured deltas to the `sdd-work` lead
- MUST evaluate lease expiry (`now_utc > lease_expires_at`) as the **sole** staleness signal; renew the lease immediately before and after blocking steps (`--lease-minutes`, default `30`) and check `owner_id` before releasing the lock
- Prefer `/goal` for single-session completion, `/schedule` (`automation` skill) for cross-session ticks, and `run_workflow` (`with_budget` + `tokens_used()`) for hard-capped multi-iteration runs; record `null` (never fake `0`) when token counts are unavailable outside `run_workflow`
- MUST persist `review.budget.json` atomically (write-temp + `fsync` + rename) on every tick (top-level lead only) and record active ceilings on first write so `--resume` cannot silently widen them
- MUST track dual-source spend (`claude-cli-json` `total_cost_usd` / `usage` × `#### Loop Cost Rates` / conservative non-reclaimed `round_budget_usd` on no-envelope timeout or post-launch crash excl. `claude-cli-absent` at `$0`, plus `run_workflow` `tokens_used()` × `#### Loop Cost Rates` when configured), settle each finished PR's reservation immediately before next-PR wave dispatch when `max_dollars > 0` (`available_dollars / launching_pairs`, keeping `dollars_estimate: null` while `rate_table_source == "none"` and no cost source ran), and enforce `round_budget_usd = min(effective_max_round_usd, remaining_share_usd)` before every Stage 1 and Stage 2 round (`$0`-rate unconfigured in-harness rounds remain eligible while `(max_dollars == 0 or dollars_estimate is None or dollars_estimate < max_dollars)` and `minutes_elapsed < max_minutes`)
- MUST check Condition #5 (`minutes_elapsed >= max_minutes`) and, when `max_dollars > 0`, Condition #12 (`dollars_estimate is not None and dollars_estimate >= max_dollars`, or `remaining_share_usd <= 0` for `claude -p` / rated in-harness rounds) on tick entry AND before every Stage 1 and Stage 2 round; integrity failures take precedence over budget/runtime errors as `"needs-human"` while still returning cost deltas
- In multi-PR mode, MUST deduplicate `prs_touched`; in single-PR mode (`--pr <N>`), MUST keep `prs_touched == ["#N"]` for the life of the run and keep condition #4 inactive
- MUST emit the stdout status block and append a `review.history.jsonl` line on every iteration including `skipped_lock` ticks (without incrementing `iterations_used` on `skipped_lock`)
- MUST emit all six ADR-0039 review telemetry fields on reviewed and carried-forward `tracked_prs[]` entries (all-or-none) and strictly omit `work`-only `chain_invoked`, top-level `review_outcome`, `respond_invoked`, `respond_invocation_status`, and per-PR `respond_*` on `skill == "review"`
- MUST NOT cache or reuse a prior iteration's gate answer; every gate is re-evaluated on every tick
- MUST refuse to start an iteration when any prior `gates[]` entry recorded `answer == "stop"` (condition #10); MUST record unattended per-PR holds (`max-rounds-reached`, `bug-catcher-runtime-error`) with `answer: "hold"` (NEVER `"stop"`) so they hold only that PR
- MUST look up each PR's `head_sha_at_iteration_end` from the **most recent `review.history.jsonl` record containing that PR** (NOT solely `line[-1]`), compare cross-repo fork PRs via tracker-reported head SHA and same-repo PRs via exit-checked single 40-char `git ls-remote --heads origin refs/heads/{pr.branch}` (case-insensitive hex-prefix match; never treating empty/error output as new commits), carry forward skipped/deferred open PRs, re-admit `"blocked-ci"` / `"interrupted"`, re-admit `"errored"` PRs despite `chain-failed-pre-autofix` **only** when `prior_entry.get("error_cause") == "qmd-unreachable"` (preserving `qmd_label_pending_clear: true` across intervening `"blocked-ci"` / `"interrupted"` ticks until Stage 1 `qmd` succeeds on that PR, then removing `chain-failed-pre-autofix`), re-admit hold-label-cleared `"needs-human"` / `"errored"` PRs, and defer `"changes-requested"` / `"approve"` / legacy unchanged PRs
- MUST NOT treat CI mid-flight as lock contention — that stays under the Step 3b entry CI gate (`review_outcome: "blocked-ci"`)
- MUST signal qmd unreachability via stderr token `qmd-unreachable` OR exit code `EX_QMD_UNREACHABLE=78`
- MUST count BOTH top-level review comments AND reply-to-comment messages in `comments_pushed` (per SPEC-0020 REQ "Budget Schema — comments_pushed Definition")
- MUST fire the Post-Feedback-Merge gate before invoking the merge API when the responder addressed *human* review comments since the prior iteration; only `merge` invokes the merge API
- MUST use head-SHA-guarded merges (`--match-head-commit` / `.head.sha` / `--sha`); on a race push, MUST NOT retry unguarded — leave PR open/unmerged with `head_sha_at_iteration_end = {expected-head-sha}` and return `review_outcome: "interrupted"`
- MUST execute at most one bounded two-stage convergence pipeline per PR per tick (ADR-0039 / SPEC-0020; sole exception: at most one same-tick solo retry on a partial-slice `"interrupted"` run when global budget remains; remaining partial-slice `"interrupted"` PRs stay unmerged for next-tick drain without firing `stop_conditions_fired` when global budget remains; an unshared solo retry hitting share exhaustion fires `cost_budget`)
- MUST emit the final report **before** releasing `review.lock` on any halt path
