<!-- Governing: ADR-0010 (Parallel PR Review and Response Skill), ADR-0015 (SDD Configuration), ADR-0028 (/loop Autonomous Mode), ADR-0030 (Post-PR Chain Pattern), ADR-0038 (Antigravity-Native Port), ADR-0039 (Two-Stage PR Review Ritual and Bug Catcher), SPEC-0020 REQ "Lockfile Schema and Acquisition", SPEC-0020 REQ "Lockfile Contention Skip", SPEC-0020 REQ "Wall-Clock Budget Stop (Condition #5)", SPEC-0020 REQ "Budget Schema and Persistence", SPEC-0020 REQ "Cost Budget Stop (Condition #12)", SPEC-0020 REQ "Budget Schema — comments_pushed Definition" -->

# Loop Primitives (Antigravity-Native)

This reference defines the **lease-based lockfile** and **`run_workflow` / budget** primitives for `sdd-work --loop` and `sdd-review --loop` in Google Antigravity.

All `.sdd/loop/` paths resolve against `{sdd-root}` — the primary non-bare worktree root, matching `resolve_sdd_root` in `scripts/sdd-telemetry.py` (via `--git-dir` / `--git-common-dir`, using `core.bare` + `git worktree list --porcelain` for bare-repo linked worktrees and `core.worktree` for linked worktrees of git submodules, falling back to `git rev-parse --show-toplevel`) — so linked worktrees share one lockfile, budget, and telemetry history without placing `.sdd/` under `.git/modules/…` or bare git directories. Both lock and budget files are written **atomically** (write temp + `fsync` + `os.replace` / `rename` in the same directory).

The `{skill}` placeholder is `work` for `sdd-work --loop` and `review` for `sdd-review --loop`.

## When to Prefer `/goal`, `/schedule`, or `run_workflow`

Choose the native Antigravity execution primitive that matches the task:

| Mechanism | Best For | Budget / Lifecycle |
|-----------|----------|--------------------|
| **`/goal`** | Single-session thorough execution until done (no cross-session ticks) | Runs in one session without lockfiles or cron ticks |
| **`/schedule` (`automation` skill)** | Cross-session recurring PR watching or backlog polling | Pairs ticks with `.sdd/loop/{skill}.lock` lease locking and `scripts/sdd-telemetry.py` |
| **`run_workflow`** | Bounded multi-iteration or multi-item fan-out inside Python | Native hard caps via `await with_budget(fn, max_tokens=..., max_agents=..., max_seconds=...)` and exact `tokens_used(scope)` introspection |

## Lockfile (Lease + Heartbeat)

Because Antigravity executes each shell call in a fresh subshell (`$$` exits immediately), ephemeral OS PID checks falsely report live runs as dead. `agy-sdd` uses **heartbeat/lease timestamps** as the sole staleness signal.

### Path

`{sdd-root}/.sdd/loop/{skill}.lock`

### Schema

| Field | Type | Notes |
|-------|------|-------|
| `owner_id` | string | Unique session/run/conversation identifier holding the lease |
| `iteration` | int | Iteration number (1-based) of the holder |
| `started_at` | string | ISO 8601 UTC timestamp when the lease was acquired |
| `heartbeat_at` | string | ISO 8601 UTC timestamp of the holder's most recent heartbeat |
| `lease_expires_at` | string | ISO 8601 UTC expiration timestamp (default: `heartbeat_at + 30 minutes`, configurable via `--lease-minutes N`) |
| `skill` | string | `"work"` or `"review"` |

Example:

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

Readers MUST tolerate unknown extra fields.

### Atomic acquisition & heartbeat renewal

1. Create `{sdd-root}/.sdd/loop/` if absent.
2. Serialize JSON with trailing newline to `{skill}.lock.tmp` in the same directory.
3. `fsync` the temp file and atomically rename (`rename(2)` / `os.replace`) onto `{skill}.lock`.
4. Because a single blocked agent step cannot heartbeat mid-call, renew `heartbeat_at` and extend `lease_expires_at` atomically **immediately before entering** each blocking step (builds, subagent fan-out, PR review rounds) and **immediately after it returns**. Size `--lease-minutes` (default `30`) longer than the longest expected single blocking step; inside `run_workflow`, renew between stages.

### Graceful exit

On any graceful exit (stop condition, interrupt drain, or error after emitting the final report), call `release_lock(skill, owner_id)` **after** the final report and telemetry line are written: read `{skill}.lock` first and unlink **only** when `lock.owner_id == owner_id`. If the lease had already expired and another run acquired the lock, emit a one-line warning and do **not** delete the new owner's lock. If the session crashes before unlink, the next tick reaps the lock automatically once `now_utc > lease_expires_at`.

### Lease-expiry check (sole staleness signal)

When a lockfile exists, evaluate staleness strictly by timestamp comparison:

- `now_utc > lease_expires_at` → **EXPIRED** (stale; safe to reap and acquire)
- `now_utc <= lease_expires_at` → **ACTIVE** (held by another run)
- Unparseable `lease_expires_at` → **AMBIGUOUS** (treat as **ACTIVE** and emit a one-line warning)

Worktree presence and subagent state MUST NOT be consulted as staleness signals.

### Acquisition flow (`--lock={skip|wait|force}`)

- **No lockfile** → write lease atomically, return `PROCEED`.
- **Lease EXPIRED** → unlink, log `"Reaped expired lease for {owner_id} (expired {lease_expires_at})"`, write new lease atomically, return `PROCEED`.
- **Lease ACTIVE / AMBIGUOUS**:
  - `--lock=skip` (default): emit `"Previous iteration {iteration} still active (owner {owner_id}, lease until {lease_expires_at}) — skipping this tick"`, append a `skipped_lock` telemetry line via `scripts/sdd-telemetry.py`, do NOT increment `iterations_used`.
  - `--lock=wait`: poll until lease expires or unlinks, bounded by `max_minutes`.
  - `--lock=force`: fire the **Force-Unlock** gate; only on `yes` unlink and acquire a fresh lease.

## Budget & Cost Enforcement

### Primary Path: `run_workflow` Native Budgets

For bounded multi-iteration or parallel fan-out runs, wrap work inside Antigravity's `run_workflow`:

```python
async def run(scope):
    # Dispatch independent stories / PRs via parallel(...) or pipeline(...)
    return tokens_used(scope)

try:
    used = await with_budget(run, max_tokens=200_000, max_agents=4, max_seconds=3600)
except BudgetExceeded as e:
    log("stopped by budget:", e)
```

`run_workflow` enforces `max_tokens`, `max_agents`, and `max_seconds` natively at the runtime layer via the awaited `with_budget(awaitable, max_tokens=None, max_agents=None, max_seconds=None, *, timeout=None)` coroutine, and exposes exact `tokens_used(scope)` counts for `history.jsonl` telemetry (returning a dict with keys `"input_tokens"`, `"output_tokens"`, `"cache_read_tokens"`, and `"total_tokens"`, where `"total_tokens"` includes `"cache_read_tokens"`).

### Standalone `/schedule` Ticks (Outside `run_workflow`)

Normal single-turn and `/schedule` sessions cannot reliably introspect exact Antigravity subagent token counts. Enforce `max_iterations`, `max_prs`, and `max_minutes` directly from `{sdd-root}/.sdd/loop/{skill}.budget.json` (anchored at `started_at`), and record `tokens_in_this_iter`, `tokens_out_this_iter`, and `dollars_this_iter` as JSON **`null`** (never fake `0`) when neither `run_workflow` `tokens_used()` nor `claude -p` JSON spend is available.

### Dual Cost Sourcing & `rate_table_source`

`dollars_estimate` accumulates spend from two verified sources:

1. **Antigravity subagent / `run_workflow` cost**: `Σ(tokens_in × rate_in + tokens_out × rate_out)` ONLY when exact token counts are available AND the active project memory file (`AGENTS.md` / `GEMINI.md` / `CLAUDE.md`) explicitly defines a `#### Loop Cost Rates` table under `### SDD Configuration`:

```markdown
#### Loop Cost Rates
| Model | Input ($/Mtok) | Output ($/Mtok) |
|-------|----------------|------------------|
| your-model-id | 0.00 | 0.00 |
```

2. **`claude -p --output-format json` spend (`claude-cli-json`)**: Parse `total_cost_usd` directly from the headless Stage 2 Claude Code JSON result envelope (or `usage.input_tokens` / `usage.output_tokens` × `#### Loop Cost Rates` when `total_cost_usd` is absent) and add it to `dollars_estimate`.

The plugin does **not** ship hardcoded vendor dollar tables that silently rot to `$0.00`. Record the active source in `budget.json` `rate_table_source`:

| Value | Meaning |
|-------|---------|
| `"{memory-file} SDD config"` | Exact `run_workflow` token counts × `#### Loop Cost Rates` only |
| `"claude-cli-json"` | Headless `claude -p` JSON `total_cost_usd` only |
| `"{memory-file} SDD config + claude-cli-json"` | Both sources active |
| `"none"` | Neither source available (`dollars_estimate` remains `null`) |

Outside `run_workflow`, when `claude -p` reports `total_cost_usd`, `dollars_estimate` records at least the cumulative `claude -p` USD spend while uninstrumented Antigravity subagent `tokens_in` / `tokens_out` remain JSON `null`. When neither source is available, record `tokens_in`, `tokens_out`, and `dollars_estimate` as JSON **`null`** (never fake `0`) and keep Condition #12 inactive.

### Single-Writer Ownership & Per-Run Share Reservation

Under any active `--loop` budget (standalone `sdd-review --loop` and `sdd-work --loop`'s Post-PR Chain):

- **Single-writer top-level lead**: Only the top-level loop lead (`sdd-work` lead for `work.{lock,budget.json,history.jsonl}`; standalone `sdd-review --loop` lead for `review.{lock,budget.json,history.jsonl}`) MAY write `budget.json`, append `history.jsonl`, or acquire/renew/release `.sdd/loop/*.lock`. Workers, reviewers, responders, and nested Post-PR Chain `sdd-review` invocations MUST return structured cost, counter, and telemetry deltas and MUST NOT write `budget.json` or release `.sdd/loop/*.lock`.
- **Wall-clock & dollar checks before every round**: Re-evaluate `minutes_elapsed >= max_minutes` (Condition #5) and `dollars_estimate >= max_dollars` (Condition #12, when `max_dollars > 0` and `dollars_estimate != null`) on tick entry AND immediately before launching each Stage 1 or Stage 2 review round.
- **Per-run share reservation**: Activates whenever `max_dollars > 0` and either `dollars_estimate != null` OR a cost-reporting backend (`claude -p` or `run_workflow` with `#### Loop Cost Rates`) is being dispatched. The top-level lead initializes in-memory `spent_dollars = dollars_estimate if dollars_estimate is not None else 0.0` (keeping persisted `budget.json` `dollars_estimate: null` until actual spend is recorded) and tracks `in_flight_reserved_dollars`:
  - `available_dollars = max(0.0, max_dollars - spent_dollars - in_flight_reserved_dollars)` (maintaining `spent_dollars + sum(in_flight_reserved_dollars) <= max_dollars`).
  - Before launching `launching_pairs` (or `launching_chains`) idle slots concurrently receiving a new share in that dispatch (since `in_flight_reserved_dollars` already deducts running siblings), reserve `reserved_share_usd = available_dollars / launching_pairs` per run and initialize cumulative `chain_spent_usd = 0.0`.
  - Add each round's `claude -p` `total_cost_usd` (or `usage` × `#### Loop Cost Rates`, or conservative `effective_round_cost_usd = round_budget_usd` with `cost_estimated_from_max_budget: true` when `--max-budget-usd` was passed and no cost envelope was emitted on timeout/post-launch crash, excluding pre-exec `claude-cli-absent` at `$0`) plus any tracked `run_workflow` subagent spend in that pipeline to `chain_spent_usd`.
  - When `max_dollars == 0` and `effective_max_round_usd > 0`, skip share reservation and still pass `--max-budget-usd <effective_max_round_usd>` (`round_budget_usd = effective_max_round_usd`, omitting `--max-budget-usd` only when both `max_dollars == 0` and `effective_max_round_usd == 0`), conservatively charging `round_budget_usd` on no-envelope timeout/post-launch crash (excluding `claude-cli-absent` at `$0`).
  - When `max_dollars > 0`, before **every** Stage 1 or Stage 2 round, compute `remaining_share_usd = reserved_share_usd - chain_spent_usd` and `round_budget_usd = min(effective_max_round_usd, remaining_share_usd)` (when `effective_max_round_usd > 0` [default `Review > Bug Catcher Max Round USD = 5.00`, `--max-round-usd X`], else `remaining_share_usd`):
    - Before a **`claude -p` round** — or an **in-harness** (`flash` / `Gemini Carbon (High)` / `inherit`) round **when `#### Loop Cost Rates` is configured** — if `remaining_share_usd <= 0` or `(dollars_estimate is not None and dollars_estimate >= max_dollars)`, do **NOT** launch the round: halt immediately and return `review_outcome: "interrupted"` (with `chain_spent_usd` and counter deltas).
    - When `#### Loop Cost Rates` is **NOT** configured, `$0`-rate in-harness rounds (including `Bug Catcher Fallback: always` Carbon fallback at `current_head_sha != carbon_clean_sha` and post-Stage-2 `flash` ripple checks) remain eligible whenever `(max_dollars == 0 or dollars_estimate is None or dollars_estimate < max_dollars)` and `minutes_elapsed < max_minutes`.
    - Pass `--max-budget-usd <round_budget_usd>` to `claude -p` so a single timeout never consumes the entire `reserved_share_usd` and cumulative spend across all rounds of that chain/pipeline cannot exceed `reserved_share_usd`.
  - Immediately as each run completes, unconditionally release `in_flight_reserved_dollars -= reserved_share_usd` and update `spent_dollars += chain_spent_usd` (so any timed-out/crashed invocation's conservatively charged, non-reclaimed `round_budget_usd` remains accounted for once via `spent_dollars += chain_spent_usd` without leaking inside `in_flight_reserved_dollars`), but update persisted `dollars_estimate` (and promote `rate_table_source` away from `"none"`) **only** when a verified cost source reported or charged spend on that run (or `rate_table_source != "none"` already), keeping `dollars_estimate: null` while `rate_table_source == "none"` and no cost source ran.

### Handling `error_max_budget_usd` and Mid-Pipeline Interrupts

- If `claude -p --output-format json` returns `subtype == "error_max_budget_usd"` (and SPEC-0009's post-run SHA/status integrity check passed; integrity failures always take precedence as `"needs-human"` while still returning reported `total_cost_usd` or conservative `round_budget_usd`):
  - **Share/loop budget exhausted (`max_dollars > 0 and round_budget_usd == remaining_share_usd`)**: Return cumulative `chain_spent_usd` / `total_cost_usd` and `review_outcome: "interrupted"` to the top-level lead. MUST NOT classify as a runtime CLI failure, MUST NOT fall back to `Gemini Carbon (High)` (even under `Bug Catcher Fallback: always`), MUST NOT prompt to retry, and nested `sdd-review` MUST NOT write `work.budget.json` or release `work.lock`.
  - **Per-round cap hit (`max_dollars == 0 or round_budget_usd < remaining_share_usd`)**: Record `total_cost_usd` against `chain_spent_usd` and `dollars_estimate`. MUST NOT return `"interrupted"` or fire Condition #12 `cost_budget` while `max_dollars == 0 or dollars_estimate is None or dollars_estimate < max_dollars`. Follow `Bug Catcher Fallback` (`ask-on-error` interactive prompts Carbon fallback, retry with higher `--max-round-usd`, or hold; `ask-on-error` `--loop` holds **only that PR** with `bug-catcher-runtime-error` `answer: "hold"`; `always` falls back to Carbon with `fallback_reason: "claude-round-budget-exceeded"`; `never` returns `review_outcome: "errored"`).
- **Mid-pipeline wall-clock breach (`minutes_elapsed >= max_minutes`)**: Halt before launching the next Stage 1 or Stage 2 round and return `review_outcome: "interrupted"` with cost/counter deltas (without writing `work.budget.json` or releasing `work.lock` when nested).
- **Global breach or unshared cap**: When global `(max_dollars > 0 and dollars_estimate is not None and dollars_estimate >= max_dollars)`, `minutes_elapsed >= max_minutes`, or an **unshared** run (`reserved_share_usd == max_dollars - spent_dollars_at_launch`, zero sibling `in_flight_reserved_dollars` — including an unshared solo retry) hit share-exhausted `error_max_budget_usd` / `remaining_share_usd <= 0`, the top-level lead stops new dispatches, drains all in-flight siblings, records `stop_conditions_fired` (`["cost_budget"]` or `["wall_clock_budget"]`), emits the final report, and releases its lockfile.
- **Partial-slice breach**: If a **partial-slice** run (`reserved_share_usd < max_dollars - spent_dollars_at_launch` due to concurrent sibling reservation) hit only its partial slice and unspent budget remains after siblings settle (`(dollars_estimate is None or dollars_estimate < max_dollars)` and `minutes_elapsed < max_minutes`; never on a `"needs-human"` integrity hold), the top-level lead MAY run one solo retry with `--max-budget-usd min(effective_max_round_usd, max_dollars - spent_dollars)` (when `effective_max_round_usd > 0`, else `max_dollars - spent_dollars`) or leave the PR `"interrupted"` for next-tick drain. (If that unshared solo retry itself hits share-exhausted `error_max_budget_usd`, `cost_budget` fires.)

### Budget schema (`{sdd-root}/.sdd/loop/{skill}.budget.json`)

| Field | Type | Notes |
|-------|------|-------|
| `skill` | string | `"work"` or `"review"` |
| `started_at` | string | ISO 8601 UTC anchor for `max_minutes` (persists across `--resume`) |
| `max_iterations`, `max_prs`, `max_minutes`, `max_dollars` | int/number | Locked on first write so `--resume` cannot silently widen ceilings |
| `iterations_used` | int | Completed ticks (never incremented on `skipped_lock`) |
| `prs_touched` | string[] | Deduplicated set (e.g., `["#14", "#15"]`) |
| `minutes_elapsed` | number | Wall-clock elapsed since `started_at` |
| `tokens_in`, `tokens_out` | int \| null | Exact from `run_workflow` `tokens_used()`, else `null` |
| `dollars_estimate` | number \| null | Computed from `#### Loop Cost Rates` and/or `claude -p` JSON `total_cost_usd`, else `null` |
| `comments_pushed` | int | Top-level + reply comments pushed (`sdd-review`) |
| `merges_attempted` | int | Merge calls attempted (`sdd-review`) |
| `agents_dispatched` | int | Subagents spawned across the run |
| `qmd_failures_consecutive` | int | Resets to `0` on any successful iteration; trips #11 at `2` |
| `rate_table_source` | string | `"{memory-file} SDD config"`, `"claude-cli-json"`, `"{memory-file} SDD config + claude-cli-json"`, or `"none"` |

### First-write rule & `--resume`

On first write, record all active ceilings (`max_iterations`, `max_prs`, `max_minutes`, `max_dollars`), `started_at`, and `rate_table_source`. On `--resume`, scope counter restoration to **active-run loop records** (`mode != "single-shot"`, carrying `iteration` and `budget_snapshot`) in `{skill}.history.jsonl`: when `{skill}.budget.json` exists with `started_at`, require `record.started_at >= budget.started_at` as a **hard lower bound** (slicing from the latest fresh `iteration == 1` reset boundary within that range if needed, and preserving `budget.json`'s initialized zero counters at `iteration = 1` when zero records satisfy `record.started_at >= budget.started_at`); use `"since the latest fresh iteration == 1 boundary"` alone **only** when `{skill}.budget.json` is absent. Keep the budget file's recorded ceilings authoritative.

## Implementation Checklist

- `acquire_lock(skill, mode, max_minutes, lease_minutes=30) -> {PROCEED, SKIP_TICK, HALT, WALL_CLOCK_BUDGET_EXHAUSTED}`
- `renew_lease(skill, owner_id, lease_minutes=30)` — atomic heartbeat renewal immediately before and after blocking steps (or between `run_workflow` stages)
- `release_lock(skill, owner_id)` — owner-checked unlink after final report & telemetry (warns and leaves the lock alone if `lock.owner_id != owner_id`)
- `check_lease_expiry(lock) -> {ACTIVE, EXPIRED, AMBIGUOUS}`
- `read_budget(path)` / `write_budget_atomic(path, budget)` / `init_budget(path, ceilings, started_at)` — called **only** by the top-level loop lead
- `reserve_dollar_shares(budget, in_flight_reserved_dollars, launching_pairs) -> reserved_share_usd` / `reclaim_dollar_share(reserved_share_usd, chain_spent_usd)` — disjoint per-run share reservation and immediate settlement (keeping `dollars_estimate: null` while `rate_table_source == "none"` and no cost source ran)
- `remaining_share_usd(reserved_share_usd, chain_spent_usd) -> float` / `round_budget_usd(effective_max_round_usd, remaining_share_usd) -> float` — checked before every Stage 1 and Stage 2 round when `max_dollars > 0`; halts returning `review_outcome: "interrupted"` when `<= 0` for `claude -p` or rated in-harness rounds (`$0`-rate unconfigured in-harness rounds remain eligible while `(max_dollars == 0 or dollars_estimate is None or dollars_estimate < max_dollars)` and `minutes_elapsed < max_minutes`)
- `record_claude_cli_cost(envelope, rate_table, round_budget_usd=None) -> float | None` — parses `total_cost_usd` (or `usage` × `#### Loop Cost Rates`, or conservative non-reclaimed `round_budget_usd` flagged `cost_estimated_from_max_budget: true` on no-envelope timeout/crash); splits share-exhausted (`max_dollars > 0 and round_budget_usd == remaining_share_usd` → `"interrupted"`) vs per-round-cap (`max_dollars == 0 or round_budget_usd < remaining_share_usd` → `Bug Catcher Fallback`) `error_max_budget_usd`
- `dedup_pr(budget, pr_id)` / `record_comment_pushed(budget)` / `record_merge_attempt(budget)`
- `evaluate_cost_stop(budget) -> bool` — active only when `dollars_estimate != null`, `max_dollars > 0`, and `dollars_estimate >= max_dollars` (also triggers on an unshared run hitting share-exhausted `error_max_budget_usd` / `remaining_share_usd <= 0`; NOT on per-round cap hits while `max_dollars == 0 or dollars_estimate is None or dollars_estimate < max_dollars`)
- Telemetry writer/validator: `python3 {plugin-root}/scripts/sdd-telemetry.py`
