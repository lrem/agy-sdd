# Design: /loop Autonomous Mode for /sdd:work and /sdd:review

## Overview

ADR-0028 chose a skill-side `--loop` flag (Option 2) over status-quo manual wrapping, background-daemon mode, or pure runtime wrapping. This spec realizes that decision: the runtime `/loop` skill remains the re-invocation engine, and `/sdd:work` / `/sdd:review` enforce the autonomous-mode contract — stop conditions, concurrency, user-prompt gates, budget ceilings, and inter-iteration telemetry — on every tick.

The *how* is three on-disk artifacts per skill (`{skill}.lock`, `{skill}.budget.json`, `{skill}.history.jsonl` under `.sdd/loop/`), one heartbeat/lease timestamp check that is the sole authority on lock staleness (with owner-checked release), six conservative `ask_question` gates that fire on every relevant tick (no debouncing), four declared budgets (iterations, distinct PRs, wall-clock minutes, dollar estimate when counts and rates are available) inclusive across the run, and a resume contract that restores counters from the most recent history line while recomputing fresh stop-condition and gate evaluations. The *why* is that Option 2 is the only option that preserves bounded per-PR review pipelines (ADR-0010 as extended by ADR-0039's two-stage cold-context review capped at `Max Rounds = 10`) and the user-in-the-loop preference without redesigning the runtime scheduler.

This is not a web surface. ADR-0018 security-by-default does not apply. All artifacts live under `.sdd/loop/` (covered by SPEC-0019's `.sdd/` gitignore entry).

## Architecture

The high-level flow has two halves: a control-flow loop (lockfile, budget, stop-condition evaluation, telemetry) and a gate block (the six `AskUserQuestion` gates). The two diagrams below are reproduced from ADR-0028 for reference; the spec preserves them as the canonical visual contract.

### Control flow

```mermaid
flowchart TD
  Start([User: /loop /sdd:work --loop]) --> RuntimeLoop[/loop runtime: schedule next tick/]
  RuntimeLoop --> Tick{New tick fires}
  Tick --> LockCheck{Lockfile present?}
  LockCheck -->|no| AcquireLock[Acquire .sdd/loop/work.lock]
  LockCheck -->|yes| LeaseCheck{"now_utc <= lease_expires_at?"}
  LeaseCheck -->|yes, --lock=skip| SkipNote["One-line skip note:<br/>'previous iter active'"] --> RuntimeLoop
  LeaseCheck -->|no| ReapLock["Reap expired lease<br/>'lease expired'"] --> AcquireLock

  AcquireLock --> ReadBudget[Read budget.json]
  ReadBudget --> StopEval{"Stop conditions<br/>1-7, 10-12 met?"}
  StopEval -->|yes| FinalReport[Emit final report] --> ReleaseLock["Owner-checked release_lock"] --> Done([Loop ends])
  StopEval -->|no| GateBlock[See gate-flow diagram below]

  GateBlock --> RunBody["Run skill body:<br/>renew lease before/after<br/>blocking steps, open PRs"]
  RunBody --> Telemetry["Append history.jsonl<br/>incl. gates fired<br/>+ emit status block"]
  Telemetry --> UpdateBudget["Update budget.json<br/>tokens/dollars or null,<br/>agents, PRs, comments, merges"] --> ReleaseLock2["Owner-checked release_lock"] --> RuntimeLoop

  classDef gate fill:#fce8b2,stroke:#b58900
  classDef stop fill:#fbb,stroke:#900
  classDef cheap fill:#bfb,stroke:#090
  class GateBlock gate
  class FinalReport,Done stop
  class AcquireLock,ReapLock,ReleaseLock,ReleaseLock2,Telemetry,UpdateBudget cheap
```

### Gate flow

```mermaid
flowchart TD
  Enter([Stop conditions did NOT trigger<br/>— enter gate block]) --> Drift{Gate 1: Backlog<br/>drifted?}
  Drift -->|yes| AskDrift[AskUserQuestion:<br/>re-propose batch?]
  AskDrift --> DriftAns{User: stop?}
  DriftAns -->|stop| Halt([Halt loop])
  DriftAns -->|continue/re-propose| Amb
  Drift -->|no| Amb

  Amb{Gate 2: Ambiguous<br/>acceptance criteria?} -->|yes| AskAmb[AskUserQuestion:<br/>skip / escalate / proceed]
  AskAmb --> AmbAns{User: stop?}
  AmbAns -->|stop| Halt
  AmbAns -->|skip/escalate/proceed| Budget
  Amb -->|no| Budget

  Budget{Gate 3: Any budget<br/>at &ge; 80%?} -->|yes| AskBudget[AskUserQuestion:<br/>continue / raise ceiling /<br/>stop — combined message<br/>across tripped budgets]
  AskBudget --> BudgetAns{User: stop?}
  BudgetAns -->|stop| Halt
  BudgetAns -->|continue/raise| PostMerge
  Budget -->|no| PostMerge

  PostMerge{Gate 4: Review-loop<br/>post-feedback merge?} -->|yes| AskMerge[AskUserQuestion:<br/>merge now /<br/>hold for human re-review]
  AskMerge --> MergeAns{User: stop?}
  MergeAns -->|stop| Halt
  MergeAns -->|merge/hold| ForceUnlock
  PostMerge -->|no| ForceUnlock

  ForceUnlock{Gate 5: --lock=force<br/>requested?} -->|yes| AskForce[AskUserQuestion:<br/>force-unlock previous<br/>iteration's lock?]
  AskForce --> ForceAns{User: confirm?}
  ForceAns -->|no/stop| Halt
  ForceAns -->|yes| Repeat
  ForceUnlock -->|no| Repeat

  Repeat{Gate 6: Same issue/PR<br/>failed twice with<br/>same root cause?} -->|yes| AskRepeat[AskUserQuestion:<br/>skip / retry once /<br/>stop the loop]
  AskRepeat --> RepeatAns{User: stop?}
  RepeatAns -->|stop| Halt
  RepeatAns -->|skip/retry| RunBody
  Repeat -->|no| RunBody([Run skill body])

  classDef gate fill:#fce8b2,stroke:#b58900
  classDef stop fill:#fbb,stroke:#900
  class AskDrift,AskAmb,AskBudget,AskMerge,AskForce,AskRepeat gate
  class Halt stop
```

## Lockfile and Concurrency

### Lockfile schema

`.sdd/loop/{skill}.lock` is JSON:

```json
{
  "owner_id": "conv-3b4102e2-iter-3",
  "iteration": 3,
  "started_at": "2026-12-26T14:50:00Z",
  "heartbeat_at": "2026-12-26T14:55:00Z",
  "lease_expires_at": "2026-12-26T15:25:00Z",
  "skill": "work"
}
```

Atomic write: the skill writes to `.sdd/loop/{skill}.lock.tmp`, calls `fsync`, and renames over the target. POSIX rename guarantees atomicity on the same filesystem.

### Lease-expiry check and renewal

```
now_utc <= lease_expires_at   # ACTIVE (skip tick or wait)
now_utc > lease_expires_at    # EXPIRED (reap and acquire)
unparseable lease_expires_at  # AMBIGUOUS (treat as ACTIVE, emit warning)
```

Because a single blocked agent step cannot heartbeat mid-call, renew `heartbeat_at` and extend `lease_expires_at` atomically **immediately before entering** each blocking step and **immediately after it returns**, using a lease TTL (`--lease-minutes`, default `30`) longer than the longest expected single step. Inside `run_workflow`, renew between stages.

On graceful exit, `release_lock(skill, owner_id)` reads `{skill}.lock` first and unlinks **only** if `lock.owner_id == owner_id` so a run whose lease already expired cannot delete a successor's lock.

### Why lease expiry is the *sole* staleness signal

Because Antigravity executes each shell command in a fresh subshell (`$$` exits immediately), ephemeral OS PID checks falsely report live runs as dead. ADR-0028 (as amended by ADR-0038) is explicit on the two contradictions retired alongside PID checks:

1. **Worktrees are not lock state.** `skills/sdd-work/SKILL.md` Rules require preserving worktrees for failed issues. Failed-issue worktrees can therefore long outlive the iteration that created them.

2. **Subagent/team membership is not lock state.** Single-agent fallback iterations leave no subagents to enumerate, so absence of subagents must never mark a lock stale.

Worktrees and subagent membership are orthogonal cleanup state, not lock state. The lockfile's authority is its lease timestamp; lease expiry is the only signal the loop trusts.

### Expired-lease reaping

```
read lockfile → check now_utc vs lease_expires_at
  active  → --lock=skip: emit "previous iter active" note, return
            --lock=wait: poll until released/expired or wall-clock budget exhausted
            --lock=force: fire force-unlock gate, then reap if confirmed
  expired → reap (unlink), then acquire fresh lease
  ambig.  → treat as active (skip), emit one-line warning
```

## Budget Model

### `budget.json` schema

The schema is defined normatively in spec.md ("Budget Schema and Persistence"). Fields are written atomically (write-temp + rename) on every tick. The dollar estimate is the canonical spend signal; wall-clock alone is a poor proxy because a 4-agent iteration costs roughly 4× a single-agent iteration of the same duration.

### `history.jsonl` schema

Append-only JSON Lines. Each line corresponds to exactly one iteration (including iterations that were skipped due to lock contention — those carry `outcome: "skipped_lock"`). The `gates[]` array is the most important debug surface for "why did the loop stop?": every `AskUserQuestion` invocation across the iteration is captured verbatim, so a post-mortem can reconstruct user choices without replaying the run.

The line schema is enumerated normatively in spec.md ("Telemetry Schema"). Beyond the per-iteration counters and `gates[]`, the schema also records two arrays of typed inputs that the resume contract relies on:

- `tracked_prs[]` — one entry per PR the iteration interacted with, capturing `number`, `branch`, `head_sha_at_iteration_start` (observed at iteration entry, or initial PR head SHA at creation before Post-PR Chain commits when newly opened this tick), `head_sha_at_iteration_end`, and `state_at_end`, plus (all-or-none per entry: all six for reviewed or carried-forward open PRs including on `chain_invoked: false` ticks, or none for unreviewed `--no-chain` and pre-ADR-0039 logs) the six ADR-0039 fields `review_outcome`, `ritual_rounds`, `bug_catcher_rounds` (`carbon_rounds + opus_rounds`), `bug_catcher_backend` (including `"carbon-then-claude-code"`), `fallback_reason`, and `post_stage2_ripple_checked`. When `skill == "work"` and `chain_invoked == true`, entries processed this tick MUST carry `respond_invoked` (`bool`, required whenever `respond_invocation_status` is present, and `respond_invocation_status` unless `review_outcome == "errored"`) on multi-PR lines (`len(tracked_prs) > 1`, excluding pre-ADR-0039 legacy-bare multi-PR lines which validate against top-level-only rules), while carried-forward entries MUST omit them; on single-PR lines (`len(tracked_prs) == 1`) per-PR `respond_invoked` is optional (matching top-level fields if present, and omitted in the single-PR example below). All six ADR-0039 review fields (`review_outcome`, `ritual_rounds`, `bug_catcher_rounds`, `bug_catcher_backend`, `fallback_reason`, `post_stage2_ripple_checked`) plus the respond fields describe the final `sdd-review` invocation on that PR in the tick and any post-final-review respond activity (while iteration-level `agents_dispatched_this_iter`, `tokens_*_this_iter`, `dollars_this_iter`, `comments_pushed`, and `budget_snapshot` accumulate across all invocations in the tick), so the resume contract can reconcile open PRs by SHA equality without external probing, `sdd-review --loop` knows when to re-admit `"blocked-ci"` PRs or label-cleared holds on the same HEAD SHA, and operators can audit Stage 1/Stage 2 convergence, backend fallbacks, and per-PR respond outcomes without hiding failures or letting carried-forward entries pollute this tick's rollup.
- `active_worktrees[]` — one entry per worktree left on disk (successful or failed), capturing `path`, `branch`, and `head_sha`. Failed-issue worktrees are preserved per `skills/work/SKILL.md` Rules; recording them in history lets resume report them without scanning the filesystem.
- `chain_invoked` (bool), `review_outcome` (one of `"approve"`, `"changes-requested"`, `"needs-human"`, `"blocked-ci"`, `"interrupted"`, `"errored"`), `respond_invoked` (bool), and `respond_invocation_status` (one of `"accepted"`, `"completed"`, `"skipped"`, `"unavailable"`, `"errored"` — omitted when `review_outcome == "errored"` and `respond_invoked == false`) — typed inputs for the post-PR chain pattern (per spec.md "Chain Outcome Telemetry"), permitted only on `skill == "work"` records (MUST be omitted on `skill == "review"` records). On single-PR (or legacy-bare) lines, `"errored"` requires `respond_invoked: false` and status omitted, `"needs-human"` / `"interrupted"` require `respond_invoked: false` and `"skipped"`, and respond-eligible outcomes (`"approve"`, `"changes-requested"`, `"blocked-ci"`) require `respond_invocation_status` (non-`"skipped"` if `true`, `"skipped"` if `false`); top-level fields match `tracked_prs[0]` (when present). On multi-PR lines, top-level `review_outcome` equals the worst outcome among processed entries (`errored` > `interrupted` > `needs-human` > `blocked-ci` > `changes-requested` > `approve`), `respond_invoked` is `true` iff any processed entry has `respond_invoked: true`, and `respond_invocation_status` equals the worst non-`"skipped"` status among responded entries (`errored` > `unavailable` > `accepted` > `completed`). `outcome: "skipped_lock"` lines MUST omit all four chain fields (even under `--no-chain`). On non-`skipped_lock` ticks, when `--no-chain` (or `--dry-run`) is set (which skips both new-PR chains and prior-tick `"blocked-ci"` / `"interrupted"` drains), only `chain_invoked: false` is recorded; when `--no-chain` is NOT set and zero PRs opened or entered Post-PR Chain evaluation (e.g., all workers failed pre-PR or only held PRs are carried forward), `chain_invoked` is omitted (validators also accept `chain_invoked: false`); in both cases the other three top-level fields and per-PR `respond_*` fields are omitted while carried-forward `tracked_prs[]` entries may retain all six ADR-0039 fields (all-or-none). Deprecated `autofix_pr_*` keys are rejected by `scripts/sdd-telemetry.py`.

`comments_pushed` counts BOTH top-level review comments AND reply-to-comment messages — both consume tracker API rate limits and represent loop-driven activity, so a single counter that conflates the two is the faithful spend proxy in single-PR review mode (where `prs_touched` is informational and `comments_pushed`/`merges_attempted` carry the meaningful signal).

A canonical example line:

```jsonl
{
  "iteration": 2,
  "skill": "work",
  "started_at": "2026-05-09T14:50:00Z",
  "ended_at": "2026-05-09T14:58:00Z",
  "outcome": "ok",
  "tracked_prs": [
    {"number": 142, "branch": "feature/123-foo", "head_sha_at_iteration_start": "abc1234", "head_sha_at_iteration_end": "def5678", "state_at_end": "open", "review_outcome": "approve", "ritual_rounds": 1, "bug_catcher_rounds": 1, "bug_catcher_backend": "claude-code-opus-high", "fallback_reason": null, "post_stage2_ripple_checked": false}
  ],
  "active_worktrees": [
    {"path": ".sdd/worktrees/feature/123-foo", "branch": "feature/123-foo", "head_sha": "def5678"}
  ],
  "chain_invoked": true,
  "review_outcome": "approve",
  "respond_invoked": true,
  "respond_invocation_status": "accepted",
  "gates": [],
  "stop_conditions_fired": []
}
```

### Multi-budget 80% gate batching

Pseudocode for the gate-batching algorithm (single firing, combined prompt):

```
tripped = []
if iterations_used + 1 >= 0.8 * max_iterations: tripped.append("iterations")
if len(prs_touched) + projected_new_prs >= 0.8 * max_prs and not single_pr_mode: tripped.append("prs")
if minutes_elapsed >= 0.8 * max_minutes: tripped.append("minutes")
if dollars_estimate + projected_iter_dollars >= 0.8 * max_dollars and max_dollars > 0: tripped.append("dollars")

if any(matches_100pct(t) for t in tripped):
    fire_stop_condition(t)   # 100% wins; gate is suppressed
elif tripped:
    prompt = combined_prompt(tripped)   # one AskUserQuestion call
    answer = ask(prompt, options=["continue", "raise", "stop"])
    record_gate("budget-escalation", prompt, answer)
    if answer == "stop": halt()
    elif answer == "raise": prompt_for_new_ceilings(tripped)
```

The 100%-wins rule keeps the failure mode unambiguous: a tick that simultaneously trips a 100% stop and an 80% gate halts at the stop condition rather than asking the user a question whose answer is moot.

### Rate-table sourcing

For bounded multi-iteration runs, Antigravity's `run_workflow` enforces `max_tokens`, `max_agents`, and `max_seconds` natively via `with_budget(...)` and exposes exact `tokens_used()` counts. Outside `run_workflow`, when exact token counts are unavailable, `tokens_in` and `tokens_out` are recorded as JSON `null` (never fake `0`).

When exact token counts are available, dollar estimation uses a project-configured `#### Loop Cost Rates` block in the active memory file (`AGENTS.md` / `GEMINI.md` / `CLAUDE.md`) under `### SDD Configuration` (rows like `| your-model-id | 0.00 | 0.00 |` in USD per million input / output tokens). For headless Stage 2 Claude Code calls (`claude -p --output-format json`), `sdd-review` parses `total_cost_usd` (or `usage.input_tokens` / `usage.output_tokens` × `#### Loop Cost Rates` when absent) and returns it to the **top-level loop lead**, which is the sole writer of `budget.json` and records `rate_table_source` (`"claude-cli-json"`, `"{memory-file} SDD config"`, `"{memory-file} SDD config + claude-cli-json"`, or `"none"`). Both `minutes_elapsed` and `dollars_estimate` are re-checked before **every** Stage 1 and Stage 2 round under `--loop`. For `k` concurrent runs (overlapping Stage 2 pairs or parallel Post-PR Chains), the top-level lead initializes `spent_dollars = dollars_estimate if dollars_estimate is not None else 0.0` (when `max_dollars > 0` so `--max-budget-usd <round_budget_usd>` is always passed from Round 1), reserves disjoint dollar shares `reserved_share_usd = available_dollars / k` (`available_dollars = max_dollars - spent_dollars - in_flight_reserved_dollars`), tracks cumulative `chain_spent_usd` per chain/pipeline, passes `--max-budget-usd <round_budget_usd>` (`min(effective_max_round_usd, remaining_share_usd)`, default `Bug Catcher Max Round USD = 5.00`; `0` disables) to `claude -p` on each Stage 2 round (halting `claude -p` — and in-harness rounds when `#### Loop Cost Rates` is configured — returning `review_outcome: "interrupted"` when `remaining_share_usd <= 0`; `$0`-rate unconfigured in-harness rounds remain eligible while `dollars_estimate < max_dollars`), conservatively charges `round_budget_usd` (NOT the full `reserved_share_usd`; `cost_estimated_from_max_budget: true`, non-reclaimed) if a launched `claude -p` run ends without a cost envelope (e.g., timeout), treats per-round cap hits (`round_budget_usd < remaining_share_usd`) under `Bug Catcher Fallback` rather than `cost_budget`, and reclaims remaining unspent reservations as runs return.

## Resume Contract

### Restored vs. recomputed

| Restored from last `history.jsonl` line | Recomputed on resume entry |
|-----------------------------------------|----------------------------|
| `iterations_used`, iteration counter | Stop-condition evaluation for the next iteration |
| `prs_touched`, `comments_pushed`, `merges_attempted` | Gate evaluation for the next iteration (no replay) |
| `minutes_elapsed`, `tokens_in`, `tokens_out`, `agents_dispatched`, `dollars_estimate` | Per-iteration timestamp, elapsed-since-last-tick |
| `qmd_failures_consecutive` | Lockfile state (lease-expiry check + reap) |
| `tracked_prs[]`, `active_worktrees[]` (typed inputs for reconciliation) | Current remote HEAD per recorded branch (for SHA comparison) |
| Recorded `gates[]` (audit only) | Drift-gate firing decision per recorded PR |

The split principle: counters are durable; *judgments* are not. A user's "raise the ceiling" answer in a prior session was bound to that session's context; replaying it silently in a resumed session would let stale judgments rubber-stamp new work.

### Drift handling

For each open PR recorded in `tracked_prs[]` (i.e., entries whose `state_at_end == "open"`):

```
for pr in last_history_line.tracked_prs:
    if pr.state_at_end != "open":
        continue                        # merged/closed are skipped silently with a one-line note
    recorded_sha = pr.head_sha_at_iteration_end
    current_sha  = git ls-remote origin {pr.branch} | head -1
    if recorded_sha == current_sha:
        re-attach pr silently           # PR has not moved since prior iteration ended
    else:
        fire AskUserQuestion(
          f"PR #{pr.number} has diverged since the prior iteration crashed — re-attach, skip, or stop the loop?",
          options=["re-attach", "skip", "stop"]
        )

for wt in last_history_line.active_worktrees:
    if exists(wt.path) and current_branch(wt.path) == wt.branch and current_head(wt.path) == wt.head_sha:
        re-attach wt silently
    else:
        emit_one_line_note(f"Worktree {wt.path} diverged or missing — leaving in place per worktree-preservation rule")
```

The same SHA-equality check (refined by the most recent `history.jsonl` record for PR `#N` and hold-label removal) covers `/sdd:review --loop` and `sdd-work --loop` PR draining: skipped/deferred open PRs carry forward their last `review_outcome`; if `remote_head_sha == head_sha_at_iteration_end`, `"blocked-ci"` and `"interrupted"` PRs are re-admitted, `"needs-human"` / `"errored"` PRs remain held only while their hold label (`needs-human-follow-up` / `chain-failed-pre-autofix`, applied directly by `sdd-review`) is present, and `"changes-requested"` / `"approve"` PRs defer until new commits arrive.

Worktrees with no associated open PR are reported (one-line note per worktree) but never auto-cleaned, consistent with `skills/work/SKILL.md` Rules.

## qmd-Unreachable Detection Protocol

Wrapped skills (`/sdd:work`, `/sdd:review`) hard-fail on qmd outage per ADR-0024 sub-decision 2. The signal contract for the loop layer:

- **Sentinel stderr**: any line on stderr containing the literal token `qmd-unreachable`. The wrapped skill's qmd error path is already documented to surface this token via the `references/qmd-helpers.md` § "Error Handling" pattern.
- **Reserved exit code**: `EX_QMD_UNREACHABLE = 78` (chosen to match BSD `sysexits.h` `EX_CONFIG`, the closest semantic match: "configuration error" — qmd is the plugin's configured retrieval primitive).

Either signal is sufficient. The loop reads the wrapped skill's exit status first; on non-zero, it scans the stderr buffer for the sentinel as a fallback so the protocol is robust against subprocess wrappers that lose the exit code.

State machine: `qmd_failures_consecutive` is incremented when a tick exits with the qmd signal; reset to `0` on any successful tick. On increment to `2`, condition #11 fires and the loop halts with a user-facing message naming ADR-0024.

## AskUserQuestion Gate Catalog

| Gate | Trigger | Prompt template | Options | Resulting action |
|------|---------|-----------------|---------|------------------|
| Backlog Drift | Unblocked-issue set differs from prior iteration's snapshot | "Backlog changed since last iteration. Re-propose the next batch?" | `re-propose`, `continue`, `stop` | `re-propose`: re-run discovery this tick. `continue`: use prior plan. `stop`: halt. |
| Ambiguous Criteria | Issue lacks `### Acceptance Criteria` section or contains TBD/TODO | "Issue #N has ambiguous criteria. Skip, escalate, or proceed with my best interpretation?" | `skip`, `escalate`, `proceed`, `stop` | `skip`: drop from this iteration. `escalate`: leave a tracker comment requesting clarification. `proceed`: dispatch with best-effort interpretation. `stop`: halt. |
| Budget Escalation | One or more active budgets at ≥80% (combined message if multiple) | "Approaching {budget(s)} ({used}/{total} each). Continue, raise ceiling(s), or stop?" | `continue`, `raise`, `stop` | `continue`: proceed without changes. `raise`: prompt for new ceilings, update `budget.json`. `stop`: halt. |
| Post-Feedback Merge | `/sdd:review --loop` would merge a PR after responder addressed *human* feedback | "Responder addressed human feedback on PR #N. Merge now or hold for human re-review?" | `merge`, `hold`, `stop` | `merge`: invoke merge API. `hold`: leave PR with comments, do not merge this iteration. `stop`: halt. |
| Force-Unlock | `--lock=force` and lockfile present | "Force-unlock previous iteration's lock? This may corrupt in-flight work." | `yes`, `no`, `stop` | `yes`: reap lock and continue. `no`: skip this tick. `stop`: halt. |
| Repeated Failure | Same issue/PR failed in two consecutive iterations with the same root cause | "Issue/PR #N failed twice with: {root-cause}. Skip, retry once more, or stop the loop?" | `skip`, `retry`, `stop` | `skip`: defer #N for the rest of the run. `retry`: dispatch one more attempt. `stop`: halt. |

All six ADR-0028 iteration-entry gates are re-evaluated on every tick (no debounce). In addition, `--resume` uses the `resume-divergence` drift gate, and unattended `sdd-review` runs record per-PR holds with `name: "max-rounds-reached"` or `"bug-catcher-runtime-error"` and `answer: "hold"` (non-halting — only `"stop"` triggers Condition #10).

## Post-PR Chain Pattern

After `sdd-work` opens a PR (including single-issue `N == 1` runs — never inline self-review), the loop hands the PR off through a two-stage chain: a bounded cold-context two-stage review pipeline (`sdd-review`, per SPEC-0009 and ADR-0039 — Stage 1 cheap ritual gate + Stage 2 adversarial bug catcher, each capped at `Max Rounds`, default `10`, plus conditional post-Stage-2 ripple check), followed by a bounded CI/conflict/review-comment pass (`sdd-respond` or an inline CI-fix loop in the worktree). The chain is unconditional within the iteration unless the user passes `--no-chain`. ADR-0030 and ADR-0039 are the governing decisions; the spec.md requirements "Post-PR Chain Invocation" and "Chain Outcome Telemetry" are their normative form.

### Sequence

```mermaid
sequenceDiagram
  participant W as sdd-work
  participant GH as Tracker / GitHub
  participant R as sdd-review (cold 2-stage)
  participant A as sdd-respond

  W->>GH: Open PR #X
  alt --no-chain
    W-->>W: record chain_invoked=false and exit
  else chain enabled (default)
    W->>R: invoke sdd-review X (wait &lt;= CI Wait Min; Stage 1 + Stage 2 per ADR-0039)
    R-->>W: review_outcome in {approve, changes-requested, needs-human, blocked-ci, interrupted, errored}
    alt review_outcome == errored
      W->>GH: ensure chain-failed-pre-autofix label
      W-->>W: record respond_invoked=false (omit status) and exit
    else review_outcome == needs-human
      W->>GH: ensure needs-human-follow-up label
      W-->>W: record respond_invoked=false, status=skipped and exit (no unreviewed push)
    else review_outcome == interrupted
      W-->>W: nested review returns deltas (no lock/budget touch); lead drains siblings, skips respond
    else review_outcome == blocked-ci (pending timeout)
      W-->>W: record respond_invoked=false, status=skipped (drain on next tick)
    else review_outcome == blocked-ci (initial CI failed, 1 pass max)
      W->>A: bounded CI-fix pass (max 1; red on re-drain -> needs-human)
      opt CI green within CI Wait Min
        W->>R: invoke sdd-review X once on fixed SHA
      end
    else approve or changes-requested
      W->>A: skip if clean; pre-check budget before rebase push, then re-invoke sdd-review X on new SHA
      A-->>W: accepted / completed / skipped / errored
    end
  end
```

PR creation itself is never blocked by chain failures.

### Cost accounting

Under `sdd-work --loop`, **only the `sdd-work` lead** owns `work.lock` and writes `work.budget.json` / `work.history.jsonl` (no separate `review.budget.json` is written, avoiding double-counting and concurrent-write races). Before dispatching `M` parallel Post-PR Chains, the `sdd-work` lead reserves `reserved_share_usd = available_dollars / M` per chain; nested `sdd-review` and `sdd-respond` runs enforce their remaining share (tracking cumulative `chain_spent_usd`, passing `--max-budget-usd <round_budget_usd>` where `round_budget_usd = min(effective_max_round_usd, reserved_share_usd - chain_spent_usd)` to `claude -p` on each round, and halting returning `review_outcome: "interrupted"` when `remaining_share_usd <= 0` on `claude -p` or rated in-harness rounds) and return structured `total_cost_usd` (or conservative `round_budget_usd` with `cost_estimated_from_max_budget: true` when `--max-budget-usd` was passed and a timeout/crash produced no envelope) / token / counter deltas to the lead rather than writing `work.budget.json` or releasing `work.lock`. When a nested `sdd-review` hits a wall-clock or budget cap, it returns `review_outcome: "interrupted"` so the `sdd-work` lead can drain all in-flight siblings (or retry a partial-slice miss when budget remains), persist `work.budget.json` and `work.history.jsonl` (including `chain_invoked`, `review_outcome`, `respond_invoked`, `respond_invocation_status`), emit the final report if a ceiling fired, and release `work.lock`.

### Interaction with --loop

Each loop iteration runs a self-contained chain per PR. ADR-0028's gates (backlog drift, ambiguous criteria, budget escalation, post-feedback merge, force-unlock, repeated failure) fire BEFORE the chain — they decide whether to start a new iteration at all. Once an iteration begins and opens a PR, the chain is unconditional within that iteration unless `--no-chain` is set. There is no per-PR gate that interposes between PR creation and `sdd-review`; `sdd-review` runs one bounded two-stage convergence pipeline (ADR-0039, defaulting to `needs-human-follow-up` on Round-10 deadlocks or installed-`claude` runtime errors under `ask-on-error`), and the post-feedback-merge gate is the human-mediated checkpoint that can pause merging after human feedback. This preserves ADR-0028's iteration mechanics (gates as iteration-entry decisions) while bounding review execution inside each tick.

## Tradeoffs

- **Chattiness vs. autonomy.** Six gates can prompt several times per long run. The deliberate stance: chatty is the conservative default. Users who want quieter autonomy lower budgets so the loop ends sooner, rather than the plugin relaxing gates. Debouncing gates across iterations would be the obvious "less chatty" lever; the explicit choice not to debounce is documented here so a future contributor doesn't quietly add it.
- **Cost-tracking accuracy vs. complexity.** The dollar estimate is computed from token counts × per-model rates. Real Anthropic billing also includes prompt-caching discounts, vision tokens, and extended-thinking overhead — none of which are modeled. The estimate is conservative-by-construction (no caching discount applied), which is acceptable because the failure mode of an over-estimate is "stop the loop early"; the failure mode of an under-estimate is "overspend." We pick the safer bias.
- **Lock semantics under crash.** Lease expiry handles the common crash path (lease expires → reap on next tick) without relying on ephemeral subshell PIDs. Sizing `--lease-minutes` (default 30) longer than the longest blocking step and checking `owner_id` before unlinking avoid premature reaping and accidental cross-run deletion. Ambiguous/unparseable timestamps are treated as active (skip with a warning) so worst case is a wasted tick rather than corruption.
- **Explicit choice to NOT debounce gates across iterations.** A user can answer the same gate ten times in a long run. The alternative — caching the answer — would let stale judgments accumulate, which is exactly the silent-novel-action risk that "skew conservative" is meant to avoid. We accept the chattiness.
- **Single-PR review mode is asymmetric.** `prs_touched` is informational there; `comments_pushed` and `merges_attempted` are the meaningful spend surface. We chose to keep the same `budget.json` schema across modes (rather than two separate schemas) so resume and inspection tooling can be uniform; the inactive dimensions are documented as such.

## Testing Strategy

ADR-0028 sub-decision "Confirmation" enumerates 9 integration tests (items 4-9 directly test loop behavior). Each becomes an eval scaffold under SPEC-0017 (skill evaluation and CI testing):

1. **PR-touch budget exhaustion** — `/loop /sdd:work --loop --max-iterations 5 --max-prs 1` against a fixture backlog with two ready stories; assert stop at iteration 2 with `prs_touched_budget` cause.
2. **Active-lease skip vs. expired-lease reap** — two parallel tests asserting the lockfile contention behavior under an active and expired lease respectively, plus owner-checked `release_lock(skill, owner_id)`. Confirms lease expiry is the sole staleness signal.
3. **Six-gate sandbox** — fixture triggering each `AskUserQuestion` gate; assert the prompt text matches the spec catalog and each invocation appears in the next history line's `gates[]` array.
4. **qmd-unreachable persistence** — mock the wrapped skill to emit the `qmd-unreachable` sentinel for two consecutive iterations; assert condition #11 fires with the ADR-0024 remediation message. Parallel test with one transient failure followed by recovery; assert the counter resets.
5. **Cost-budget exhaustion** — `--max-dollars 0.01` against a non-zero workload; assert stop condition #12 fires with `dollars_estimate >= max_dollars` recorded.
6. **Resume after mid-iteration kill** — kill the loop process mid-flight; resume; assert (a) stale lockfile reaped, (b) open PR re-attached on matching HEAD or drift-gated on divergence, (c) counters resume from the last history line.

These integrate with SPEC-0017's CI scaffolding by registering as eval cases under `evals/loop/`. The fixture backlog and mock qmd are reusable across tests.

## Migration

None. `--loop` is a new flag on existing skills; absence of the flag preserves pre-existing behavior unchanged. No on-disk artifacts are created by skills running without `--loop`. No CLAUDE.md edits are required; the optional `### Loop Cost Rates` block is purely additive.

The plugin version bump (if any) is a routine minor release because there is no breaking change. v5.0.0 already shipped the qmd hard dependency that condition #11 piggybacks on; this spec lands on top of that baseline.

## Open Questions

These do not block this spec but should be tracked:

1. **Should `--lock=wait` poll the lock or use an OS-level wait primitive?** Polling is simpler and platform-uniform; OS waits (e.g., POSIX advisory locks via `flock`) are more efficient but add a portability surface. V1 implementation should poll at a small fixed interval (e.g., 5s); revisit if telemetry shows wait-mode is common enough to justify the optimization.
2. **Should the rate table support explicit "unknown model" handling?** A future Anthropic model not yet in the built-in table or CLAUDE.md would silently zero-cost. Probably the right answer is to record `"rate_table_source": "unknown-model"` and surface a one-line warning, but the contract is currently "the table is exhaustive"; revisit when a new model lands without a rate.
3. **Should `--max-prs` count *opened* PRs or *touched* PRs in `/sdd:work --loop`?** The spec says touched (deduplicated set). For `/sdd:work` this is effectively "opened" because workers always open new PRs, but a pathological case where the same iteration re-touches a PR (e.g., a foundation PR amended after merge) would consume the budget twice if counted naively. Current pseudocode dedups by PR identifier; revisit if telemetry shows the dedup is missing edge cases.
4. **Should the loop persist a separate "last successful iteration" cursor for `/sdd:work` discovery to avoid re-running the full backlog query every tick?** Currently each tick re-runs discovery (Tier 4 sync per SPEC-0019). For 10+ iteration runs against a large backlog this is non-trivial cost. Probably worth a follow-up optimization once telemetry shows the cost; out of scope for V1.

## More Information

- ADR-0028 — the governing decision record this spec realizes.
- ADR-0030 — the post-PR chain pattern (`/sdd:work` → `/sdd:review` → `/autofix-pr`) realized by this spec's "Post-PR Chain Invocation" and "Chain Outcome Telemetry" requirements.
- ADR-0010 / ADR-0039 / SPEC-0009 — the bounded two-stage PR review pipeline (replacing ADR-0010's single round with `Max Rounds`-capped Stage 1 + Stage 2 plus conditional ripple check) wrapped by `--loop` and the Post-PR Chain.
- ADR-0038 — the Antigravity-native runtime conventions (`schedule`, `run_workflow`, heartbeat/lease locking, and `invoke_subagent` model constraints).
- ADR-0017 / SPEC-0015 — the parallel-agent coordination semantics whose worktree and lockfile interactions this spec respects (in particular, the worktree-preservation rule that is the reason PID liveness is the sole staleness signal).
- ADR-0024 / SPEC-0019 — the qmd hard-dependency contract that condition #11 cites for the remediation message.
- ADR-0026 / SPEC-0019 — the tiered freshness model whose Tier 4 issues sync runs at the start of each iteration.
- ADR-0021 / SPEC-0017 — the eval / CI scaffolding under which this spec's testing strategy is implemented.
