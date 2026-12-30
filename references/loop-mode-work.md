<!-- Governing: ADR-0028 (/loop Autonomous Mode for sdd-work and sdd-review), ADR-0030 (Post-PR Chain Pattern in sdd-work), ADR-0010 (Parallel PR Review and Response Skill), ADR-0024 (qmd as Hard Dependency), ADR-0037 (SDD Constitution), ADR-0038 (Antigravity-Native Port), ADR-0039 (Two-Stage Cold-Context Review Pipeline), SPEC-0020 -->

# sdd-work Loop Mode Reference

Load this reference on demand from `skills/sdd-work/SKILL.md` when `--loop`, `--resume`, `--status`, or `--cancel` is passed — or load `§ "Post-PR Chain"` (along with `references/loop-telemetry.md`) during single-shot Post-PR Chain execution (without creating `.sdd/loop/` lock or budget files). Standard single-shot runs without `--loop` create no `.sdd/loop/` lock or budget files, and `--dry-run` creates zero `.sdd/loop/` files.

## Loop Mode (autonomous)

<!-- Governing: ADR-0028 (/loop Autonomous Mode for sdd-work and sdd-review), SPEC-0020 REQ "Loop Mode Opt-In", REQ "CLI Surface for Loop Controls", REQ "Backlog-Empty Stop", REQ "Iteration Budget Stop", REQ "PR-Touch Budget Stop", REQ "Wall-Clock Budget Stop", REQ "Repeated-Failure Stop", REQ "Dependency-Cycle Stop", REQ "User Interrupt Stop", REQ "Lockfile Contention Skip", REQ "Prior-Gate-Stop Honor", REQ "qmd-Unreachable Stop", REQ "Cost Budget Stop", REQ "Concurrency Invariants for sdd-work", REQ "Backlog-Drift Gate", REQ "Ambiguous-Acceptance-Criteria Gate", REQ "Budget-Escalation Gate", REQ "Force-Unlock Gate", REQ "Repeated-Failure Gate", REQ "Gates Are Not Debounced Across Iterations", REQ "Final Report on Stop" -->

When `sdd-work` is scheduled via Antigravity's `schedule` tool (one-shot timer or cron expression) with the `--loop` flag (e.g. `sdd-work --loop`), the skill enters autonomous mode and follows the contract below on every tick. Without `--loop`, the skill behaves exactly as the rest of this document specifies and creates **no** `.sdd/loop/` artifacts (per SPEC-0020 REQ "Loop Mode Opt-In").

`schedule` triggers ticks; everything inside a tick is `sdd-work`'s concern.

### CLI surface

When `--loop` is set, `sdd-work` accepts the following additional flags. All are optional with the documented conservative defaults (per SPEC-0020 REQ "CLI Surface for Loop Controls"). Budgets are inclusive **across the entire loop run**, not per-iteration.

| Flag | Default | Purpose |
|------|---------|---------|
| `--loop` | off | Opt into autonomous mode |
| `--max-iterations N` | 5 | Iteration ceiling across the run |
| `--max-prs N` | 20 | Distinct-PR ceiling across the run |
| `--max-minutes N` | 60 | Wall-clock ceiling across the run |
| `--max-dollars N` | 25 | Dollar-cost ceiling; `0` disables condition #12 (estimate still tracked) |
| `--lock={skip\|wait\|force}` | `skip` | Concurrency mode on lockfile contention |
| `--resume` | off | Recover state from the most recent `history.jsonl` line |
| `--budget-file PATH` | `.sdd/loop/work.budget.json` | Override the budget-file location |
| `--no-chain` | off | Skip the post-PR chain (`sdd-review` + `sdd-respond` / inline CI-fix loop) and prior-tick `"blocked-ci"` / `"interrupted"` PR drains; restores legacy "open PR, stop" behavior (carried-forward pending PRs are listed in the final report). See "Post-PR Chain" below. |

The first write of `budget.json` records the active ceilings (per `{plugin-root}/references/loop-primitives.md` § First-write rule) so a later `--resume` cannot silently widen them. Per-round headless Opus spend is bounded by `sdd-review`'s `Review > Bug Catcher Max Round USD` (default `5.00`; `--max-round-usd`, `0` disables).

### Per-tick flow

Each tick follows this canonical flow (control flow diagram in `docs/openspec/specs/loop-autonomous-mode/design.md`). The `sdd-work` lead is the **sole owner** of `work.lock` and **sole writer** of `work.budget.json` and `work.history.jsonl` — nested Post-PR Chain `sdd-review` calls MUST NOT create a separate `review.budget.json`, write `work.budget.json`, append `work.history.jsonl`, or release `work.lock`.

> **`--dry-run` short-circuit (before Step 1):** When `--dry-run` is passed (including `--loop --dry-run`), preview planned batch actions (with drains suppressed) and exit immediately **before** acquiring `work.lock`, initializing `work.budget.json`, or appending `work.history.jsonl` — zero `.sdd/loop/` files are created or modified.

1. **Acquire lease lockfile** at `{sdd-root}/.sdd/loop/work.lock` per `{plugin-root}/references/loop-primitives.md` § Acquisition flow (`lease_expires_at` heartbeat/lease check; skip / wait / force per `--lock`).
2. **Read budget** from `{sdd-root}/.sdd/loop/work.budget.json`; on first write, initialize ceilings, `started_at`, and `rate_table_source` (per `{plugin-root}/references/loop-primitives.md` § First-write rule: `"{memory-file} SDD config"`, `"claude-cli-json"`, `"{memory-file} SDD config + claude-cli-json"`, or `"none"`). When `max_dollars > 0`, initialize in-memory `spent_dollars = dollars_estimate if dollars_estimate is not None else 0.0` (keeping persisted `dollars_estimate: null` until actual spend is recorded). Prefer `run_workflow` with `with_budget(max_tokens=..., max_agents=..., max_seconds=...)` for multi-iteration runs.
3. **Evaluate stop conditions on entry** (see "Stop conditions" below). Condition #1 (Backlog-Empty) also requires zero open prior-tick `"blocked-ci"` / `"interrupted"` PRs awaiting drain when `--no-chain` is NOT active (when `--no-chain` IS active, list them as pending review in the final report). Any matching condition halts the loop (cancel any active recurring `schedule` task via `manage_task`), emits the final report, and releases `work.lock`.
4. **Run the gate block** (see "Gates" below). Any gate answered `stop` halts the loop.
5. **Run the iteration body** — discover workable issues per Step 4 of the main flow above (skipping issues labeled `in-progress` per "Concurrency invariants"), dispatch workers, open PRs, and capture each newly opened PR's **initial opened HEAD SHA** as `head_sha_at_iteration_start` *before* any Post-PR Chain commits. Unless `--no-chain` or `--dry-run` is set, also collect open PRs from prior ticks in `work.history.jsonl` whose latest `tracked_prs[].review_outcome` is `"blocked-ci"` or `"interrupted"` for draining in step 6 (even when workable backlog is empty).
6. **Invoke the Post-PR Chain** (unless `--no-chain` or `--dry-run`) for each PR opened in this iteration AND each drained prior-tick `"blocked-ci"` / `"interrupted"` PR per "Post-PR Chain" below. When `max_dollars > 0`, before launching `M` parallel Post-PR Chains (up to `Max Agents`), the `sdd-work` lead reserves `reserved_share_usd = available_dollars / M` per chain (`available_dollars = max(0.0, max_dollars - spent_dollars - in_flight_reserved_dollars)`). As each PR chain completes, **immediately settle** its reservation: release `reserved_share_usd` from `in_flight_reserved_dollars` and fold its actual/conservative `chain_spent_usd` into `spent_dollars` and `dollars_estimate` (promoting `rate_table_source`) before dispatching queued wave chains, evaluating post-settle `cost_budget` (`spent_dollars >= max_dollars`), or computing solo-retry `--max-budget-usd min(effective_max_round_usd, max_dollars - spent_dollars)`. When `max_dollars == 0`, skip per-chain share reservation and pass `--max-budget-usd <effective_max_round_usd>` to `sdd-bug-catcher.py run` only when `effective_max_round_usd > 0` (omitting `--max-budget-usd` when both are `0`). For `M >= 2` PRs under `--loop` (when neither `--no-chain` nor effective draft mode [`--draft` or `Worktrees > PR Mode: draft`] is active), pass `--no-merge` to Post-PR Chain `sdd-review` and execute Step 11a's tier-ordered head-SHA-guarded merge/rebase/`--force-with-lease`/cold-re-review sequence non-interactively (no `ask_question` confirmation or stacking prompts; never record unregistered `gates[]`; hold file-overlap cycles with `needs-human-follow-up`). Nested `sdd-review` calls return structured cost, counter, and telemetry deltas; if a global ceiling or solo (`k == 1`) cap causes an `"interrupted"` return, stop new dispatches and **drain all in-flight sibling workers/chains** before proceeding to steps 7–9.
7. **Update budget** — increment `iterations_used`, union `prs_touched`, accumulate `agents_dispatched`, `comments_pushed`, `merges_attempted`, and exact `tokens_in`/`tokens_out` from `run_workflow` `tokens_used()` (or `null` outside `run_workflow`). Unconditionally fold returned `claude -p` (`total_cost_usd` / `usage` × `#### Loop Cost Rates` / conservative `round_budget_usd`) and `run_workflow` spend across **all** chain invocations into `dollars_estimate` (including when `--max-dollars 0`), and **promote `rate_table_source`** whenever a source contributes spend (`"none"` → `"claude-cli-json"` or `"{memory-file} SDD config"`, upgrading to `"{memory-file} SDD config + claude-cli-json"` when both contribute). When `max_dollars > 0`, settle/reclaim any remaining unspent `reserved_share_usd - chain_spent_usd` (except any timed-out/crashed invocation's conservatively charged `round_budget_usd`). Aggregate `qmd` status once per iteration (increment `qmd_failures_consecutive` by at most `+1` if `>= 1` `qmd-unreachable` occurred, tripping Condition #11 when `qmd_failures_consecutive >= 2`; reset to `0` only when `>= 1` `qmd` query succeeded with zero `qmd-unreachable` failures). Evaluate exit-time stop conditions 3 / 4 / 5 / 11 / 12.
8. **Emit telemetry** — append via `python3 {plugin-root}/scripts/sdd-telemetry.py append --skill work --record-json -` (piping the complete JSON object on stdin with `"mode": "loop"`, preserving `tracked_prs[]`, `prs_touched_this_iter`, `agents_dispatched_this_iter`, and all 6 ADR-0039 fields) to `{sdd-root}/.sdd/loop/work.history.jsonl` (per `{plugin-root}/references/loop-telemetry.md`) and emit the stdout status block.
9. **Release lockfile** via owner-checked `release_lock("work", owner_id)` (unlink only when `lock.owner_id == owner_id`) and allow `schedule` to trigger the next tick (unless a stop condition halted the loop).

### Stop conditions

The loop halts on any matching condition. The cause is recorded in `stop_conditions_fired[]` of the final history line.

| # | Condition | Behavior |
|---|-----------|----------|
| 1 | Backlog empty (no unblocked, unworked, in-scope issues on entry **AND**, when neither `--no-chain` nor `--dry-run` is active, zero open PRs in `work.history.jsonl` with latest `tracked_prs[].review_outcome` of `"blocked-ci"` or `"interrupted"`) | Final report names empty queue; cancel schedule, release lock; do NOT schedule another tick. When `--no-chain` or `--dry-run` IS active, drain is suppressed so carried-forward `"blocked-ci"` / `"interrupted"` PRs do NOT block Condition #1 and MUST be listed as pending review in the final report (SPEC-0020 REQ "Backlog-Empty Stop") |
| 3 | `iterations_used >= max_iterations` (entry-time check) | `stop_conditions_fired: ["iteration_budget"]` (SPEC-0020 REQ "Iteration Budget Stop") |
| 4 | `len(prs_touched) >= max_prs` (deduplicated set; entry-time + after each PR open) | `stop_conditions_fired: ["prs_touched_budget"]` (SPEC-0020 REQ "PR-Touch Budget Stop") |
| 5 | `minutes_elapsed >= max_minutes` (clock anchored at `started_at`, persists across `--resume`; checked on entry **AND before every Stage 1 / Stage 2 review round**) | On mid-pipeline breach, nested `sdd-review` returns `review_outcome: "interrupted"` + deltas without touching `work.lock` or `work.budget.json`; lead stops new dispatches, drains siblings, writes `work.budget.json` / `work.history.jsonl` (`stop_conditions_fired: ["wall_clock_budget"]`), emits final report, releases `work.lock` (SPEC-0020 REQ "Wall-Clock Budget Stop") |
| 6 | Same issue/PR failed twice consecutively with the same root cause | Fire the **Repeated-Failure** gate (does NOT silently halt) (SPEC-0020 REQ "Repeated-Failure Stop") |
| 7 | Issue-dependency analysis (per SPEC-0015 Layer 2) detects a cycle | Halt and surface the cycle's edges; do NOT attempt automatic break (SPEC-0020 REQ "Dependency-Cycle Stop") |
| 8 | User interrupt (Ctrl-C / session close / canceling the `schedule` task via `manage_task`) | Drain in-flight workers (no new dispatch), release lock, emit final report, no half-states (SPEC-0020 REQ "User Interrupt Stop") |
| 9 | Lockfile holds an active lease (`now_utc <= lease_expires_at`) under `--lock=skip` | Emit one-line skip note; do NOT increment counters (SPEC-0020 REQ "Lockfile Contention Skip"). `--lock=wait` blocks bounded by `max_minutes`; `--lock=force` fires the Force-Unlock gate. |
| 10 | Any prior `gates[]` entry recorded `answer == "stop"` | "Loop already stopped at gate {name} in iteration {N}"; release lock; do NOT increment counters. Per-PR holds (`max-rounds-reached`, `bug-catcher-runtime-error`) record `answer: "hold"` (NEVER `"stop"`) and MUST NOT trigger Condition #10 (SPEC-0020 REQ "Prior-Gate-Stop Honor") |
| 11 | qmd unreachable for **2 consecutive** iterations | Halt with the ADR-0024 remediation message; the wrapped skill signals via stderr token `qmd-unreachable` OR exit code `EX_QMD_UNREACHABLE=78`; trip at Step 7 only when `>= 1` `qmd-unreachable` failure occurred in the current tick AND `qmd_failures_consecutive >= 2` (reset to `0` on `--resume` when the prior run halted on `qmd_unreachable` or `qmd_failures_consecutive >= 2`); any successful iteration resets `qmd_failures_consecutive` to 0 (SPEC-0020 REQ "qmd-Unreachable Stop") |
| 12 | `dollars_estimate != null && max_dollars > 0 && dollars_estimate >= max_dollars` (entry **AND before every Stage 1 / Stage 2 round**) | "Cost budget reached: \$X / \$Y"; dual cost source + per-run share reservation below; `--max-dollars 0` disables stop (SPEC-0020 REQ "Cost Budget Stop") |

Condition #2 (terminal PR state) does NOT apply to `sdd-work` — it is an `sdd-review --loop --pr <N>` condition.

#### Cost budget mechanics (Condition #12)

- **Dual cost source (`rate_table_source`)**: Accumulate `dollars_estimate` from (1) exact `run_workflow` `tokens_used()` × `#### Loop Cost Rates` in the active memory file, and/or (2) headless `claude -p --output-format json` `total_cost_usd` (`"claude-cli-json"`, or `usage` × `#### Loop Cost Rates` when `total_cost_usd` is absent) — including when `--max-dollars 0`. Record `"none"` and keep `dollars_estimate: null` only until a cost source contributes spend; promote `rate_table_source` whenever spend is folded (`"none"` → `"claude-cli-json"` or `"{memory-file} SDD config"`, upgrading to `"{memory-file} SDD config + claude-cli-json"` when both contribute). Outside `run_workflow`, uninstrumented Antigravity subagent `tokens_in`/`tokens_out` remain `null` while `claude -p` USD spend is still tracked.
- **Single-writer lead & `available_dollars / M` reservation**: Only the `sdd-work` lead writes `work.budget.json` and holds `work.lock` (no separate `review.budget.json`). Share reservation, `remaining_share_usd <= 0` halts, and `max_dollars` checks apply **strictly when `max_dollars > 0`**: initialize in-memory `spent_dollars = dollars_estimate if dollars_estimate is not None else 0.0` (persisted `dollars_estimate` stays `null` until actual spend is recorded), track `in_flight_reserved_dollars` (`available_dollars = max(0.0, max_dollars - spent_dollars - in_flight_reserved_dollars)`), and reserve `reserved_share_usd = available_dollars / M` for each of `M` parallel Post-PR Chains. Track cumulative `chain_spent_usd` per chain (starting at `0.0`). As each PR chain settles, immediately update `in_flight_reserved_dollars -= reserved_share_usd`, `spent_dollars += chain_spent_usd`, and `dollars_estimate = spent_dollars` (promoting `rate_table_source`) before next-wave reservation, post-settle `cost_budget` checks (`spent_dollars >= max_dollars`), or solo-retry `--max-budget-usd min(effective_max_round_usd, max_dollars - spent_dollars)`. When `max_dollars == 0`, skip per-chain share reservation and `max_dollars` halts completely; when `effective_max_round_usd > 0`, still pass `--max-budget-usd <effective_max_round_usd>` (`round_budget_usd = effective_max_round_usd`) to `sdd-bug-catcher.py run` (omitting `--max-budget-usd` only when both `max_dollars == 0` and `effective_max_round_usd == 0`), conservatively folding `round_budget_usd` into `dollars_estimate` on no-envelope timeout or post-launch crash (excluding `claude-cli-absent` at `$0`), and classifying any `error_max_budget_usd` (exit `6`, integrity passed) unconditionally as per-round cap.
- **Per-round cap & `$0`-rate in-harness eligibility**: When `max_dollars > 0`, before every Stage 1 / Stage 2 round, compute `remaining_share_usd = reserved_share_usd - chain_spent_usd` and `round_budget_usd = min(effective_max_round_usd, remaining_share_usd)` when `effective_max_round_usd > 0` (default `5.00`, `0` disables), else `remaining_share_usd`. Pass `--max-budget-usd <round_budget_usd>` to `claude -p` from Round 1. Before a `claude -p` round — or an in-harness round **when `#### Loop Cost Rates` is configured** — if `remaining_share_usd <= 0` or `(dollars_estimate is not None and dollars_estimate >= max_dollars)`, halt immediately without launching and return `review_outcome: "interrupted"` + deltas. When `#### Loop Cost Rates` is **NOT** configured, `$0`-rate in-harness rounds (including `Bug Catcher Fallback: always` Carbon fallback at `current_head_sha != carbon_clean_sha` and post-Stage-2 `flash` ripple checks) remain eligible while `(dollars_estimate is None or dollars_estimate < max_dollars)` and `minutes_elapsed < max_minutes` (or always under `max_dollars == 0` while `minutes_elapsed < max_minutes`).
- **Conservative no-envelope charging**: If `claude -p` was launched with `--max-budget-usd <round_budget_usd>` and ends without a parseable cost envelope (`TimeoutExpired` or post-launch crash, excluding pre-exec `claude-cli-absent` at `$0`), conservatively charge `round_budget_usd` (NOT entire `reserved_share_usd`; `cost_estimated_from_max_budget: true`) against `chain_spent_usd` and `dollars_estimate` without reclaiming that `round_budget_usd` (including when `max_dollars == 0` and `effective_max_round_usd > 0`). If `--max-budget-usd` was not passed, record `total_cost_usd: null` with a one-line warning.
- **`error_max_budget_usd` split (when SPEC-0009 post-run SHA/status integrity passed)**:
  - **Share-exhausted (`max_dollars > 0 and round_budget_usd == remaining_share_usd`)**: Return cumulative `chain_spent_usd` / `total_cost_usd` and `review_outcome: "interrupted"` — MUST NOT treat as runtime failure, MUST NOT fall back to Carbon (even under `always`), and nested `sdd-review` MUST NOT touch `work.budget.json` or `work.lock`. When global `dollars_estimate >= max_dollars` or solo (`k == 1`) cap hit, lead drains siblings, records `stop_conditions_fired: ["cost_budget"]`, emits final report, and releases `work.lock`. On a concurrent partial-slice miss (`k > 1`, never on a `"needs-human"` integrity hold) with unspent budget after siblings settle, the lead MAY run at most one solo retry with `--max-budget-usd min(effective_max_round_usd, max_dollars - spent_dollars)` (or full remaining `max_dollars - spent_dollars` when `effective_max_round_usd == 0`), or leave the PR `"interrupted"` for next-tick drain.
  - **Per-round cap (`max_dollars == 0 or round_budget_usd < remaining_share_usd`)**: Record `total_cost_usd` against `chain_spent_usd` / `dollars_estimate`; MUST NOT return `"interrupted"` or fire Condition #12 while `max_dollars == 0 or dollars_estimate < max_dollars`. Follow SPEC-0009 `Bug Catcher Fallback` (`ask-on-error` `--loop` holds only that PR with `bug-catcher-runtime-error` `answer: "hold"`; `always` falls back to Carbon with `fallback_reason: "claude-round-budget-exceeded"`; `never` returns `"errored"`).
- **Integrity-over-budget precedence**: If SPEC-0009's post-run SHA/status integrity check failed on that run, return `review_outcome: "needs-human"` (applying `needs-human-follow-up` when reachable) while still returning reported `total_cost_usd` / `usage` or conservative `round_budget_usd` so Condition #12 is still evaluated.

### qmd-unreachable detection protocol

The wrapped skill signals qmd-unreachable using either of these signals (per SPEC-0020 REQ "qmd-Unreachable Stop"):

1. **Stderr sentinel**: a line on stderr containing the literal token `qmd-unreachable` (per `{plugin-root}/references/qmd-helpers.md` § "Error Handling")
2. **Reserved exit code**: `EX_QMD_UNREACHABLE = 78` (matches BSD `sysexits.h` `EX_CONFIG`)

The loop reads exit status first; on non-zero, scans stderr for the sentinel as a fallback. Aggregate `qmd` status **once per iteration** at Step 7: if `>= 1` `qmd-unreachable` failure occurred in the iteration, increment `qmd_failures_consecutive` by at most `+1` (never resetting in that tick; trip Condition #11 when `qmd_failures_consecutive >= 2`); reset to `0` only when `>= 1` `qmd` query executed and succeeded AND zero `qmd-unreachable` failures occurred. On `--resume`, reset `qmd_failures_consecutive` to `0` when the prior run halted with `"qmd_unreachable"` in `stop_conditions_fired` (or restored `qmd_failures_consecutive >= 2`).

### Gates

All gates are re-evaluated **on every tick** (per SPEC-0020 REQ "Gates Are Not Debounced Across Iterations") — the skill MUST NOT cache or reuse a prior iteration's answer to suppress a current iteration's gate. Each invocation is captured verbatim in the iteration's `gates[]` array per `{plugin-root}/references/loop-telemetry.md`.

In interactive sessions, prompt via `ask_question` (or plain text for simple yes/no). In non-interactive / unattended `schedule` runs where no user response is available, take the conservative default / stop condition (`continue` / `skip` / `no` / `stop` as documented) and record it in `gates[]` rather than hanging.

| Gate | Trigger | Prompt template | Options |
|------|---------|-----------------|---------|
| **Backlog Drift** | Unblocked-issue snapshot differs from the prior iteration's recorded snapshot | "Backlog changed since last iteration. Re-propose the next batch?" | `re-propose`, `continue`, `stop` |
| **Ambiguous Criteria** | Issue lacks `### Acceptance Criteria` OR section contains TBD/TODO markers | "Issue #{N} has ambiguous criteria. Skip, escalate, or proceed with my best interpretation?" | `skip`, `escalate`, `proceed`, `stop` |
| **Budget Escalation (80%)** | One or more active budgets cross 80% on this tick | "Approaching {budget(s)} ({used}/{total} each). Continue, raise ceiling(s), or stop?" — combined into a single prompt across all simultaneously-tripped budgets | `continue`, `raise`, `stop` |
| **Force-Unlock** | `--lock=force` AND lockfile is present | "Force-unlock previous iteration's lock? This may corrupt in-flight work." | `yes`, `no`, `stop` |
| **Repeated Failure** | Same issue/PR failed in two consecutive iterations with the same root cause | "Issue/PR #{N} failed twice with: {root-cause}. Skip, retry once more, or stop the loop?" | `skip`, `retry`, `stop` |
| **Resume-Divergence** (resume only) | A `tracked_prs[]` entry's `head_sha_at_iteration_end` does not match the live remote HEAD | "PR #{N} has diverged since the prior iteration crashed — re-attach, skip, or stop the loop?" | `re-attach`, `skip`, `stop` |

Note: the **Post-Feedback Merge** gate is an `sdd-review --loop` gate; it does NOT fire on the work side. Backlog-Drift is a work-side-only gate. Two ADR-0039 intra-review hold records returned by nested `sdd-review` (`max-rounds-reached`, `bug-catcher-runtime-error`) MUST use `answer: "hold"` (NEVER `"stop"`), holding only that PR without triggering Condition #10 or halting other PRs or subsequent ticks.

#### Constitution pre-emption (Ambiguous Criteria)

<!-- Governing: ADR-0037 (SDD Constitution) -->

The **Ambiguous Criteria** gate fires on a question the owner may already have answered. Before firing it, consult `{constitution}` (resolved in step 0a, and re-resolved on a tick that follows a `--resume`, since the file may have changed between runs):

- A rule whose decision answers the ambiguity, and which covers `work`: the gate does not fire. The worker implements under that rule and cites it in the PR body per worker step 2a and step 10. No `gates[]` entry is recorded, because the gate never fired — the citation, not a gate record, is the audit trail.
- The ambiguity appears under `## Always ask the owner`: the gate fires as documented, whatever else the rules say.
- Nothing matches: the gate fires exactly as SPEC-0020 REQ "Ambiguous-Acceptance-Criteria Gate" requires.

Rules resolve ambiguity. They never resolve a budget, lockfile, dependency-cycle, qmd-unreachable, or interrupt condition: every other gate and stop condition in this section is unaffected by a constitution.

#### Multi-budget batching (gate 80%)

When two or more budgets cross 80% in the same tick, the gate fires **once** with a combined message listing every tripped budget (per SPEC-0020 REQ "Budget-Escalation Gate"). When any budget reaches 100% in the same tick that another crosses 80%, the **100%-stop wins** (conditions 3 / 4 / 5 / 12 take precedence) and the gate is suppressed. Pseudocode in `docs/openspec/specs/loop-autonomous-mode/design.md` § Multi-budget 80% gate batching.

### Concurrency invariants

`sdd-work --loop` MUST NOT pick up an issue already labeled `in-progress` by a sibling iteration's worktree (per SPEC-0020 REQ "Concurrency Invariants for sdd-work"). The check happens during workable-issue discovery in each iteration, before dispatch. The iteration MUST NOT clear or contest the label — it skips the issue and picks the next one.

This invariant is independent of the lockfile (which scopes "is another *iteration* running?"). The label invariant scopes "is this *issue* already being implemented somewhere?".

### Final report

When the loop halts for any reason, the wrapped skill MUST emit a final report **before** lockfile release (per SPEC-0020 REQ "Final Report on Stop"). The report covers:

- The stop cause (single line, machine-readable name + human prose)
- Total iterations used / max
- Total PRs touched (deduplicated count) / max
- Total minutes elapsed / max
- Total dollars estimated / max
- List of every gate fired with its answer (across all iterations)
- Path to `.sdd/loop/work.budget.json` and `.sdd/loop/work.history.jsonl` for further inspection

The lockfile is released **after** the report is emitted so a stale-lock reaper on a subsequent tick sees a complete telemetry trail.

### Post-PR Chain

<!-- Governing: ADR-0030 (Post-PR Chain Pattern in sdd-work), ADR-0010 (Parallel PR Review and Response Skill), ADR-0039 (Two-Stage Cold-Context Review Pipeline), ADR-0024 (qmd as Hard Dependency), SPEC-0020 REQ "Post-PR Chain Invocation", SPEC-0020 REQ "Chain Outcome Telemetry", SPEC-0020 REQ "Bounded Review Pipeline Preservation per Loop Iteration" -->

For every PR opened (and, under `--loop` without `--no-chain`/`--dry-run`, every open prior-tick PR in `work.history.jsonl` whose latest `tracked_prs[].review_outcome` is `"blocked-ci"` or `"interrupted"`), `sdd-work` invokes the Post-PR Chain: `sdd-review`'s cold-context two-stage review pipeline (per SPEC-0009 / ADR-0039, waiting up to `CI Wait Minutes` for pending checks) followed by bounded `sdd-respond` / inline CI-fix work only when eligible. The chain runs in both `--loop` and standard single-shot invocations (including `N == 1`, which MUST invoke separate cold-context Stage 1 `flash` and Stage 2 Adversarial Bug Catcher subagents/processes — never inline self-review) unless `--no-chain` or `--dry-run` is set.

#### Chain sequence (per PR)

1. **Check `--no-chain` / `--dry-run`**: If either is set, skip **both** new-PR chains and prior-tick `"blocked-ci"` / `"interrupted"` drains. Under `--dry-run`, preview planned actions and exit with **zero side effects** (do NOT acquire `work.lock`, do NOT write `.sdd/loop/work.history.jsonl` or `work.budget.json`, do NOT increment `iterations_used`, and do NOT schedule ticks). Under `--no-chain` (without `--dry-run`), record `chain_invoked: false` in `work.history.jsonl`; **omit top-level** `review_outcome`, `respond_invoked`, `respond_invocation_status`, and **omit per-PR** `respond_invoked` / `respond_invocation_status` from every `tracked_prs[]` entry; omit all 6 ADR-0039 fields on newly opened unreviewed PRs while retaining all 6 ADR-0039 fields (including per-PR `review_outcome`) on carried-forward entries (all-or-none). List carried-forward `"blocked-ci"` / `"interrupted"` PRs as pending review in the final report.
2. **Capture initial HEAD SHA & zero-PR check**: For newly opened PRs, record the initial PR HEAD SHA at creation time as `head_sha_at_iteration_start` *before* any Post-PR Chain commits. If `--no-chain` is NOT set and zero PRs opened or entered Post-PR Chain evaluation this tick (e.g., all workers failed pre-PR or only previously-held PRs are carried forward), **omit** `chain_invoked` (never record `chain_invoked: true`), **omit top-level** `review_outcome`, `respond_invoked`, and `respond_invocation_status`, and **omit per-PR** `respond_invoked` / `respond_invocation_status` from every `tracked_prs[]` entry while retaining all 6 ADR-0039 fields (including per-PR `review_outcome`) on carried-forward entries (all-or-none).
3. **Invoke `sdd-review`'s cold two-stage pipeline** on PR #{N} (never inline self-review, including `N == 1`; waiting up to `CI Wait Minutes`; pass `--no-merge` whenever effective draft mode [`--draft` or `Worktrees > PR Mode: draft`] is active OR Step 11a orders multi-PR merges; when `max_dollars > 0`, pass active `--loop` budget share parameters `reserved_share_usd`, `chain_spent_usd`, `effective_max_round_usd`, `started_at`, `max_minutes`, `max_dollars` — when `max_dollars == 0`, skip share reservation and pass `--max-budget-usd <effective_max_round_usd>` only when `effective_max_round_usd > 0`). Nested `sdd-review` MUST NOT touch `work.lock` or `work.budget.json` and returns structured cost/counter/telemetry deltas. Treat standardized `COMMENTED` review headers (`## SDD Review Verdict: APPROVE` / `## SDD Review Verdict: REQUEST_CHANGES`) equivalently to native GitHub `APPROVED` / `CHANGES_REQUESTED` states.
4. **Branch on the 6 review outcomes** (stop cleanly on `"needs-human"`, `"interrupted"`, and `"errored"` — **NEVER** proceed to `sdd-respond` on those three):

   | Outcome | Behavior |
   |---------|----------|
   | `"approve"` | Check merge-conflict / unresolved status. Clean: skip `sdd-respond` (`respond_invoked: false`, `respond_invocation_status: "skipped"`). Conflicted / unresolved: run at most **1** post-review `sdd-respond` rebase/conflict push (see step 5). |
   | `"changes-requested"` | Same as `"approve"`: clean skips (`false`, `"skipped"`); conflicted / unresolved gets at most **1** post-review `sdd-respond` rebase/conflict push (see step 5). |
   | `"blocked-ci"` | **Pending timeout** (zero failing checks after `CI Wait Minutes`): skip `sdd-respond` (`false`, `"skipped"`), leave open in `in-review`. **Red CI — eligible** (predicate below): run at most **1** bounded CI-fix pass (`sdd-respond` / inline CI fix in worktree); if CI turns green within `CI Wait Minutes`, invoke `sdd-review` **once** on the fixed HEAD SHA (telemetry reflects that final review and post-re-review respond status); if CI does NOT turn green (no re-review runs), record `review_outcome: "blocked-ci"`, `respond_invoked: true`, and actual non-`"skipped"` `respond_invocation_status` (`"completed"`, `"accepted"`, `"errored"`, or `"unavailable"`), applying `needs-human-follow-up` immediately if CI failed red. **Red CI — NOT eligible**: ensure `needs-human-follow-up`, skip `sdd-respond`, record `review_outcome: "needs-human"`, `respond_invoked: false`, `respond_invocation_status: "skipped"`. |
   | `"needs-human"` | Ensure `needs-human-follow-up` label on PR #{N} (if not already applied by `sdd-review`); **MUST NOT invoke `sdd-respond`** (no unreviewed push after Stage 2 halt); record `respond_invoked: false`, `respond_invocation_status: "skipped"`. |
   | `"interrupted"` | **MUST NOT invoke `sdd-respond`**; record `respond_invoked: false`, `respond_invocation_status: "skipped"`; leave open in `in-review` for next-tick drain (or at most one same-tick `k > 1` partial-slice solo retry when budget remains and integrity passed). On global ceiling / solo cap, lead drains siblings before writing `work.budget.json`, emitting final report, and releasing `work.lock`. |
   | `"errored"` | Ensure `chain-failed-pre-autofix` label on PR #{N} (if not already applied by `sdd-review`); **MUST NOT invoke `sdd-respond`**; record `respond_invoked: false`; **omit** `respond_invocation_status`. |

5. **Post-review `sdd-respond` rebase / conflict-resolution cap & mandatory re-review**:
   - Post-review `sdd-respond` rebase or conflict-resolution pushes are capped at **at most `1` per PR per tick**. If a conflict remains after the single post-rebase `sdd-review` re-invocation finishes, skip `sdd-respond` (`respond_invoked: false`, `respond_invocation_status: "skipped"`) and leave the PR open in `in-review`.
   - Before allowing that post-review `sdd-respond` push, check active `--loop` budget ceilings (`minutes_elapsed >= max_minutes`, and when `max_dollars > 0`: `(dollars_estimate is not None and dollars_estimate >= max_dollars)` or `remaining_share_usd <= 0`; skip `max_dollars` / `remaining_share_usd` checks when `max_dollars == 0`). If a ceiling blocks the push on a conflicted/unresolved PR, do NOT push — record `review_outcome: "interrupted"`, `respond_invoked: false`, `respond_invocation_status: "skipped"` so next-tick `"interrupted"` drain resumes it.
   - Whenever `sdd-respond` pushes a commit **after** `sdd-review` (`new_head_sha != reviewed_head_sha`), `sdd-respond` **MUST NOT merge** — zero unreviewed post-review commits may merge — and `sdd-work` **MUST** invoke `sdd-review` once on `new_head_sha` in the same tick (recording that final review's outcome and post-re-review respond status). If a `--loop` ceiling trips at/during that re-review, return `review_outcome: "interrupted"`, `respond_invoked: false`, `respond_invocation_status: "skipped"` so next-tick drain re-reviews `new_head_sha`.
   - **Head-SHA-guarded merge race**: if a merge aborts because remote HEAD moved after review, leave the PR unmerged and return `review_outcome: "interrupted"` (`respond_invoked: false`, `respond_invocation_status: "skipped"`) for next-tick drain.
   - On `sdd-respond` error: record `respond_invoked: true`, `respond_invocation_status: "errored"`, emit a one-line warning, and do not block PR creation. Never spin on `sleep` waiting for pending CI — use `schedule` under `--loop`, else report pending checks.

6. **Persisted-fields-only 1-pass `blocked-ci` drain eligibility predicate**:
   A red-CI `"blocked-ci"` PR is eligible for the single pre-review CI-fix pass **if and only if** ALL of the following hold:
   - It is an initial-PR call (never a same-tick post-rebase re-review).
   - The PR does NOT carry the `needs-human-follow-up` label.
   - Across **ALL** prior `work.history.jsonl` records containing this PR (whether `"blocked-ci"` or `"interrupted"`), every record `i >= 0` had:
     - `ritual_rounds == 0`
     - `bug_catcher_rounds == 0`
     - `effective_respond_invoked != true`, where `effective_respond_invoked` is:
       - `entry["respond_invoked"]` when present on the `tracked_prs[]` entry, else
       - top-level `record.get("respond_invoked")` **only** when `record.get("chain_invoked") is True` and `len(record.get("tracked_prs", [])) == 1`, else
       - `false` (for carried-forward multi-PR entries or `chain_invoked != true` ticks)
     - `head_sha_at_iteration_start == head_sha_at_iteration_end == remote_head_sha` (normalizing short vs 40-char SHAs via prefix / `git rev-parse` match against `remote_head_sha`).
   If any condition fails (including same-tick post-rebase re-reviews, prior `"blocked-ci"` drains where `respond_invoked == true` or `ritual_rounds > 0`, prior `"interrupted"` drains after a rebase or Stage 1 push, or any PR carrying `needs-human-follow-up`), **MUST NOT run a second pre-review CI-fix pass** — ensure `needs-human-follow-up` is applied, skip `sdd-respond`, and record `review_outcome: "needs-human"`, `respond_invoked: false`, `respond_invocation_status: "skipped"`.

7. **Telemetry via `sdd-telemetry.py append --skill work --record-json -`**:
   - Pipe the complete JSON object on stdin (`"mode": "loop"` for `--loop` ticks, `"mode": "single-shot"` for single-shot runs).
   - Emit all 6 ADR-0039 per-PR fields (all-or-none per `tracked_prs[]` entry): `review_outcome`, `ritual_rounds`, `bug_catcher_rounds`, `bug_catcher_backend` (one of `"carbon-then-claude-code"`, `"claude-code-opus-high"`, `"claude-code"`, `"gemini-carbon-high"`, `"inherit"`, `"skipped"`), `fallback_reason`, `post_stage2_ripple_checked`.
   - **Final-invocation rule**: When `sdd-review` ran more than once on a PR in the tick (after CI fix or rebase), all 6 ADR-0039 fields plus top-level/per-PR `respond_invoked` and `respond_invocation_status` describe the **final** `sdd-review` invocation (and whether `sdd-respond` ran **after** it), while iteration-level `agents_dispatched_this_iter`, `tokens_in_this_iter`, `tokens_out_this_iter`, `dollars_this_iter`, `comments_pushed`, and `budget_snapshot` sum across **all** invocations.
   - **Multi-PR worst-outcome rollup** (`len(tracked_prs) > 1`, `chain_invoked == true`): entries processed this tick include `respond_invoked` (plus all 6 ADR-0039 fields and status unless `"errored"`); carried-forward entries omit `respond_invoked` and `respond_invocation_status`. Top-level `review_outcome` = worst processed outcome (`"errored"` > `"interrupted"` > `"needs-human"` > `"blocked-ci"` > `"changes-requested"` > `"approve"`); top-level `respond_invoked` = `true` iff any processed entry has `respond_invoked == true`; top-level `respond_invocation_status` = worst non-`"skipped"` status (`"errored"` > `"unavailable"` > `"accepted"` > `"completed"`), or `"skipped"` when `respond_invoked == false` (omitted if top-level `review_outcome == "errored"`).
   - **`skipped_lock` ticks**: omit `chain_invoked`, `review_outcome`, `respond_invoked`, and `respond_invocation_status` even when `--no-chain` is set.
   - Non-loop single-shot `sdd-work` emits the same chain outcome fields as a single-line write to `{sdd-root}/.sdd/loop/work.history.jsonl`.

#### Failure modes (summary)

| Failure / Case | Behavior |
|----------------|----------|
| User passed `--no-chain` | Skip new-PR chains and prior-tick drains; record `chain_invoked: false`, omit top-level `review_outcome`/`respond_*` and per-PR `respond_*` (omit all 6 ADR-0039 fields on newly opened unreviewed PRs; keep all 6 incl. `review_outcome` on carried-forward PRs); list pending `"blocked-ci"`/`"interrupted"` PRs in final report. |
| User passed `--dry-run` | Log preview; skip new-PR chains and prior-tick drains; write zero `.sdd/loop/` files (no `work.lock` / `work.history.jsonl` / `work.budget.json` mutation, no `iterations_used` bump). |
| Zero PRs entered chain (no `--no-chain`) | Omit `chain_invoked` (never `true`), omit top-level `review_outcome`/`respond_*` and per-PR `respond_*`; keep all 6 ADR-0039 fields (incl. per-PR `review_outcome`) on carried-forward entries. |
| `"approve"` / `"changes-requested"`, clean | Skip `sdd-respond`; `respond_invoked: false`, `respond_invocation_status: "skipped"`. |
| `"approve"` / `"changes-requested"`, conflicted/unresolved | Pre-check `--loop` ceilings (`"interrupted"` if blocked); max `1` `sdd-respond` push; **always** re-invoke `sdd-review` on `new_head_sha` in same tick (never merge unreviewed). |
| Merge race (remote HEAD moved before merge) | Abort merge; leave unmerged; record `"interrupted"`, `false`, `"skipped"` for next-tick drain. |
| `"blocked-ci"`, pending timeout (0 red checks) | Skip `sdd-respond`; `"blocked-ci"`, `respond_invoked: false`, `respond_invocation_status: "skipped"`; leave open `in-review`. |
| `"blocked-ci"`, red CI (eligible per predicate) | Max `1` bounded CI-fix pass; if green within `CI Wait Minutes`, invoke `sdd-review` once on fixed SHA; else `"blocked-ci"`, `respond_invoked: true`, actual non-`"skipped"` status (label `needs-human-follow-up` if red). |
| `"blocked-ci"`, red CI (ineligible per predicate) | Ensure `needs-human-follow-up`; skip `sdd-respond`; `"needs-human"`, `respond_invoked: false`, `respond_invocation_status: "skipped"`. |
| `"needs-human"` (Round-cap, runtime hold, integrity failure, degraded fallback) | Ensure `needs-human-follow-up`; **skip `sdd-respond`**; `respond_invoked: false`, `respond_invocation_status: "skipped"`. |
| `"interrupted"` (wall-clock, share-exhausted cost, user interrupt) | **Skip `sdd-respond`**; `respond_invoked: false`, `respond_invocation_status: "skipped"`; leave open `in-review` (or bounded `k > 1` solo retry). Lead drains siblings before writing budget/report and releasing `work.lock`. |
| `"errored"` (qmd unreachable, diff error, `never` fallback) | Ensure `chain-failed-pre-autofix`; **skip `sdd-respond`**; `respond_invoked: false`; omit `respond_invocation_status`. |
| `sdd-respond` errors | Record `respond_invoked: true`, `respond_invocation_status: "errored"`; one-line warning; PR creation NOT blocked. |

#### Concurrency under `--loop`

Each PR's Post-PR Chain runs in parallel up to `Max Agents`, with **single-writer ownership**: the `sdd-work` lead owns `work.lock`, `work.budget.json`, and `work.history.jsonl` (no separate `review.budget.json`) and reserves `available_dollars / M` per concurrent chain. Nested `sdd-review` calls return structured cost/counter/telemetry deltas; on a global ceiling or solo (`k == 1`) `"interrupted"` return, the lead stops new dispatches and **drains all in-flight siblings** before writing `work.budget.json` / `work.history.jsonl`, emitting the final report, and releasing `work.lock`. Per-PR hold gates (`max-rounds-reached`, `bug-catcher-runtime-error`) record `answer: "hold"` (never `"stop"`) so sibling PRs and subsequent ticks proceed.

ADR-0028's iteration-entry gates fire **before** the chain. Once a PR is opened (or drained), its chain runs unconditionally unless `--no-chain` or `--dry-run` is set.

#### Cost accounting

Under `--loop`, the `sdd-work` lead is the sole writer of `work.budget.json` (no separate `review.budget.json`). Returned `claude -p` (`total_cost_usd` / `usage` × `#### Loop Cost Rates` / conservative non-reclaimed `round_budget_usd` on no-envelope timeout or post-launch crash) and tracked `run_workflow` spend deltas from **all** Post-PR Chain invocations (including earlier invocations when a PR is re-reviewed after CI fix or rebase) are folded directly into `work.budget.json` (`dollars_estimate`, `agents_dispatched`, `comments_pushed`, `merges_attempted`) and `work.history.jsonl` (`dollars_this_iter`, `agents_dispatched_this_iter`). Uninstrumented Antigravity subagent `tokens_in` / `tokens_out` remain JSON `null` when unavailable outside `run_workflow`, while `claude -p` USD spend is still tracked (`rate_table_source: "claude-cli-json"` or `"{memory-file} SDD config + claude-cli-json"`).

#### Why this preserves ADR-0010 & ADR-0039

Each `sdd-review` call executes at most **one** bounded two-stage convergence pipeline per PR per SPEC-0009 / ADR-0039: Stage 1 (`1..effective_max_rounds`, default `10`), Stage 2 (default `carbon-then-claude-code`: Phase 2a `1..effective_max_rounds` + Phase 2b `1..effective_opus_max` [default `3`]; single-phase backends: `1..effective_max_rounds`), max `2` conditional post-Stage-2 ripple checks, and max `1` code-editing ripple re-entry into Stage 2. Within a single `sdd-work` tick, `sdd-review` may be re-invoked on the same PR **only** in these exact three bounded cases:

1. At most **once** after an entry `review_outcome: "blocked-ci"` (0 Stage 1/2 rounds) when the single bounded CI-fix pass turns CI green within `CI Wait Minutes`.
2. At most **once** after an `sdd-respond` rebase or conflict-resolution push following `"approve"` or `"changes-requested"` (so at most two completed two-stage pipelines can run on one PR in a single tick, and zero unreviewed post-rebase commits merge).
3. At most **once** as a solo retry under remaining tick budget when a concurrent `k > 1` slice returned `review_outcome: "interrupted"` on its partial `1/k` dollar reservation (never on a `"needs-human"` integrity hold).

### Resume

`--resume` recovers budget counters from the most recent `{sdd-root}/.sdd/loop/work.history.jsonl` line per `{plugin-root}/references/loop-telemetry.md` § Resume Contract (resetting `qmd_failures_consecutive` to `0` when the prior run halted with `"qmd_unreachable"` in `stop_conditions_fired` or restored `qmd_failures_consecutive >= 2`). Gate evaluations are recomputed (no-replay rule); the lockfile is treated as stale per the lease-expiry rule (`now_utc > lease_expires_at`). Reconcile `tracked_prs[]` and `active_worktrees[]` from the **most recent non-`skipped_lock` record** (falling back to latest record per PR) using fork-aware/exit-checked remote HEAD resolution and case-insensitive hex-prefix SHA matching (skipping with warning on transient remote read errors rather than firing a false `resume-divergence` gate), with no external probing substituted.

### Telemetry

Every iteration appends a line to `.sdd/loop/work.history.jsonl` and emits the stdout status block. Skipped ticks (lockfile contention) MUST also append a line with `outcome: "skipped_lock"` and MUST NOT increment `iterations_used`. Schema details in `{plugin-root}/references/loop-telemetry.md`.

### Loop Mode Rules

- Pair `sdd-work --loop` with Antigravity's `schedule` tool for tick cadence — the skill enforces only intra-iteration semantics
- MUST acquire the lockfile on entry, before any other work (except `--dry-run`, which previews planned actions and exits before touching `.sdd/loop/`), per `{plugin-root}/references/loop-primitives.md` § Acquisition flow
- MUST evaluate lease expiry (`now_utc > lease_expires_at`) as the **sole** staleness signal; renew the lease immediately before and after blocking steps (with lease TTL longer than the longest expected single step, default 30 min) and check `owner_id` before releasing the lock; worktree presence and subagent state MUST NOT be consulted
- Prefer `/goal` for single-session completion, `/schedule` (`automation` skill) for cross-session ticks, and `run_workflow` (`with_budget` + `tokens_used()`) for hard-capped multi-iteration runs; record `null` (never fake `0`) when token counts are unavailable outside `run_workflow`
- MUST persist the budget atomically (write-temp + rename) on every tick
- MUST record active ceilings on first write so `--resume` cannot silently widen them
- MUST deduplicate `prs_touched` (a PR re-touched across iterations counts once)
- MUST emit the stdout status block on every iteration including skipped ticks
- MUST append a `history.jsonl` line on every iteration including skipped ticks
- MUST NOT increment `iterations_used` for a skipped tick
- MUST NOT cache or reuse a prior iteration's gate answer; every gate is re-evaluated on every tick
- MUST refuse to start an iteration when any prior `gates[]` entry recorded `answer == "stop"` (condition #10); per-PR hold gates (`max-rounds-reached`, `bug-catcher-runtime-error`) MUST use `answer: "hold"` (never `"stop"`)
- MUST NOT pick up issues labeled `in-progress` by a sibling iteration's worktree (concurrency invariant)
- MUST signal qmd unreachability via stderr token `qmd-unreachable` OR exit code `EX_QMD_UNREACHABLE=78` (the wrapped skill emits; the loop layer detects)
- MUST emit the final report **before** releasing the lockfile on any halt path
- MUST invoke the Post-PR Chain (cold two-stage `sdd-review`, never inline self-review including `N == 1`) for every PR opened in an iteration unless `--no-chain` or `--dry-run` is set
- Under `--loop` (unless `--no-chain` or `--dry-run`), MUST drain open prior-tick PRs whose latest `tracked_prs[].review_outcome` is `"blocked-ci"` or `"interrupted"` before `Backlog-Empty Stop` (when `--no-chain` or `--dry-run` is set, suppress drain and exempt those PRs from blocking Condition #1; `--no-chain` lists them pending in the final report, and `--dry-run` writes zero `.sdd/loop/` files)
- The post-PR chain MUST also run on **non-loop** `sdd-work` invocations (single-shot mode); the chain is not gated by `--loop` (per ADR-0030 sub-decision 1)
- Each `sdd-review` call MUST execute at most one bounded two-stage convergence pipeline per PR; same-tick re-invocation is permitted ONLY in the three bounded cases (post-`blocked-ci` green CI, post-rebase `new_head_sha`, `k > 1` partial-slice solo retry) per ADR-0010 & ADR-0039
- MUST record each newly opened PR's initial HEAD SHA as `head_sha_at_iteration_start` *before* Post-PR Chain commits, apply the persisted-fields-only 1-pass `blocked-ci` drain eligibility predicate, and ALWAYS re-invoke `sdd-review` on `new_head_sha` after any post-review `sdd-respond` rebase/conflict push (never merge unreviewed commits)
- WHEN `sdd-review` exits with `review_outcome: "errored"` THEN MUST ensure `chain-failed-pre-autofix` label, MUST NOT invoke `sdd-respond`, MUST record `respond_invoked: false`, and MUST omit `respond_invocation_status`
- WHEN `sdd-review` exits with `"needs-human"` THEN MUST ensure `needs-human-follow-up` label, **MUST NOT invoke `sdd-respond`**, and MUST record `respond_invoked: false`, `respond_invocation_status: "skipped"`
- WHEN `sdd-review` exits with `"interrupted"` THEN MUST NOT invoke `sdd-respond`, MUST record `respond_invoked: false`, `respond_invocation_status: "skipped"`, and leave PR open `in-review` (draining siblings before writing budget/report and releasing `work.lock` on global ceiling / solo cap)
- The `sdd-respond` / inline CI-fix stage MUST be bounded and non-blocking on pending CI — do NOT spin on `sleep`; use Antigravity's `schedule` tool for follow-up checks when needed
- **Single-writer ownership**: `sdd-work` lead is sole owner of `work.lock` and sole writer of `work.budget.json` (no separate `review.budget.json`); reserve `available_dollars / M` across parallel chains and fold returned `claude -p` (`total_cost_usd` / conservative `round_budget_usd`) and `run_workflow` spend deltas from ALL invocations into `work.budget.json` and `work.history.jsonl`
