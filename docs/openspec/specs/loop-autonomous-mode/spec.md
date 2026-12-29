---
status: approved
date: 2026-12-28
implements: [ADR-0028, ADR-0030, ADR-0038, ADR-0039]
requires: [SPEC-0015]
extends: [SPEC-0009]
---

# SPEC-0020: /loop Autonomous Mode for /sdd:work and /sdd:review

## Graph Edges

- **Implements:** ADR-0028 — Skill-side `--loop` autonomous mode contract
- **Implements:** ADR-0030 — Post-PR chain from `sdd-work` into `sdd-review` and `sdd-respond`
- **Implements:** ADR-0038 — Antigravity-native runtime mapping (`schedule`, `run_workflow`, lease locking)
- **Implements:** ADR-0039 — Two-stage cold-context review pipeline, unattended fallback/round-cap defaults, and per-PR review telemetry
- **Requires:** [SPEC-0015](../parallel-agent-coordination/spec.md) — Issue lifecycle labels and worktree preservation rules
- **Extends:** [SPEC-0009](../parallel-pr-review/spec.md) — Two-stage PR review pipeline wrapped by `--loop` and Post-PR Chain

## Overview

Defines how `sdd-work` and `sdd-review` cooperate with the runtime loop scheduler (`schedule` / `run_workflow`) so users can grind a backlog (or watch a single PR) autonomously without losing the user-in-the-loop preference. The contract is opt-in via a `--loop` flag on each skill: the runtime re-invokes the skill, and the skill enforces stop conditions, concurrency, user-prompt gates, budget ceilings, and inter-iteration telemetry. In addition to the loop iteration mechanics, this spec governs the post-PR chain pattern that hands off PR follow-up from `sdd-work` to `sdd-review` (cold-context two-stage review pipeline per SPEC-0009 / ADR-0039) and then to `sdd-respond` (or an inline CI-fix loop in the worktree), per ADR-0030.

This spec realizes ADR-0028 (as amended for Antigravity by ADR-0038) by translating its sub-decisions into RFC 2119 requirements. It covers the CLI surface for both skills, the twelve stop conditions (iteration / PR / wall-clock / dollar budgets, repeated failure, dependency cycle, user interrupt, lockfile contention, qmd-unreachable, and prior-gate stop), the lock-and-skip concurrency model with **heartbeat/lease expiry** as the sole staleness signal, the six ADR-0028 iteration-entry `ask_question` gates (backlog drift, ambiguous criteria, budget escalation, post-feedback merge, force-unlock, repeated failure), plus the resume-divergence gate and the two ADR-0039 intra-review hold/escalation gate records (`max-rounds-reached`, `bug-catcher-runtime-error`), the on-disk artifacts (`.sdd/loop/{skill}.lock`, `.budget.json`, `.history.jsonl`), the resume contract for crash recovery, and the single-PR `sdd-review --loop --pr <N>` watch mode.

This spec is not web-facing. No public HTTP surface is created; ADR-0018 security-by-default does not apply. All artifacts are project-local under `.sdd/loop/` and treated as treat-as-secret by default per the sensitive-content note in this spec's "Telemetry Schema" requirement.

## Requirements

### Requirement: Loop Mode Opt-In

`/sdd:work` and `/sdd:review` MUST accept a `--loop` flag that opts into autonomous mode. The flag MUST be off by default; absence of the flag MUST preserve the pre-existing skill behavior unchanged. Loop mode MUST NOT modify the runtime `/loop` skill — re-invocation cadence remains `/loop`'s concern; everything inside an iteration is the wrapped skill's concern.

#### Scenario: User invokes the skill without --loop

- **WHEN** a user runs `/sdd:work SPEC-0019` with no `--loop` flag
- **THEN** the skill MUST behave exactly as it does today (single invocation, no lockfile, no budget file, no history line)
- **AND** the skill MUST NOT create `.sdd/loop/` or any artifact under it

#### Scenario: User invokes the skill with --loop under /loop

- **WHEN** a user runs `/loop /sdd:work --loop`
- **THEN** the runtime `/loop` MUST handle iteration scheduling
- **AND** the wrapped skill MUST enter the autonomous-mode contract (stop-condition evaluation, lockfile, budget, telemetry) on every tick

### Requirement: CLI Surface for Loop Controls

When `--loop` is set, both skills MUST accept the following flags. All flags MUST be optional with the documented conservative defaults.

| Flag | Applies to | Default | Purpose |
|------|-----------|---------|---------|
| `--max-iterations N` | both | 5 | Iteration ceiling across the loop run |
| `--max-prs N` | both | 20 | Distinct-PR ceiling across the loop run |
| `--max-minutes N` | both | 60 | Wall-clock ceiling across the loop run |
| `--max-dollars N` | both | 25 | Dollar-cost ceiling; `0` disables the cost ceiling |
| `--lock={skip\|wait\|force}` | both | `skip` | Concurrency mode on lockfile contention |
| `--resume` | both | off | Recover state from the most recent `history.jsonl` line |
| `--budget-file PATH` | both | `.sdd/loop/{skill}.budget.json` | Override the budget-file location |
| `--pr N` | review | none | Single-PR watch mode (see "Single-PR Review Loop Semantics") |

Budgets MUST be inclusive across the entire loop run, not per-iteration.

#### Scenario: Conservative defaults applied when no flags are passed

- **WHEN** a user runs `/loop /sdd:work --loop` with no budget flags
- **THEN** the skill MUST apply: `max_iterations=5`, `max_prs=20`, `max_minutes=60`, `max_dollars=25`, `lock=skip`
- **AND** these defaults MUST be recorded in `budget.json` on first write so resume cannot silently change them

#### Scenario: User widens a budget explicitly

- **WHEN** a user runs `/loop /sdd:work --loop --max-prs 50 --max-dollars 100`
- **THEN** the skill MUST honor those values
- **AND** the recorded `budget.json` MUST reflect them as the active ceilings

### Requirement: Backlog-Empty Stop (Condition #1)

`/sdd:work --loop` MUST stop when the filtered backlog (unblocked, unworked, in-scope issues) is empty on entry **AND** (when `--no-chain` is NOT active) zero open PRs tracked in `work.history.jsonl` have a latest `tracked_prs[].review_outcome` of `"blocked-ci"` or `"interrupted"` awaiting Post-PR Chain completion (when `--no-chain` IS active, Post-PR Chain draining is suppressed, so carried-forward `"blocked-ci"` / `"interrupted"` PRs do NOT block Condition #1 and MUST instead be listed as pending review in the final report). The skill MUST emit a final report naming the empty queue as the stop cause and MUST release the lockfile.

#### Scenario: Loop run completes the backlog

- **WHEN** `/sdd:work --loop` enters iteration N and discovery returns zero workable issues and zero pending `"blocked-ci"` / `"interrupted"` PRs
- **THEN** the skill MUST stop the loop, emit a final report ("Backlog empty — N iterations used, M PRs touched"), and release the lockfile
- **AND** MUST NOT signal `/loop` to schedule another tick

### Requirement: Terminal-PR Stop (Condition #2)

`/sdd:review --loop --pr <N>` MUST stop when the target PR reaches a terminal state: merged, closed, or labeled with the project's configured do-not-merge label.

#### Scenario: PR is merged between iterations

- **WHEN** `/sdd:review --loop --pr 142` enters iteration N and PR #142's tracker state is `merged`
- **THEN** the skill MUST stop the loop and report "PR #142 reached terminal state: merged"
- **AND** MUST release the lockfile and not signal another tick

### Requirement: Iteration Budget Stop (Condition #3)

The loop MUST stop when `iterations_used >= max_iterations`. The check MUST run on entry to each tick, after lockfile acquisition and before the gate block. The recorded stop cause MUST be `iteration_budget`.

#### Scenario: Iteration ceiling reached

- **WHEN** `iterations_used` would become 6 on the 6th tick of a run with `max_iterations=5`
- **THEN** the skill MUST stop on entry to that tick and record `stop_conditions_fired: ["iteration_budget"]` in the final history line

### Requirement: PR-Touch Budget Stop (Condition #4)

The loop MUST stop when `len(prs_touched) >= max_prs`. The set MUST be deduplicated — a PR re-reviewed across two iterations counts once. For `/sdd:review --loop --pr <N>` the dimension MUST be inactive (see "Single-PR Review Loop Semantics") and MUST NOT trigger this stop.

#### Scenario: PR-touch ceiling reached mid-iteration

- **WHEN** `/sdd:work --loop --max-prs 5` would open a sixth distinct PR in an iteration
- **THEN** the skill MUST stop the iteration after the fifth PR opens, record the cause as `prs_touched_budget`, and not schedule another tick

#### Scenario: Single-PR review mode does not trigger this stop

- **WHEN** `/sdd:review --loop --pr 142` runs for ten iterations
- **THEN** `prs_touched` MUST remain `["#142"]` and MUST NOT trip condition #4

### Requirement: Wall-Clock Budget Stop (Condition #5)

The loop MUST stop when `minutes_elapsed >= max_minutes`. The clock MUST start at the recorded `started_at` in `budget.json` and MUST persist across `--resume`. Whenever `sdd-review` runs under an active `--loop` budget (both standalone `sdd-review --loop` **and** `sdd-work --loop`'s Post-PR Chain), this check MUST run both on tick entry AND **before launching each Stage 1 or Stage 2 review round** so a multi-round pipeline cannot silently overrun the ceiling mid-tick. On mid-pipeline breach:
- **Nested inside `sdd-work --loop`'s Post-PR Chain**: halt before starting the next round and return `review_outcome: "interrupted"` (with cost/counter deltas and interrupt cause) to the `sdd-work` lead — MUST NOT release `work.lock`, write `work.budget.json`, or emit a loop final report. The `sdd-work` lead stops new dispatches, drains in-flight siblings, records `stop_conditions_fired: ["wall_clock_budget"]`, emits the final report, and releases `work.lock`.
- **Standalone `sdd-review --loop`**: stop new dispatches across pairs, drain any in-flight sibling pair step, leave interrupted PRs unmerged with `review_outcome: "interrupted"`, update `review.budget.json` and `review.history.jsonl` (`stop_conditions_fired: ["wall_clock_budget"]`), emit the final report, and release `review.lock`.

#### Scenario: Wall-clock ceiling reached

- **WHEN** `/sdd:review --loop --max-minutes 30` enters its 5th tick at minute 31 of the run
- **THEN** the skill MUST stop on entry and record `stop_conditions_fired: ["wall_clock_budget"]`

### Requirement: Repeated-Failure Stop (Condition #6)

The loop MUST detect when the same issue or PR has failed in two consecutive iterations with the same root-cause signature. On detection the skill MUST trigger the "Repeated Failure" `AskUserQuestion` gate (see "AskUserQuestion Gates") rather than silently halt. If the user answers `stop`, the loop halts; otherwise it continues per the user's choice.

#### Scenario: Same issue fails twice with the same error

- **WHEN** issue #44 fails iteration 2 with root cause "tests failing in module X" and fails iteration 3 with the same root cause
- **THEN** on iteration 3's exit the skill MUST fire the Repeated Failure gate naming #44 and the root cause
- **AND** the user's answer MUST be recorded in the next iteration's `gates[]` entry

### Requirement: Dependency-Cycle Stop (Condition #7)

`/sdd:work --loop` MUST stop when issue-dependency analysis (per SPEC-0015 Layer 2 machine-readable dependencies) detects a cycle in the workable backlog. The skill MUST surface the cycle's edges and request manual resolution; it MUST NOT attempt to break the cycle automatically.

#### Scenario: Two issues block each other

- **WHEN** `/sdd:work --loop` discovers that issue #50 has `Blocks: #51` and issue #51 has `Blocks: #50`
- **THEN** the skill MUST stop, emit "Dependency cycle detected: #50 ↔ #51 — please resolve manually"
- **AND** MUST NOT attempt to pick either issue

### Requirement: User Interrupt Stop (Condition #8)

The loop MUST honor user-initiated interrupts (Ctrl-C, session close, explicit `/loop stop`) by completing the current iteration's already-dispatched work without dispatching new work, then releasing the lockfile and emitting a final report. The interrupt MUST NOT leave half-states (orphaned worktrees from this iteration, dangling labels, partially-pushed branches).

#### Scenario: User presses Ctrl-C mid-iteration

- **WHEN** the user interrupts a `/sdd:work --loop` run while three workers are mid-implementation
- **THEN** the skill MUST allow the three in-flight workers to drain (push or report failure), release the lockfile, and emit a final report
- **AND** MUST NOT dispatch a fourth worker after the interrupt was received
- **AND** MUST NOT signal `/loop` to schedule another tick

### Requirement: Lockfile Contention Skip (Condition #9)

When the lockfile holds an active lease (`now_utc <= lease_expires_at`, or an unparseable timestamp treated as active) and `--lock` is `skip` (the default), the new iteration MUST skip with a one-line note ("Previous iteration N still active (owner {owner_id}, lease until {lease_expires_at}) — skipping this tick") and MUST NOT advance any counters. When `--lock=wait`, the new iteration MUST block until the lease expires or releases, bounded by `max_minutes`. When `--lock=force`, the skill MUST trigger the "Force-Unlock" `ask_question` gate before overriding the lock.

#### Scenario: Default skip on active previous lease

- **WHEN** `sdd-work --loop` ticks while `.sdd/loop/work.lock` has `lease_expires_at` in the future (`now_utc <= lease_expires_at`)
- **THEN** the skill MUST emit the one-line skip note, NOT increment `iterations_used`, and return so the scheduler can fire the next tick

#### Scenario: Wait mode blocks until lock releases

- **WHEN** the user passes `--lock=wait --max-minutes 60` and the lock is held
- **THEN** the skill MUST block (polling at a reasonable interval) until the lock releases or expires, or `minutes_elapsed >= max_minutes`
- **AND** if the wait exceeds `max_minutes`, the wall-clock budget stop MUST fire

### Requirement: Prior-Gate-Stop Honor (Condition #10)

If any prior `AskUserQuestion` gate in this loop run answered **`"stop"`**, the loop MUST treat the run as halted and MUST NOT re-prompt or re-dispatch on subsequent ticks. The recorded stop cause MUST cite the originating gate.

Per-PR holds (such as unattended Round-`Max Rounds` exhaustion or installed-`claude` runtime errors under `ask-on-error`) MUST be recorded with `answer: "hold"` (NEVER `"stop"`). `answer: "hold"` holds **only that PR** and MUST NOT trigger Condition #10 or halt other PRs or subsequent loop ticks.

#### Scenario: User stopped at a gate two iterations ago

- **WHEN** the budget-escalation gate in iteration 3 returned `stop` and `/loop` fires a 4th tick anyway
- **THEN** the skill MUST detect the prior `stop` answer in `history.jsonl`, emit "Loop already stopped at gate budget-escalation in iteration 3", release the lockfile, and not run the iteration

### Requirement: qmd-Unreachable Stop (Condition #11)

The loop MUST stop after qmd has been unreachable for two consecutive iterations. The wrapped skill (governed by ADR-0024) MUST signal qmd-unreachable by exiting non-zero AND either (a) emitting a stderr line containing the literal token `qmd-unreachable`, OR (b) exiting with reserved exit code `EX_QMD_UNREACHABLE=78`. The loop MUST track a `qmd_failures_consecutive` counter in `budget.json`. Any successful iteration MUST reset the counter to zero. On the second consecutive failure the loop MUST halt with a user-facing message naming ADR-0024 and instructing the user to fix qmd before resuming.

#### Scenario: Single transient outage recovers

- **WHEN** iteration 2 emits `qmd-unreachable` on stderr and exits 78, but iteration 3 succeeds
- **THEN** the skill MUST set `qmd_failures_consecutive=1` after iteration 2 and reset it to `0` after iteration 3
- **AND** the loop MUST continue normally

#### Scenario: Two consecutive failures halt the loop

- **WHEN** iterations 2 and 3 both signal qmd-unreachable
- **THEN** on iteration 3's exit the skill MUST stop the loop, emit "qmd unreachable for 2 iterations — fix per ADR-0024 (e.g., restart qmd daemon) and resume", and capture the last error
- **AND** MUST record `stop_conditions_fired: ["qmd_unreachable"]` in the final history line

### Requirement: Cost Budget Stop (Condition #12)

For bounded multi-iteration or parallel fan-out runs, `run_workflow` enforces `max_tokens`, `max_agents`, and `max_seconds` natively via `with_budget(...)` and exposes exact `tokens_used()` counts. The loop MUST stop on condition #12 when `dollars_estimate` is non-null, `max_dollars > 0`, AND `dollars_estimate >= max_dollars`. Whenever `sdd-review` runs under an active `--loop` budget (both standalone `sdd-review --loop` **and** `sdd-work --loop`'s Post-PR Chain), this check MUST run both on tick entry AND **before launching each Stage 1 or Stage 2 review round**, subject to **single-writer budget ownership** and **per-run dollar share reservation**:

- **Single-writer owner**: Only the **top-level loop lead** (`sdd-work` lead for `work.{lock,budget.json,history.jsonl}`; standalone `sdd-review --loop` lead for `review.{lock,budget.json,history.jsonl}`) MAY write `budget.json`, append `history.jsonl`, or acquire/renew/release `{skill}.lock`. Workers, reviewers, responders, and nested Post-PR Chain `sdd-review` invocations MUST return structured cost/counter/telemetry deltas to the top-level lead and MUST NOT write `budget.json` or release `.sdd/loop/*.lock` directly.
- **Per-run share reservation**: When `max_dollars > 0`, the top-level lead initializes `spent_dollars = dollars_estimate if dollars_estimate is not None else 0.0` before launching the first `claude -p` round (so `--max-budget-usd <round_budget_usd>` is **always** passed from Round 1) and tracks `in_flight_reserved_dollars` (`available_dollars = max_dollars - spent_dollars - in_flight_reserved_dollars`, maintaining `spent_dollars + sum(in_flight_reserved_dollars) <= max_dollars`). Before launching `k` concurrent runs (overlapping Stage 2 pairs up to `Max Pairs`, or parallel per-PR Post-PR Chains up to `Max Agents`), the lead reserves an equal share `reserved_share_usd = available_dollars / k` per run and tracks cumulative per-chain spend `chain_spent_usd` (starting at `0.0`, adding each round's `claude -p` `total_cost_usd` — or `usage` × `#### Loop Cost Rates`, or conservative `effective_round_cost_usd = round_budget_usd` when `--max-budget-usd` was passed and no cost envelope was emitted — plus any tracked `run_workflow` subagent spend in that pipeline). Before **every** Stage 1 or Stage 2 round, compute `remaining_share_usd = reserved_share_usd - chain_spent_usd` and **`round_budget_usd = min(effective_max_round_usd, remaining_share_usd)`** (when `effective_max_round_usd > 0` [default `Review > Bug Catcher Max Round USD = 5.00`, `--max-round-usd`], else `remaining_share_usd`):
  - Before a **`claude -p` round** — OR an **in-harness** (`flash` / `Gemini Carbon (High)` / `inherit`) round **when `#### Loop Cost Rates` is configured** — if `remaining_share_usd <= 0` or global `dollars_estimate >= max_dollars`, **do NOT launch the round** — halt immediately and return `review_outcome: "interrupted"` (with `chain_spent_usd` and counter deltas) to the top-level lead; when `#### Loop Cost Rates` is **NOT** configured, `$0`-rate in-harness rounds (including `Bug Catcher Fallback: always` Carbon fallback at `current_head_sha != carbon_clean_sha` and post-Stage-2 `flash` ripple checks) remain eligible whenever global `dollars_estimate < max_dollars` and `minutes_elapsed < max_minutes`.
  - Pass **`--max-budget-usd <round_budget_usd>`** to `claude -p` so a single timeout never consumes the entire `reserved_share_usd` and cumulative spend cannot exceed `reserved_share_usd`. Reclaim unspent `reserved_share_usd - chain_spent_usd` when each run completes (except any timed-out/crashed invocation's conservatively charged `round_budget_usd`).

If `claude -p --output-format json` returns `subtype == "error_max_budget_usd"` AND SPEC-0009's post-run SHA/status integrity check passed:
- When **share/loop budget was exhausted (`round_budget_usd == remaining_share_usd`)** (or `remaining_share_usd <= 0` before launching a `claude -p` / rated in-harness round), return cumulative `chain_spent_usd` / `total_cost_usd` and `review_outcome: "interrupted"` to the top-level lead — MUST NOT treat as a runtime CLI failure or fall back to `Gemini Carbon (High)` (even under `Bug Catcher Fallback: always`), and nested `sdd-review` MUST NOT touch `work.budget.json` or `work.lock`. When global `dollars_estimate >= max_dollars` OR a solo (`k == 1`) unshared run hit `remaining_share_usd`, the top-level lead stops new dispatches, drains all in-flight siblings, records `stop_conditions_fired: ["cost_budget"]`, emits the final report, and releases its lockfile. If a concurrent run (`k > 1`) hit only its partial `1/k` slice (never on a `"needs-human"` integrity hold) and unspent budget remains after siblings settle, the top-level lead MAY run one solo retry with `--max-budget-usd (min(effective_max_round_usd, max_dollars - dollars_estimate))` or leave the PR `"interrupted"` for next-tick drain.
- When only the **per-round cap** hit while share remains (`round_budget_usd < remaining_share_usd`), record `total_cost_usd` against `chain_spent_usd` / `dollars_estimate`, MUST NOT return `"interrupted"` or fire Condition #12 (while `dollars_estimate < max_dollars`), and handle under SPEC-0009 `Bug Catcher Fallback` (`ask-on-error` `--loop` holds only that PR with `bug-catcher-runtime-error` `answer: "hold"`; `always` falls back to Carbon with `fallback_reason: "claude-round-budget-exceeded"`; `never` returns `"errored"`).

If SPEC-0009's post-run SHA/status integrity check failed on that run, the review MUST instead return `review_outcome: "needs-human"` (applying `needs-human-follow-up` when reachable) while still returning cumulative `chain_spent_usd` / reported `total_cost_usd` (or conservative `round_budget_usd` when `--max-budget-usd` was passed and no cost envelope was emitted) to the top-level lead so Condition #12 is still evaluated.

`dollars_estimate` is accumulated from two verified sources:

1. **Antigravity subagent / `run_workflow` cost**: `Σ(tokens_in × rate_in + tokens_out × rate_out)` ONLY when exact token counts are available AND the active project memory file (`AGENTS.md` / `GEMINI.md` / `CLAUDE.md`) declares a `#### Loop Cost Rates` block under `### SDD Configuration` (no vendor dollar rate table is compiled into the plugin).
2. **`claude -p --output-format json` spend**: Parse `total_cost_usd` (or `usage.input_tokens` / `usage.output_tokens` × `#### Loop Cost Rates` when `total_cost_usd` is absent) directly from the Claude Code JSON result envelope and add it to `dollars_estimate`. Because `claude -p --output-format json` emits its envelope only at process exit, whenever `claude -p` was launched with `--max-budget-usd <round_budget_usd>` and ends without a parseable cost envelope (e.g., `subprocess.TimeoutExpired` or post-launch crash, excluding pre-exec `claude-cli-absent` at `$0`), conservatively charge **`round_budget_usd`** (NOT the entire `reserved_share_usd`; `cost_estimated_from_max_budget: true`) against `chain_spent_usd` and `dollars_estimate` and do NOT reclaim that invocation's `round_budget_usd`. On a default `--max-dollars 25` solo run (`k == 1`, `round_budget_usd = $5.00`), one timeout charges `$5.00 < $25.00`, so Condition #12 does **not** fire: `ask-on-error` `--loop` holds only that PR (`answer: "hold"`) and `always` retains `$20.00` for Carbon fallback. Condition #12 fires only if adding `round_budget_usd` pushes global `dollars_estimate >= max_dollars`. If `--max-budget-usd` was not passed, record `total_cost_usd: null` with a one-line warning.

The chosen source MUST be recorded in `budget.json` `rate_table_source` (`"{memory-file} SDD config"`, `"claude-cli-json"`, `"{memory-file} SDD config + claude-cli-json"`, or `"none"`). When neither exact `run_workflow` token counts + rates nor `claude -p` JSON cost are available, `tokens_in`, `tokens_out`, and `dollars_estimate` MUST be recorded as JSON `null` (never fake `0`) and condition #12 is inactive; outside `run_workflow`, when `claude -p` reports `total_cost_usd`, `dollars_estimate` records at least the cumulative `claude -p` USD spend while uninstrumented Antigravity subagent `tokens_in`/`tokens_out` remain `null`. Setting `--max-dollars 0` MUST disable this stop.

#### Scenario: Cost ceiling reached mid-run

- **WHEN** iteration 4 of a `--max-dollars 25` run with `run_workflow` token counts and configured `#### Loop Cost Rates` pushes `dollars_estimate` to 25.43
- **THEN** the skill MUST stop on iteration 4's exit, emit "Cost budget reached: \$25.43 / \$25.00", and record `stop_conditions_fired: ["cost_budget"]`

#### Scenario: Cost ceiling disabled

- **WHEN** the user passes `--max-dollars 0`
- **THEN** the skill MUST NOT evaluate condition #12 on any tick
- **AND** `dollars_estimate` MUST still be tracked when counts and rates are available (otherwise `null`)

#### Scenario: Concurrent Stage 2 runs reserve disjoint budget shares and single lead writes budget

- **WHEN** 2 concurrent Stage 2 runs launch with `remaining_dollars = $10.00` under `--max-dollars 25` and Round 1 of one chain spends `$1.80` of its `$5.00` share
- **THEN** the top-level loop lead SHALL reserve `$5.00` for each chain (`--max-budget-usd 5.00` on Round 1), decrement that chain's remaining share for Round 2 (`--max-budget-usd 3.20`), and halt returning `review_outcome: "interrupted"` once `reserved_share_usd - chain_spent_usd <= 0`; subagents and nested `sdd-review` calls SHALL return actual `total_cost_usd` deltas so only the top-level lead writes `budget.json` and reclaims unspent reservations

### Requirement: Lockfile Schema and Acquisition

On entry, before any other work, the skill MUST acquire `.sdd/loop/{skill}.lock` (where `{skill}` is `work` or `review`, resolved against the primary non-bare worktree root). The lockfile MUST be written atomically (write-temp + `fsync` + rename) and MUST contain at minimum: `owner_id`, `iteration`, `started_at` (ISO 8601 UTC), `heartbeat_at` (ISO 8601 UTC), `lease_expires_at` (ISO 8601 UTC, default `heartbeat_at + 30 minutes`, configurable via `--lease-minutes`), and `skill`. Because a single blocked agent step cannot heartbeat mid-call, the skill MUST renew `heartbeat_at` and extend `lease_expires_at` atomically immediately before entering each blocking step and immediately after it returns (sizing `--lease-minutes` longer than the longest expected single step). On graceful exit the skill MUST call `release_lock(skill, owner_id)` and unlink the lockfile ONLY if `lock.owner_id == owner_id`; if another run already acquired the lock after expiry, it MUST warn and leave the new owner's lock intact. On crash the lockfile MUST be reaped on the next tick per the "Lease Expiry as Sole Staleness Signal" requirement.

#### Scenario: Fresh lock acquisition

- **WHEN** `sdd-work --loop` enters tick 1 and `.sdd/loop/work.lock` does not exist
- **THEN** the skill MUST write the lockfile atomically with `owner_id`, `iteration`, `started_at`, `heartbeat_at`, `lease_expires_at`, and `skill: "work"`
- **AND** MUST proceed to budget evaluation

### Requirement: Lease Expiry as Sole Staleness Signal

When a lockfile already exists, the skill MUST evaluate staleness using lease expiry alone: `now_utc <= lease_expires_at` means the lease is **active**; `now_utc > lease_expires_at` means the lease is **expired** and MUST be reaped. Unparseable `lease_expires_at` values MUST be treated as **active** (skip the iteration) and a one-line warning MUST be surfaced. Ephemeral shell subshell PID checks MUST NOT be used. The presence or absence of worktrees MUST NOT be used as a staleness signal because failed-issue worktrees are preserved indefinitely per `skills/sdd-work/SKILL.md` Rules. The presence or absence of subagents/team members MUST NOT be used as a staleness signal because single-agent fallback iterations have no subagents to enumerate.

#### Scenario: Expired lease from a crashed previous iteration

- **WHEN** the lockfile records `owner_id: "conv-old"` and `now_utc > lease_expires_at`
- **THEN** the skill MUST reap the lockfile (remove it), emit a one-line note ("Reaped expired lease for conv-old (expired {lease_expires_at})"), and acquire a fresh lease

#### Scenario: Active previous lease with worktrees still present

- **WHEN** the lockfile records an active lease (`now_utc <= lease_expires_at`) AND failed-issue worktrees from a much earlier iteration still exist on disk
- **THEN** the skill MUST treat the lock as held based on the active lease alone
- **AND** MUST NOT use the worktree presence as evidence either way

#### Scenario: Single-agent fallback iteration's lock is honored

- **WHEN** the prior iteration ran in single-agent mode (no subagents), and its lease is still active
- **THEN** the new tick MUST treat the lock as held by the active lease
- **AND** MUST NOT use the absence of subagents to claim the lock is stale

#### Scenario: Owner-checked release does not delete successor lock

- **WHEN** iteration 1's lease expires, iteration 2 reaps it and acquires the lock with a new `owner_id`, and iteration 1 subsequently exits
- **THEN** iteration 1's `release_lock(skill, owner_id)` MUST detect the `owner_id` mismatch, emit a warning, and leave iteration 2's lockfile untouched

### Requirement: Concurrency Invariants for /sdd:work

`/sdd:work --loop` MUST NOT pick up an issue already labeled `in-progress` by a sibling iteration's worktree. The check MUST happen during workable-issue discovery in each iteration, before dispatch.

#### Scenario: Sibling iteration is implementing #50

- **WHEN** iteration 2 of `/sdd:work --loop` discovers issue #50 carrying the `in-progress` label
- **THEN** the iteration MUST skip #50 and pick the next workable issue
- **AND** MUST NOT clear or contest the label

### Requirement: Concurrency Invariants for /sdd:review

`/sdd:review --loop` MUST NOT submit a new review on a PR whose previous-iteration responder has not yet pushed fixes. The skill MUST verify by comparing the current remote HEAD SHA of the PR's branch against `head_sha_at_iteration_end` from the **most recent `history.jsonl` record containing that PR number** (NOT solely `line[-1]`, because `skipped_lock` ticks carry an empty `tracked_prs` list). Whenever an open in-scope PR is skipped or deferred on a tick without running a new review, the skill MUST carry forward that PR's `tracked_prs[]` entry preserving its latest `review_outcome` (and round/backend fields).

- When `remote_head_sha != head_sha_at_iteration_end`: review the PR.
- When `remote_head_sha == head_sha_at_iteration_end`:
  - If prior `tracked_prs[].review_outcome` is `"blocked-ci"` or `"interrupted"`: **do NOT defer by SHA** — re-check CI status / resume review once CI turns green or budget allows.
  - If prior `tracked_prs[].review_outcome` is `"needs-human"` or `"errored"`: skip while the PR still carries its hold label (`needs-human-follow-up` or `chain-failed-pre-autofix`, applied directly by `sdd-review` in all modes when the tracker API is reachable); **if a human removed that hold label** (for example, after fixing `claude` auth), re-admit the PR for review on the same HEAD SHA.
  - If prior `tracked_prs[].review_outcome` is `"changes-requested"` or `"approve"` (or absent in legacy records): defer review until `remote_head_sha != head_sha_at_iteration_end`.

Out-of-band signals (e.g., responder commentary about fixes being incoming) MUST NOT be used. CI mid-flight MUST NOT be treated as lock contention; it MUST remain handled by the pre-Stage-1 entry CI gate (`review_outcome: "blocked-ci"`).

#### Scenario: No new commits since prior iteration ended

- **WHEN** iteration 3 of `/sdd:review --loop` finds PR #142's current remote HEAD SHA equals the `head_sha_at_iteration_end` recorded for #142 in iteration 2's `history.jsonl` line with `review_outcome: "changes-requested"`
- **THEN** the iteration MUST defer review of #142 to the next tick
- **AND** MUST emit a one-line note ("PR #142: no new commits since iteration 2 (head_sha_at_iteration_end matches remote HEAD)")

#### Scenario: Prior blocked-ci or cleared hold label re-admits same HEAD SHA

- **WHEN** iteration 3 finds PR #142 has the same remote HEAD SHA as iteration 2, AND either iteration 2 recorded `review_outcome: "blocked-ci"` (with CI now green) OR iteration 2 recorded `review_outcome: "needs-human"`/`"errored"` and a human removed the hold label
- **THEN** the iteration MUST re-admit #142 for review without waiting for a new commit

#### Scenario: CI is mid-flight

- **WHEN** the target PR has CI checks running
- **THEN** the skill MUST defer per the entry CI gate (`review_outcome: "blocked-ci"`)
- **AND** MUST NOT treat this as lockfile contention

### Requirement: Backlog-Drift Gate

`/sdd:work --loop` MUST trigger an `AskUserQuestion` "Backlog Drift" gate when the unblocked-issue set has shifted (added or removed issues) since the previous iteration's recorded snapshot. The gate MUST present at minimum the options `re-propose`, `continue`, `stop`. The user's answer MUST be recorded in the iteration's `gates[]` entry.

#### Scenario: New high-priority issue lands between iterations

- **WHEN** iteration 2 starts and issue #99 (newly opened, unblocked) was not in iteration 1's backlog snapshot
- **THEN** the skill MUST fire the gate ("Backlog changed since last iteration. Re-propose the next batch?") with options `re-propose`, `continue`, `stop`
- **AND** the user's choice MUST drive the next batch selection

### Requirement: Ambiguous-Acceptance-Criteria Gate

Both skills MUST trigger an `AskUserQuestion` "Ambiguous Criteria" gate when an issue lacks a `### Acceptance Criteria` section, or when that section contains TBD/TODO markers. The gate MUST offer at minimum `skip`, `escalate`, `proceed`, `stop`.

#### Scenario: Issue body has "TBD" under acceptance criteria

- **WHEN** `/sdd:work --loop` would dispatch a worker against issue #149 whose body's Acceptance Criteria section reads "TBD"
- **THEN** the skill MUST fire the gate ("Issue #149 has ambiguous criteria. Skip, escalate, or proceed with my best interpretation?") with `skip`, `escalate`, `proceed`, `stop`
- **AND** MUST honor the user's choice before dispatching

### Requirement: Budget-Escalation Gate (80% Threshold, Multi-Budget Batching)

When any active budget would cross 80% on the current tick, the skill MUST fire the "Budget Escalation" gate. When two or more budgets cross 80% in the same tick, the skill MUST batch them into a single combined gate prompt enumerating every tripped budget. When any budget would reach 100% in the same tick that another crosses 80%, the 100%-stop conditions (3, 4, 5, 12) MUST take precedence and the gate MUST be suppressed for that tick. In single-PR review mode, the gate MUST evaluate only the active budgets (`max_iterations`, `max_minutes`, `max_dollars`) and MUST NOT mention `prs_touched`.

#### Scenario: One budget crosses 80%

- **WHEN** iteration 4 of a `--max-iterations 5` run would set `iterations_used=4`
- **THEN** the skill MUST fire the gate ("Approaching iterations (4/5). Continue, raise ceiling, or stop?") with options `continue`, `raise`, `stop`

#### Scenario: Three budgets cross 80% in the same tick

- **WHEN** iteration 4 simultaneously crosses 80% on iterations, minutes, and dollars
- **THEN** the skill MUST fire a single combined gate listing all three ("Approaching iterations (4/5), minutes (49/60), and dollars (\$21.00/\$25.00). Continue, raise ceiling(s), or stop?")
- **AND** MUST NOT fire three separate prompts

#### Scenario: 100% stop wins over 80% gate

- **WHEN** the same tick would push `iterations_used` to 5 (100% of `max_iterations=5`) and `minutes_elapsed` to 49 (just past 80% of `max_minutes=60`)
- **THEN** condition #3 MUST fire, the loop MUST stop, and the budget-escalation gate MUST NOT prompt

### Requirement: Post-Feedback-Merge Gate

`/sdd:review --loop` MUST trigger the "Post-Feedback Merge" gate before merging a PR if the responder addressed human review comments (not just sibling-agent reviewer comments) since the previous iteration. This gate preserves bounded per-iteration review governance (ADR-0010, ADR-0039) by ensuring the loop never silently performs a merge that humans expected to re-review. Options MUST include at minimum `merge`, `hold`, `stop`.

#### Scenario: Human commented, responder addressed, loop is about to merge

- **WHEN** iteration 3 finds PR #142 has new commits from the responder addressing comments left by a human reviewer (login is not an agent identity) since iteration 2
- **THEN** the skill MUST fire the gate ("Responder addressed human feedback on PR #142. Merge now or hold for human re-review?")
- **AND** MUST honor the user's choice before invoking the merge API

### Requirement: Force-Unlock Gate

When `--lock=force` is set and a lockfile is present, the skill MUST trigger the "Force-Unlock" gate every time before reaping the lock. The gate MUST NOT be debounced across iterations.

#### Scenario: Force-unlock requested with a held lock

- **WHEN** the user passes `--lock=force` and the lockfile holds an active lease
- **THEN** the skill MUST fire the gate ("Force-unlock previous iteration's lock? This may corrupt in-flight work.") with `yes`, `no`, `stop`
- **AND** MUST proceed only on `yes`

### Requirement: Repeated-Failure Gate

When the same issue or PR has failed in two consecutive iterations with the same root-cause signature (per condition #6), the skill MUST fire the "Repeated Failure" gate offering at minimum `skip`, `retry`, `stop`. The gate MUST include the root-cause signature verbatim in the prompt.

#### Scenario: Issue #44 fails twice with the same test failure

- **WHEN** issue #44 has now failed in iterations 2 and 3 with root cause "tests failing in module X"
- **THEN** the skill MUST fire the gate ("Issue #44 failed twice with: tests failing in module X. Skip, retry once more, or stop the loop?")
- **AND** MUST honor the user's choice before the next tick dispatches

### Requirement: Gates Are Not Debounced Across Iterations

Each `AskUserQuestion` gate MUST be re-evaluated on every tick. The skill MUST NOT cache or reuse a prior iteration's answer to suppress a current iteration's gate. The trade is explicit: chattiness is the conservative default.

#### Scenario: Same gate fires in two consecutive iterations

- **WHEN** the backlog-drift gate fired in iteration 2 with answer `continue`, and iteration 3 again detects backlog drift
- **THEN** the skill MUST fire the gate again in iteration 3 with the current drift state
- **AND** MUST NOT auto-apply iteration 2's answer

### Requirement: Budget Schema and Persistence

The skill MUST persist budget state to `.sdd/loop/{skill}.budget.json` (or the `--budget-file` override path). The file MUST be written atomically (write-temp + rename). The schema MUST include at minimum these fields:

| Field | Type | Notes |
|-------|------|-------|
| `started_at` | ISO 8601 UTC | First-tick start time |
| `max_iterations` | int | Active ceiling |
| `max_prs` | int | Active ceiling |
| `max_minutes` | int | Active ceiling |
| `max_dollars` | number | Active ceiling; `0` means disabled |
| `iterations_used` | int | Cumulative |
| `prs_touched` | string[] | Deduplicated PR identifiers (e.g., `"#142"`) |
| `comments_pushed` | int | Cumulative review comments pushed |
| `merges_attempted` | int | Cumulative merge API calls |
| `minutes_elapsed` | int | Cumulative wall-clock |
| `tokens_in` | int \| null | Cumulative (`null` when unavailable outside `run_workflow`) |
| `tokens_out` | int \| null | Cumulative (`null` when unavailable outside `run_workflow`) |
| `agents_dispatched` | int | Cumulative worker / reviewer / responder subagent spawns |
| `dollars_estimate` | number \| null | Recomputed from `#### Loop Cost Rates` × exact tokens and/or `claude -p` `total_cost_usd`, else `null` |
| `rate_table_source` | string | `"{memory-file} SDD config"`, `"claude-cli-json"`, `"{memory-file} SDD config + claude-cli-json"`, or `"none"` |
| `qmd_failures_consecutive` | int | Resets to 0 on any successful iteration |

On every tick, the **top-level loop lead** (`sdd-work` lead for `work.budget.json`; standalone `sdd-review --loop` lead for `review.budget.json`) — and ONLY that lead — MUST read the file, increment the relevant counters from returned subagent / nested-chain deltas, evaluate stop conditions 3, 4, 5, and 12, and write the file back. Concurrent workers, reviewer-responder pairs, and nested Post-PR Chain `sdd-review` calls MUST NOT write `budget.json` directly. Budgets MUST reset only when the user invokes a fresh loop run (no `--resume`) or deletes the budget file.

#### Scenario: Atomic write avoids partial-file corruption

- **WHEN** a tick concludes and writes the updated `budget.json`
- **THEN** the skill MUST write to a temp file in the same directory and rename over the existing file
- **AND** a concurrent reader MUST see either the pre-write or post-write content, never a partial file

#### Scenario: PR set is deduplicated across iterations

- **WHEN** PR #142 is touched in iteration 1 and re-touched in iteration 3
- **THEN** `prs_touched` MUST contain exactly one occurrence of `"#142"`
- **AND** condition #4 MUST count it once

### Requirement: Budget Schema — comments_pushed Definition

The `comments_pushed` counter in `budget.json` (and the corresponding per-iteration deltas in `history.jsonl`) MUST count BOTH top-level review comments AND reply-to-comment messages pushed by the loop. Both kinds of activity consume tracker API rate limits and represent loop-driven activity, so both MUST be reflected in the spend proxy. The wrapped skill MUST instrument every comment-push API call (top-level or reply) and contribute to the counter.

#### Scenario: A reviewer iteration pushes a top-level comment and three replies

- **WHEN** iteration 2 of `/sdd:review --loop --pr 142` posts one top-level review comment and three replies to existing review threads on PR #142
- **THEN** `comments_pushed` MUST increase by 4 in `budget.json`
- **AND** the iteration's `history.jsonl` line MUST reflect the same delta

### Requirement: Telemetry Schema

Each iteration MUST emit a stdout status block (visible in the session) summarizing the iteration plan, budget remaining, stop conditions evaluated, concurrency state, and outcome. Each iteration MUST also append a JSON line to `.sdd/loop/{skill}.history.jsonl`. The line schema MUST include at minimum: `iteration`, `skill`, `started_at`, `ended_at`, `outcome`, `prs_touched_this_iter`, `agents_dispatched_this_iter`, `tokens_in_this_iter`, `tokens_out_this_iter`, `dollars_this_iter`, `budget_snapshot` (mirroring the budget fields), `tracked_prs` (array, see below), `active_worktrees` (array, see below), `gates[]` (array of `{name, question, answer, at}`), and `stop_conditions_fired` (array). The `gates[]` array MUST capture every `AskUserQuestion` invocation in the iteration verbatim, including the prompt text, the user's answer, and the timestamp.

`tracked_prs` MUST be an array of objects, one per PR the iteration interacted with. Each object MUST include at minimum: `number` (int, the PR number), `branch` (string, the head branch name), `head_sha_at_iteration_start` (string, the PR's head SHA observed at iteration entry — or, for PRs newly opened this iteration, the initial PR head SHA at creation time *before* any Post-PR Chain commits), `head_sha_at_iteration_end` (string, the PR's head SHA observed at iteration exit, after any pushes by the loop), and `state_at_end` (one of `"open"`, `"merged"`, `"closed"`). These fields are the typed inputs for the resume contract's HEAD-SHA reconciliation and for the `sdd-review` "no new commits since prior iteration" check.

On each `tracked_prs[]` entry, the six ADR-0039 review telemetry fields follow an **all-or-none** rule: either include all six (for PRs reviewed this tick and carried-forward open PRs from prior ticks, including on `chain_invoked: false` ticks) or omit all six (for unreviewed `--no-chain` PRs and pre-ADR-0039 historical logs); partial subsets (`1..5` of 6) MUST be rejected:

| Field | Type | Notes |
|-------|------|-------|
| `review_outcome` | string | One of `"approve"`, `"changes-requested"`, `"needs-human"`, `"blocked-ci"`, `"interrupted"`, `"errored"` |
| `ritual_rounds` | int | Stage 1 SDD Ritual Reviewer rounds executed in the PR's **final** `sdd-review` invocation this tick (`>= 0`; earlier invocations' spend and agent counts still sum into iteration-level counters) |
| `bug_catcher_rounds` | int | Total Stage 2 Adversarial Bug Catcher rounds executed in the PR's **final** `sdd-review` invocation this tick (`carbon_rounds + opus_rounds >= 0`; failed `claude -p` attempts retried or fallen back within the same round do not double-count, while terminal halting attempts count; earlier invocations' spend and agent counts still sum into iteration-level counters) |
| `bug_catcher_backend` | string | Backend used in the PR's **final** `sdd-review` invocation this tick: one of `"carbon-then-claude-code"`, `"claude-code-opus-high"`, `"claude-code"`, `"gemini-carbon-high"`, `"inherit"`, `"skipped"` (`"carbon-then-claude-code"` when `carbon_rounds >= 1` and `opus_rounds >= 1`; `"gemini-carbon-high"` when only Carbon rounds executed, including Phase 2a halts or Phase 2b Round-1 fallbacks; `"skipped"` when `bug_catcher_rounds == 0`) |
| `fallback_reason` | string \| null | Non-null reason when Stage 2 fell back in the PR's **final** `sdd-review` invocation this tick (e.g., `"claude-cli-absent"`), else `null` |
| `post_stage2_ripple_checked` | bool | `true` if a final cold Stage 1 ripple check ran after Stage 2 pushed commits in the PR's **final** `sdd-review` invocation this tick, else `false` |

Per-PR `respond_invoked` (`bool`) and `respond_invocation_status` (`"accepted"`, `"completed"`, `"skipped"`, `"unavailable"`, `"errored"`) are permitted inside `tracked_prs[]` entries **only** when `skill == "work"` and `chain_invoked == true` (MUST be omitted when `skill == "review"` or `chain_invoked` is `false` or absent). When either per-PR respond field is present on an entry, all six ADR-0039 fields above AND `respond_invoked` (`bool`) MUST be present, and the per-PR respond fields MUST satisfy the consistency rules against that entry's own `review_outcome` (`"errored"` → `respond_invoked: false`, `respond_invocation_status` omitted; `"needs-human"` / `"interrupted"` → `respond_invoked: false`, `respond_invocation_status: "skipped"`; respond-eligible outcomes `"approve"` / `"changes-requested"` / `"blocked-ci"` → `respond_invocation_status` required, non-`"skipped"` when `respond_invoked == true`, `"skipped"` when `respond_invoked == false`).

`active_worktrees` MUST be an array of objects, one per worktree the iteration left on disk (whether successful or failed). Each object MUST include at minimum: `path` (string, absolute or repo-relative path to the worktree), `branch` (string, the branch checked out in the worktree), and `head_sha` (string, the worktree branch's HEAD SHA at iteration exit). The array MUST include failed-issue worktrees so the resume contract can re-attach or report them without external probing.

The line schema MUST also include the post-PR chain fields defined under "Chain Outcome Telemetry" (`chain_invoked`, `review_outcome`, `respond_invoked`, `respond_invocation_status`), with the values and conditional-presence rules specified there. Deprecated `autofix_pr_invoked` / `autofix_pr_invocation_status` keys MUST be rejected by `scripts/sdd-telemetry.py`.

The `history.jsonl` file MUST be treated as containing potentially-sensitive content. It is written under `.sdd/loop/` (covered by the `.sdd/` gitignore entry from SPEC-0019). The file MUST NOT be uploaded to telemetry without explicit user opt-in. Where a project declares a `### Loop Logging` block in CLAUDE.md with redaction patterns, the skill SHOULD apply those patterns before writing. Where no such block exists, the file MUST be documented as treat-as-secret in the same class as `.env` and tracker tokens.

#### Scenario: Gate invocation is captured verbatim

- **WHEN** the ambiguous-criteria gate fires for issue #149 with answer `escalate`
- **THEN** the next history line's `gates[]` MUST include `{"name": "ambiguous-criteria", "question": "Issue #149 has ambiguous criteria. Skip, escalate, or proceed with my best interpretation?", "answer": "escalate", "at": "<ISO-8601 UTC>"}`

#### Scenario: Status block is always emitted

- **WHEN** any iteration completes (including a skipped tick due to lock contention)
- **THEN** the skill MUST emit the stdout status block before returning so users sampling the session see the iteration's outcome

#### Scenario: tracked_prs and active_worktrees are captured each iteration

- **WHEN** iteration 2 of `sdd-work --loop` opens PR #142 on branch `feature/123-foo` (initial PR head `abc1234` at creation before Post-PR Chain, `def5678` at exit), runs the cold two-stage review (1 Stage 1 round, 1 clean Stage 2 round on Claude Code Opus High, no ripple re-check), and leaves a worktree at `.sdd/worktrees/feature/123-foo` checked out at `def5678`
- **THEN** iteration 2's history line MUST include `tracked_prs: [{"number": 142, "branch": "feature/123-foo", "head_sha_at_iteration_start": "abc1234", "head_sha_at_iteration_end": "def5678", "state_at_end": "open", "review_outcome": "approve", "ritual_rounds": 1, "bug_catcher_rounds": 1, "bug_catcher_backend": "claude-code-opus-high", "fallback_reason": null, "post_stage2_ripple_checked": false}]`
- **AND** MUST include `active_worktrees: [{"path": ".sdd/worktrees/feature/123-foo", "branch": "feature/123-foo", "head_sha": "def5678"}]`

### Requirement: Resume Contract

`--resume` MUST recover state from the most recent `history.jsonl` line. The skill MUST restore from the last line: `iterations_used`, `prs_touched`, `minutes_elapsed`, `tokens_in`, `tokens_out`, `agents_dispatched`, `dollars_estimate`, `comments_pushed`, `merges_attempted`, `qmd_failures_consecutive`, the iteration counter, the `tracked_prs` array, the `active_worktrees` array, and the recorded `gates[]` entries (kept as audit context only — they MUST NOT be replayed as silent answers). The skill MUST recompute from scratch: the next iteration's stop-condition evaluation, the next iteration's gate evaluation, the per-iteration timestamp, and the elapsed-since-last-tick wall-clock delta. The lockfile MUST be treated as stale per the lease-expiry rule. In-flight worktrees and open PRs from the prior iteration MUST be inspected exactly once at resume entry, using the typed inputs in `tracked_prs` and `active_worktrees` (per "Resume Contract Reconciliation").

#### Scenario: Resume finds the prior lease is still active

- **WHEN** `sdd-work --loop --resume` runs and the lockfile's lease has not expired (`now_utc <= lease_expires_at`)
- **THEN** the skill MUST abort the resume with a one-line note directing the user to use `--lock=force` or wait for the lease to expire

#### Scenario: Stale gate answers are not replayed

- **WHEN** the prior run's last history line records `gates: [{"name": "budget-escalation", "answer": "raise"}]` and the resumed run's first iteration also crosses 80% on a budget
- **THEN** the skill MUST fire a fresh budget-escalation gate
- **AND** MUST NOT auto-apply the prior `raise` answer

### Requirement: Resume Contract Reconciliation

On resume, the skill MUST reconcile prior-iteration artifacts using the `tracked_prs` and `active_worktrees` fields persisted in the last `history.jsonl` line. External probing of GitHub or the filesystem to discover prior PRs or worktrees MUST NOT substitute for the typed inputs; the recorded fields are authoritative.

For each entry in `tracked_prs` whose `state_at_end` is `"open"`, the skill MUST fetch the current remote HEAD SHA for the recorded `branch` and compare it against `head_sha_at_iteration_end`. On match, the PR MUST be re-attached silently. On mismatch, the skill MUST fire the resume-divergence drift gate ("PR #N has diverged since the prior iteration crashed — re-attach, skip, or stop the loop?") with options `re-attach`, `skip`, `stop`, and MUST honor the user's choice before proceeding. PRs whose `state_at_end` is `"merged"` or `"closed"` MUST be skipped silently with a one-line note.

For each entry in `active_worktrees`, the skill MUST verify the worktree exists at the recorded `path` and that its current branch HEAD matches `head_sha`. Worktrees with a matching SHA MUST be re-attached silently. Worktrees with a mismatched SHA, a missing path, or a different branch checked out MUST be reported (one-line note per worktree) and MUST NOT be auto-cleaned, consistent with `skills/work/SKILL.md` Rules ("MUST preserve worktrees for failed issues — never auto-clean failures").

#### Scenario: Resume with matching HEAD SHAs

- **WHEN** `/sdd:work --loop --resume` runs and `tracked_prs[0]` records PR #142 with `head_sha_at_iteration_end="def5678"` and `state_at_end="open"`, and the current remote HEAD for the recorded branch is `def5678`
- **THEN** the skill MUST silently re-attach #142, restore counters from the last history line, and proceed
- **AND** MUST NOT re-prompt about #142

#### Scenario: Resume with diverged PR head fires the drift gate

- **WHEN** `/sdd:work --loop --resume` runs and `tracked_prs[0]` records PR #142 with `head_sha_at_iteration_end="def5678"` and `state_at_end="open"`, but the current remote HEAD for the recorded branch is `9999aaa` (someone force-pushed)
- **THEN** the skill MUST fire the resume-divergence drift gate with options `re-attach`, `skip`, `stop`
- **AND** MUST honor the user's choice before proceeding

#### Scenario: Resume skips PRs already terminal

- **WHEN** `/sdd:work --loop --resume` runs and `tracked_prs[0]` records PR #142 with `state_at_end="merged"`
- **THEN** the skill MUST skip #142 silently with a one-line note ("PR #142 was already merged at prior iteration end — not re-attaching")
- **AND** MUST NOT fetch the remote HEAD for #142

### Requirement: Single-PR Review Loop Semantics

`/sdd:review --loop --pr <N>` MUST watch a single PR across iterations. In this mode `prs_touched` MUST be informational and MUST remain `["#N"]` for the life of the run; condition #4 MUST be inactive. The active stop conditions for this mode MUST be #1 (N/A; replaced by #2), #2 (terminal PR state), #3 (iterations), #5 (minutes), #6 (repeated failure), #8 (interrupt), #9 (lock), #10 (prior gate stop), #11 (qmd), and #12 (dollars). `comments_pushed` and `merges_attempted` MUST remain visible counters — uncapped by default but reported in the status block on every tick. The 80% budget-escalation gate in this mode MUST evaluate only `max_iterations`, `max_minutes`, and `max_dollars`.

#### Scenario: prs_touched is inactive in single-PR mode

- **WHEN** `/sdd:review --loop --pr 142` runs for 10 iterations
- **THEN** `prs_touched` MUST equal `["#142"]` after all 10 iterations
- **AND** condition #4 MUST NOT have fired regardless of `max_prs`

#### Scenario: Budget-escalation gate omits PR dimension

- **WHEN** the budget-escalation gate fires in single-PR mode and `max_iterations`, `max_minutes`, and `max_dollars` are all near 80%
- **THEN** the gate prompt MUST list those three dimensions only
- **AND** MUST NOT mention `prs_touched`

### Requirement: Post-PR Chain Invocation

Governing: ADR-0030, ADR-0039.

WHEN `sdd-work` opens a PR for an issue (including single-issue `N == 1` runs) THEN `sdd-work` MUST invoke `sdd-review`'s cold-context two-stage review pipeline (per SPEC-0009, waiting up to `CI Wait Minutes` for pending checks) on that PR before exiting, unless the user passed `--no-chain` or `--dry-run`. `sdd-work` MUST NOT perform inline self-review of its own diff in place of invoking cold Stage 1 and Stage 2 reviewers. Under `sdd-work --loop`, unless `--no-chain` or `--dry-run` is set, on entry to each tick `sdd-work` MUST also drain open PRs from prior ticks whose latest `tracked_prs[].review_outcome` is `"blocked-ci"` or `"interrupted"` by re-running their pending Post-PR Chain (single initial-CI fix if red + `sdd-review`); when `--no-chain` is set, prior-tick drain is skipped alongside new-PR chains and any carried-forward PRs retain their six ADR-0039 review fields without per-PR `respond_*` fields.

WHEN `sdd-review` exits with `review_outcome: "errored"` (qmd unreachable, diff-fetch error, `Bug Catcher Fallback: never` failure, or other infrastructure failure) THEN `sdd-review` (and `sdd-work`, if not already labeled) MUST ensure the `chain-failed-pre-autofix` label is on the PR when the tracker API is reachable, MUST NOT invoke `sdd-respond` / inline CI-fix loop, and MUST emit telemetry with `respond_invoked: false` and `respond_invocation_status` absent.

WHEN `sdd-review` exits with `review_outcome: "needs-human"` (Round-`Max Rounds` halt, post-push CI failure halt, installed-`claude` runtime hold, or degraded comment-only sequential fallback) THEN `sdd-review` (and `sdd-work`, if not already labeled) MUST ensure the `needs-human-follow-up` label is on the PR, **MUST NOT invoke `sdd-respond`** (so no unreviewed commit can be pushed after the Bug Catcher halted), and MUST emit telemetry with `respond_invoked: false`, `respond_invocation_status: "skipped"`.

WHEN `sdd-review` exits with `review_outcome: "interrupted"` (mid-pipeline `wall_clock_budget`, `cost_budget` / share-exhausted `error_max_budget_usd` [`round_budget_usd == remaining_share_usd`], or user interrupt) THEN the nested `sdd-review` MUST NOT touch `work.lock` or `work.budget.json` — it returns `review_outcome: "interrupted"` plus cost/counter deltas to the `sdd-work` lead. The `sdd-work` lead (sole owner of `work.lock` and `work.budget.json`, reserving `available_dollars / M` across parallel Post-PR Chains) MUST NOT invoke `sdd-respond`, MUST emit telemetry with `respond_invoked: false`, `respond_invocation_status: "skipped"`, and MUST leave the PR open in `in-review` so the next tick or `--resume` re-admits it (or, if a ceiling fired, drain all in-flight sibling workers/chains before writing `work.budget.json`, emitting the final report, and releasing `work.lock`).

WHEN `sdd-review` exits with `review_outcome: "blocked-ci"`:
- If CI checks are merely **still pending** after `CI Wait Minutes` (zero failing checks), `sdd-work` MUST skip `sdd-respond` (`respond_invoked: false`, `respond_invocation_status: "skipped"`), record `review_outcome: "blocked-ci"`, and leave the PR open in `in-review` for the next `--loop` tick or user check.
- If CI checks **failed red** — **eligible for the single pre-review CI-fix pass** strictly from persisted `work.history.jsonl` state: on an initial-PR call (never a same-tick post-rebase re-review) where the PR does NOT carry `needs-human-follow-up`, AND across **all** prior `work.history.jsonl` records containing this PR (whether `"blocked-ci"` or `"interrupted"`), every record `i >= 0` had `ritual_rounds == 0`, `bug_catcher_rounds == 0`, `effective_respond_invoked != true` (where `effective_respond_invoked` is `entry["respond_invoked"]` when present on the `tracked_prs[]` entry, else top-level `record.get("respond_invoked")` **only** when `record.get("chain_invoked") is True` and `len(record.get("tracked_prs", [])) == 1`, else `false` on carried-forward multi-PR entries or `chain_invoked != true` ticks), and `head_sha_at_iteration_start == head_sha_at_iteration_end == remote_head_sha` (normalizing short vs 40-char SHAs via prefix / `git rev-parse` match against `remote_head_sha`; guaranteed by recording newly opened PRs' initial opened HEAD SHA in `head_sha_at_iteration_start` so any Tick-1 pre-review CI fix or post-review rebase push makes `start != end`) — `sdd-work` SHALL run at most **one** bounded CI-fix pass (`sdd-respond` / inline CI fix in the worktree). If CI turns green (within `CI Wait Minutes`), `sdd-work` MUST invoke `sdd-review` **once** on the fixed HEAD SHA so the PR receives its cold two-stage review; telemetry fields `review_outcome`, `respond_invoked`, and `respond_invocation_status` then describe that **final** `sdd-review` outcome and whether `sdd-respond` ran **after** it (per "Chain Outcome Telemetry"). If CI does not turn green (no re-review runs), exit cleanly recording `review_outcome: "blocked-ci"`, `respond_invoked: true`, and the actual non-`"skipped"` `respond_invocation_status` (`"completed"`, `"accepted"`, `"errored"`, or `"unavailable"` per the `sdd-respond` error rule below); if CI already failed **red** (rather than remaining pending), apply `needs-human-follow-up` immediately.
- For **any other** red-CI `"blocked-ci"` return (not eligible above — including same-tick post-rebase re-reviews, prior `"blocked-ci"` drains where `respond_invoked == true` or `ritual_rounds > 0`, prior `"interrupted"` drains after a rebase or Stage 1 push, or any PR carrying `needs-human-follow-up`), `sdd-work` **MUST NOT run a second pre-review CI-fix pass** — ensure `needs-human-follow-up` is applied, skip `sdd-respond`, and record `review_outcome: "needs-human"`, `respond_invoked: false`, `respond_invocation_status: "skipped"` (preventing infinite red-CI drain spin across both `"blocked-ci"` and `"interrupted"` drains using strictly persisted `history.jsonl` fields, while keeping pending CI re-triggered by a human eligible to stay `"blocked-ci"` and preserving `needs-human => respond_invoked: false`).

WHEN `sdd-review` exits with `"approve"` or `"changes-requested"` THEN `sdd-work` checks merge-conflict / unresolved status. If clean, skip with `respond_invoked: false`, `respond_invocation_status: "skipped"`. Post-review `sdd-respond` rebase or conflict-resolution pushes are capped at **at most one** per PR per tick (if a conflict remains after the single post-rebase `sdd-review` re-invocation finishes, skip `sdd-respond` with `respond_invoked: false`, `respond_invocation_status: "skipped"` and leave the PR open in `in-review`). Before allowing that post-review `sdd-respond` push, check active `--loop` budget ceilings: if a ceiling blocks the pre-rebase `sdd-respond` step on a conflicted/unresolved PR, record `review_outcome: "interrupted"`, `respond_invoked: false`, `respond_invocation_status: "skipped"` so next-tick `"interrupted"` drain resumes it. Whenever that single `sdd-respond` call pushes a rebase or conflict-resolution commit **after** `sdd-review` (`new_head_sha != reviewed_head_sha`), `sdd-respond` MUST NOT merge — no commit pushed after `sdd-review` MAY merge without passing Stage 1 and Stage 2 on that exact HEAD SHA — and `sdd-work` **MUST** invoke `sdd-review` once on `new_head_sha` in the same chain (recording that final review's outcome and post-re-review respond status per "Chain Outcome Telemetry"; if a `--loop` ceiling trips at/during that re-review, return `review_outcome: "interrupted"`, `respond_invoked: false`, `respond_invocation_status: "skipped"` so next-tick `"interrupted"` drain re-reviews `new_head_sha`).

WHEN `sdd-respond` errors THEN `sdd-work` MUST record `respond_invocation_status: "errored"`, log a warning, and exit cleanly without blocking PR creation.

#### Scenario: Chain runs to completion after PR creation

- **WHEN** `sdd-work` creates PR #X and CI passes within `CI Wait Minutes`
- **THEN** it MUST invoke `sdd-review` on X; if clean (`"approve"`), record `respond_invoked: false`, `respond_invocation_status: "skipped"` and exit cleanly

#### Scenario: Initial CI failure on newly opened PR triggers one fix then review

- **WHEN** `sdd-review` returns `review_outcome: "blocked-ci"` because initial CI failed on newly opened PR #X
- **THEN** `sdd-work` SHALL run at most one bounded CI-fix pass; if CI remains pending it records `review_outcome: "blocked-ci"`, `respond_invoked: true`, and the actual non-`"skipped"` `respond_invocation_status` (e.g., `"completed"` or `"errored"` if `sdd-respond` failed; applying `needs-human-follow-up` immediately if CI failed red), and if CI passes within `CI Wait Minutes`, it MUST invoke `sdd-review` once on the updated HEAD SHA and record the **final** `sdd-review` outcome and post-re-review `respond_invoked` / `respond_invocation_status`

#### Scenario: Pending CI timeout skips respond

- **WHEN** `sdd-review` returns `review_outcome: "blocked-ci"` because checks remained pending past `CI Wait Minutes` with zero failures
- **THEN** `sdd-work` MUST skip `sdd-respond` (`respond_invoked: false`, `respond_invocation_status: "skipped"`), record `review_outcome: "blocked-ci"`, and leave PR #X open in `in-review`

#### Scenario: needs-human halts chain without pushing unreviewed commits

- **WHEN** `sdd-review` exits with `review_outcome: "needs-human"` (e.g., Round-10 halt or installed-`claude` runtime hold)
- **THEN** `sdd-work` MUST apply `needs-human-follow-up`, MUST NOT invoke `sdd-respond`, and MUST record `respond_invoked: false`, `respond_invocation_status: "skipped"`

#### Scenario: --no-chain suppresses both follow-ups

- **WHEN** the user passes `--no-chain` and `sdd-work` opens a PR
- **THEN** `sdd-work` MUST exit after PR creation without invoking `sdd-review` or `sdd-respond`

#### Scenario: Single-issue run still invokes cold two-stage review

- **WHEN** `sdd-work` implements a single issue (`N == 1`) inline and opens PR #X without `--no-chain` or `--dry-run`
- **THEN** `sdd-work` MUST invoke `sdd-review` with separate cold-context Stage 1 and Stage 2 reviewers rather than self-reviewing inline

#### Scenario: sdd-review errors on qmd unreachability or never-fallback

- **WHEN** `sdd-review` exits with `review_outcome: "errored"` because qmd is unreachable, `Bug Catcher Fallback = never` failed, or another infrastructure error occurred
- **THEN** `sdd-work` MUST skip the `sdd-respond` invocation, MUST add the `chain-failed-pre-autofix` label to the PR, and MUST emit telemetry with `respond_invoked: false` and `respond_invocation_status` absent per "Chain Outcome Telemetry"

### Requirement: Chain Outcome Telemetry

Governing: ADR-0028, ADR-0030, ADR-0039.

WHEN `sdd-work` runs the post-PR chain on at least one PR in the tick THEN the per-iteration entry in `history.jsonl` MUST include `chain_invoked: true`, `review_outcome` (one of `"approve"`, `"changes-requested"`, `"needs-human"`, `"blocked-ci"`, `"interrupted"`, `"errored"`), `respond_invoked: true|false`, and `respond_invocation_status` (one of `"accepted"`, `"completed"`, `"skipped"`, `"unavailable"`, `"errored"` — omitted when `review_outcome == "errored"` and `respond_invoked == false`), cross-checked against `tracked_prs[]`. Top-level `chain_invoked`, `review_outcome`, `respond_invoked`, and `respond_invocation_status` apply **only** to `skill == "work"` records and MUST be omitted on `skill == "review"` records. For any PR where `sdd-review` runs more than once in the tick (whether after a pre-review CI-fix pass or after an `sdd-respond` rebase/conflict-resolution push), **all six** per-PR ADR-0039 fields (`review_outcome`, `ritual_rounds`, `bug_catcher_rounds`, `bug_catcher_backend`, `fallback_reason`, `post_stage2_ripple_checked`) plus top-level and per-PR `respond_invoked` and `respond_invocation_status` describe that **final** `sdd-review` invocation and whether `sdd-respond` ran **after** it (ensuring `"needs-human"`, `"interrupted"`, and `"errored"` always attest `respond_invoked: false` — no unreviewed commit pushed after the final review halted), while iteration-level spend and activity counters (`agents_dispatched_this_iter`, `tokens_in_this_iter`, `tokens_out_this_iter`, `dollars_this_iter`, `comments_pushed`, and `budget_snapshot`) accumulate across **all** invocations in the tick so no spend or API usage is dropped:

- **Single-PR lines (`len(tracked_prs) == 1`, plus empty or pre-ADR-0039 legacy-bare lines whose `tracked_prs[]` entries omit all six ADR-0039 and per-PR respond fields)**:
  - `review_outcome == "errored"` MUST have `respond_invoked: false` and omit `respond_invocation_status`.
  - `review_outcome` in `{"needs-human", "interrupted"}` MUST have `respond_invoked: false` and `respond_invocation_status: "skipped"`.
  - For respond-eligible outcomes (`"approve"`, `"changes-requested"`, `"blocked-ci"`), `respond_invocation_status` is required, MUST NOT be `"skipped"` when `respond_invoked == true`, and MUST be `"skipped"` when `respond_invoked == false`.
  - When `len(tracked_prs) == 1` and `tracked_prs[0]` carries `review_outcome`, top-level `review_outcome` MUST match `tracked_prs[0].review_outcome`; when `tracked_prs[0]` carries `respond_invoked`, top-level `respond_invoked` and `respond_invocation_status` MUST match it.
- **Multi-PR lines (`len(tracked_prs) > 1`, `chain_invoked == true`, excluding pre-ADR-0039 legacy-bare lines which validate against the top-level-only rules above)**:
  - Entries **processed this tick** MUST include `respond_invoked` (`bool`, required whenever `respond_invocation_status` is present, plus all six ADR-0039 review fields and `respond_invocation_status` unless that entry's `review_outcome == "errored"`); **carried-forward** entries from earlier ticks MUST omit `respond_invoked` and `respond_invocation_status`. At least one entry MUST be processed this tick.
  - Top-level `review_outcome` MUST be the worst `review_outcome` among the **processed** entries using precedence `"errored"` > `"interrupted"` > `"needs-human"` > `"blocked-ci"` > `"changes-requested"` > `"approve"`.
  - Top-level `respond_invoked` MUST be `true` if and only if at least one **processed** entry has `respond_invoked == true`.
  - When top-level `respond_invoked == false`, `respond_invocation_status` MUST be omitted if top-level `review_outcome == "errored"` and `"skipped"` otherwise. When top-level `respond_invoked == true`, `respond_invocation_status` MUST equal the worst non-`"skipped"` status among processed entries with `respond_invoked == true` (`"errored"` > `"unavailable"` > `"accepted"` > `"completed"`).

`outcome: "skipped_lock"` lines MUST omit `chain_invoked`, `review_outcome`, `respond_invoked`, and `respond_invocation_status` even when `--no-chain` is set. On non-`skipped_lock` iterations:
- WHEN `--no-chain` (or `--dry-run`) is set (which suppresses both new-PR chains and prior-tick `"blocked-ci"` / `"interrupted"` drains) THEN the per-iteration entry MUST record `chain_invoked: false`, MUST omit top-level `review_outcome`, `respond_invoked`, and `respond_invocation_status`, and MUST omit `respond_invoked` / `respond_invocation_status` from every `tracked_prs[]` entry. Carried-forward `tracked_prs[]` entries MAY still retain all six ADR-0039 review fields (all-or-none).
- WHEN `--no-chain` is NOT set AND zero PRs opened or entered Post-PR Chain evaluation this tick (e.g., every worker failed before opening a PR, or only previously-held PRs are carried forward) THEN the writer MUST NOT record `chain_invoked: true` — it SHALL omit `chain_invoked` (validators MAY also accept `chain_invoked: false`), MUST omit top-level `review_outcome`, `respond_invoked`, and `respond_invocation_status`, and MUST omit `respond_invoked` / `respond_invocation_status` from every `tracked_prs[]` entry. Carried-forward `tracked_prs[]` entries MAY still retain all six ADR-0039 review fields (all-or-none).

#### Scenario: Chain runs to completion and all four fields are recorded

- **WHEN** PR #X is created and the chain runs to completion (`sdd-review` returns `approve` and `sdd-respond` is skipped or accepted)
- **THEN** the iteration's `history.jsonl` line MUST record `chain_invoked: true`, `review_outcome: "approve"`, `respond_invoked`, and `respond_invocation_status`

#### Scenario: Multi-PR chain rolls up worst processed outcome and per-PR respond status

- **WHEN** a single `sdd-work --loop` tick processes PR A (`review_outcome: "errored"`, `respond_invoked: false`, status omitted) and PR B (`review_outcome: "approve"`, `respond_invoked: true`, `respond_invocation_status: "accepted"`)
- **THEN** the history line MUST record top-level `review_outcome: "errored"`, `respond_invoked: true`, and `respond_invocation_status: "accepted"`, and validation MUST reject any line claiming top-level `review_outcome: "approve"` or `respond_invoked: false`

#### Scenario: Carried-forward PRs omit respond_invoked and do not relax or override this tick's outcome

- **WHEN** a `sdd-work --loop` tick carries forward an older open PR (six ADR-0039 fields, `respond_invoked` omitted) alongside a single PR processed this tick
- **THEN** top-level `review_outcome`, `respond_invoked`, and `respond_invocation_status` MUST be derived solely from the entry processed this tick — a carried-forward `"approve"` PR MUST NOT allow a `"needs-human"` tick to set `respond_invoked: true`, and a carried-forward `"errored"` PR MUST NOT override a clean `"approve"` tick

#### Scenario: --no-chain omits the per-stage fields

- **WHEN** `--no-chain` is set on the iteration that opens PR #X
- **THEN** the iteration's `history.jsonl` line MUST record `chain_invoked: false`
- **AND** MUST NOT include `review_outcome`, `respond_invoked`, or `respond_invocation_status` (nor per-PR `respond_invoked` / `respond_invocation_status` inside `tracked_prs[]`)

#### Scenario: Tick where no PR enters the Post-PR Chain omits chain_invoked while preserving carried-forward PRs

- **WHEN** a non-`skipped_lock` `sdd-work` tick runs without `--no-chain`, zero PRs open or enter Post-PR Chain evaluation (e.g., every worker fails before opening a PR), and one or more previously-held PRs are carried forward in `tracked_prs[]`
- **THEN** the writer SHALL omit `chain_invoked` (never recording `chain_invoked: true`; validators MAY also accept `chain_invoked: false`), MUST omit top-level `review_outcome`, `respond_invoked`, and `respond_invocation_status`, and MUST omit per-PR `respond_invoked` / `respond_invocation_status` from every `tracked_prs[]` entry while allowing carried-forward entries to retain all six ADR-0039 review fields (all-or-none)

#### Scenario: Re-review after CI fix or rebase records final invocation telemetry while summing iteration spend

- **WHEN** an initial `sdd-review` on PR #X runs `2` Stage 1 and `3` Stage 2 rounds with a `gemini-carbon-high` fallback (`fallback_reason: "claude-cli-absent"`), `sdd-respond` pushes a rebase, and the final `sdd-review` invocation in the same tick runs `1` Stage 1 and `1` Stage 2 round on `claude-code-opus-high` (`fallback_reason: null`) with no post-final-review `sdd-respond`
- **THEN** `tracked_prs[]` for PR #X MUST record `ritual_rounds: 1`, `bug_catcher_rounds: 1`, `bug_catcher_backend: "claude-code-opus-high"`, `fallback_reason: null`, and `post_stage2_ripple_checked: false` (reflecting the final `sdd-review` invocation) alongside `respond_invoked: false` and `respond_invocation_status: "skipped"`, while iteration-level `agents_dispatched_this_iter`, `tokens_in_this_iter`, `tokens_out_this_iter`, `dollars_this_iter`, `comments_pushed`, and `budget_snapshot` MUST sum across **both** invocations

### Requirement: Bounded Review Pipeline Preservation per Loop Iteration

Governing: ADR-0010, ADR-0039.

Standalone `sdd-review --loop` MUST preserve bounded review execution per PR within each loop tick: each `sdd-review` invocation MUST execute at most **one** bounded two-stage convergence pipeline per PR — Stage 1 (`1..effective_max_rounds`, default `10`) gating Stage 2 (under default `carbon-then-claude-code`: Phase 2a `1..effective_max_rounds` plus Phase 2b `1..effective_opus_max` [default `3`]; under single-phase backends: `1..effective_max_rounds`, cumulative across any code-editing ripple re-entry), plus at most **`2`** conditional post-Stage-2 ripple checks and at most **`1`** code-editing ripple re-entry into Stage 2 (per SPEC-0009) — and standalone `sdd-review --loop` MUST NOT start a second two-stage pipeline on the same PR within the same tick — with the sole exception of at most one same-tick solo retry under remaining tick budget when a concurrent pair (`k > 1`) returned `review_outcome: "interrupted"` on its partial `1/k` dollar reservation while global `dollars_estimate < max_dollars` and `minutes_elapsed < max_minutes` (per Condition #12; never on a `"needs-human"` integrity hold).

Inside `sdd-work` / `sdd-work --loop`'s Post-PR Chain (per "Post-PR Chain Invocation"), each `sdd-review` call likewise executes at most one bounded two-stage pipeline, and `sdd-work` MAY re-invoke `sdd-review` on the same PR within a single tick **only** in these bounded cases:
- At most **once** after an entry `review_outcome: "blocked-ci"` (which ran `0` Stage 1/Stage 2 rounds) when the single bounded CI-fix pass turns CI green within `CI Wait Minutes`.
- At most **once** after an `sdd-respond` rebase or conflict-resolution push following `"approve"` or `"changes-requested"` (so at most two completed two-stage pipelines can ever run on one PR in a single `sdd-work` tick, and zero unreviewed post-rebase commits can merge).
- At most **once** as a solo retry under remaining tick budget when a concurrent `k > 1` slice returned `"interrupted"` on a partial dollar reservation (never on a `"needs-human"` integrity hold).

Before launching **each Stage 1 or Stage 2 round** under any active `--loop` budget (both standalone `sdd-review --loop` **and** `sdd-work --loop`'s Post-PR Chain), `sdd-review` MUST re-evaluate `minutes_elapsed >= max_minutes` (Condition #5) and `dollars_estimate >= max_dollars` (Condition #12, when `max_dollars > 0` and `dollars_estimate != null`), using the per-run remaining share (`remaining_share_usd = reserved_share_usd - chain_spent_usd`, passing `--max-budget-usd <round_budget_usd>` where `round_budget_usd = min(effective_max_round_usd, remaining_share_usd)` [default `5.00`; `0` disables] to `claude -p`; when `#### Loop Cost Rates` is unconfigured, `$0`-rate in-harness rounds remain eligible while global `dollars_estimate < max_dollars`). On breach (`minutes_elapsed >= max_minutes`, global `dollars_estimate >= max_dollars`, `remaining_share_usd <= 0` on `claude -p` / rated in-harness rounds, or `claude -p` returning `subtype == "error_max_budget_usd"` with share exhausted `round_budget_usd == remaining_share_usd` when SPEC-0009's post-run SHA/status integrity check passed; per-round cap hits where `round_budget_usd < remaining_share_usd` follow `Bug Catcher Fallback` without returning `"interrupted"` or firing `cost_budget`; if an integrity check failed on that run, the PR is held as `"needs-human"` while reported `total_cost_usd` or conservative `round_budget_usd` is still returned to the loop lead for Condition #12 evaluation):
- **Nested inside `sdd-work --loop`'s Post-PR Chain**: halt before starting the next round and return `review_outcome: "interrupted"` plus cost/counter deltas to the `sdd-work` lead **without** touching `work.budget.json` or releasing `work.lock`, so the parent lead can drain all in-flight siblings (or retry a partial-slice miss when budget remains), write `work.budget.json` / `work.history.jsonl`, emit the final report, and release `work.lock`.
- **Standalone `sdd-review --loop`**: if a concurrent pair (`k > 1`) hit only its partial `1/k` dollar slice (returning `review_outcome: "interrupted"` after passing post-run integrity checks) and unspent budget remains after sibling pairs settle (`dollars_estimate < max_dollars` and `minutes_elapsed < max_minutes`), the lead MAY run at most one solo retry with `--max-budget-usd (min(effective_max_round_usd, max_dollars - dollars_estimate))` (using the full `max_dollars - dollars_estimate` only when `effective_max_round_usd == 0`) or leave that PR unmerged with `review_outcome: "interrupted"` for next-tick drain without ending the loop; otherwise (global `dollars_estimate >= max_dollars`, `minutes_elapsed >= max_minutes`, or a solo `k == 1` run hit the cap), stop new dispatches across pairs, drain in-flight sibling pair steps, leave interrupted PRs unmerged with `review_outcome: "interrupted"`, update `review.budget.json` and `review.history.jsonl` (`stop_conditions_fired`), emit the final report, and release `review.lock`.

In unattended `--loop` ticks, both of the following conditions MUST fail conservatively without merging, MUST NOT halt the entire loop (use `answer: "hold"`, never `"stop"`), and MUST record an entry in `gates[]`:

- Reaching the applicable round cap unresolved in Stage 1 (`effective_max_rounds`), Stage 2 (Phase 2a or Phase 2b Carbon fallback `carbon_rounds >= effective_max_rounds`, Phase 2b Opus `opus_rounds >= effective_opus_max` under `carbon-then-claude-code`, or single-phase `bug_catcher_rounds >= effective_max_rounds`), or the post-Stage-2 ripple cap → hold the PR as `needs-human-follow-up` (`review_outcome: "needs-human"`, `gates[]` `name: "max-rounds-reached"`, `answer: "hold"`).
- An installed `claude` CLI failing at runtime under `Bug Catcher Fallback: ask-on-error` → hold the PR as `needs-human-follow-up` (`review_outcome: "needs-human"`, `gates[]` `name: "bug-catcher-runtime-error"`, `answer: "hold"`) rather than silently falling back.

Under `Bug Catcher Fallback: never`, absent or failing `claude` CLI MUST record `review_outcome: "errored"` (`chain-failed-pre-autofix`).

Across iterations, the post-feedback-merge gate (per "Post-Feedback-Merge Gate") continues to gate merges after human review comments are addressed.

#### Scenario: Two iterations on the same PR each run at most one bounded pipeline

- **WHEN** iteration 1 of `sdd-review --loop` runs `sdd-review` on PR #142 (one two-stage convergence pipeline capped per phase at `effective_max_rounds` / `effective_opus_max`, max `2` ripple passes, max `1` code re-entry) and iteration 2 runs again after new commits arrive
- **THEN** iteration 2 MUST execute at most one bounded two-stage pipeline per SPEC-0009 and ADR-0039
- **AND** MUST NOT start a second pipeline on #142 inside the same `sdd-review --loop` tick (aside from the bounded Condition #12 partial-slice solo retry on an `"interrupted"` `k > 1` pair)

#### Scenario: Unattended loop holds PR on round-cap unresolved bugs or installed claude CLI error without stopping loop

- **WHEN** an unattended `sdd-review --loop` tick hits its applicable Stage 2 round cap (`carbon_rounds >= effective_max_rounds` for Phase 2a or Phase 2b Carbon fallback, `opus_rounds >= effective_opus_max` [default `3`] for Phase 2b Opus under `carbon-then-claude-code`, or `bug_catcher_rounds >= effective_max_rounds` for single-phase backends) with `BUGS_FOUND` (OR an installed `claude` CLI fails at runtime under `Bug Catcher Fallback: ask-on-error`)
- **THEN** the skill MUST mark the PR `needs-human-follow-up` (`review_outcome: "needs-human"`), MUST NOT merge it, and MUST record the event in `gates[]` with `answer: "hold"` (never `"stop"`) so other PRs and subsequent ticks proceed

#### Scenario: Nested Post-PR Chain review budget breach returns interrupted without releasing parent work.lock

- **WHEN** one of two parallel Post-PR Chain `sdd-review` runs inside `sdd-work --loop` hits share-exhausted `error_max_budget_usd` (`round_budget_usd == remaining_share_usd`) or `wall_clock_budget` while a sibling worker is still running
- **THEN** the nested `sdd-review` MUST halt before its next round and return `review_outcome: "interrupted"` plus cost/counter deltas WITHOUT touching `work.budget.json` or releasing `work.lock`, allowing the `sdd-work` lead to drain the sibling, write `work.budget.json` / `work.history.jsonl`, emit the final report (if a ceiling fired), and release `work.lock`

### Requirement: Final Report on Stop

When the loop halts for any reason, the skill MUST emit a final report covering: the stop cause, total iterations used, total PRs touched, total minutes elapsed, total dollars estimated, list of gates fired with their answers, and the path to the persisted `budget.json` and `history.jsonl` for further inspection. The report MUST be emitted before lockfile release.

#### Scenario: Final report after cost-budget stop

- **WHEN** condition #12 fires on iteration 4
- **THEN** the skill MUST emit a final report naming `cost_budget`, citing `dollars_estimate=$25.43 / max_dollars=$25`, listing the gates fired across iterations 1-4, and pointing to `.sdd/loop/work.budget.json` and `.sdd/loop/work.history.jsonl`
- **AND** MUST release `.sdd/loop/work.lock` after the report is emitted

## Out of Scope

- Scheduled-agent integration via the `schedule` skill (cron-style remote runs).
- Web-dashboard observability for loop telemetry.
- Multi-machine loop coordination (e.g., distributed lockfiles across hosts).
- Autonomous looping for read-only skills (`/sdd:audit`, `/sdd:check`) — a separate ADR.
- Adding new gate categories beyond those governed by ADR-0028 and ADR-0039 — future ADRs may add gates as novel decisions are discovered.
