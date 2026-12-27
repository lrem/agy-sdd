<!-- Governing: ADR-0028 (/loop Autonomous Mode), ADR-0038 (Antigravity-Native Port), SPEC-0020 REQ "Lockfile Schema and Acquisition", SPEC-0020 REQ "Lockfile Contention Skip", SPEC-0020 REQ "Budget Schema and Persistence", SPEC-0020 REQ "Cost Budget Stop", SPEC-0020 REQ "Budget Schema — comments_pushed Definition" -->

# Loop Primitives (Antigravity-Native)

This reference defines the **lease-based lockfile** and **`run_workflow` / budget** primitives for `sdd-work --loop` and `sdd-review --loop` in Google Antigravity.

All `.sdd/loop/` paths resolve against `{sdd-root}` — the primary worktree root (via `--git-dir` / `--git-common-dir`, using `core.worktree` for linked worktrees of git submodules and falling back to `git rev-parse --show-toplevel`) — so linked worktrees share one lockfile, budget, and telemetry history without placing `.sdd/` under `.git/modules/…`. Both lock and budget files are written **atomically** (write temp + `fsync` + `os.replace` / `rename` in the same directory).

The `{skill}` placeholder is `work` for `sdd-work --loop` and `review` for `sdd-review --loop`.

## When to Prefer `/goal`, `/schedule`, or `run_workflow`

Choose the native Antigravity execution primitive that matches the task:

| Mechanism | Best For | Budget / Lifecycle |
|-----------|----------|--------------------|
| **`/goal`** | Single-session thorough execution until done (no cross-session ticks) | Runs in one session without lockfiles or cron ticks |
| **`/schedule` (`automation` skill)** | Cross-session recurring PR watching or backlog polling | Pairs ticks with `.sdd/loop/{skill}.lock` lease locking and `scripts/sdd-telemetry.py` |
| **`run_workflow`** | Bounded multi-iteration or multi-item fan-out inside Python | Native hard caps via `with_budget(max_tokens=..., max_agents=..., max_seconds=...)` and exact `tokens_used()` introspection |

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
with with_budget(max_tokens=200_000, max_agents=4, max_seconds=3600):
    # Dispatch independent stories / PRs via parallel(...) or pipeline(...)
    used = tokens_used()
```

`run_workflow` enforces `max_tokens`, `max_agents`, and `max_seconds` natively at the runtime layer and exposes exact `tokens_used()` counts for `history.jsonl` telemetry.

### Standalone `/schedule` Ticks (Outside `run_workflow`)

Normal single-turn and `/schedule` sessions cannot reliably introspect exact token counts. Therefore:

- Enforce `max_iterations`, `max_prs`, and `max_minutes` directly from `{sdd-root}/.sdd/loop/{skill}.budget.json` (anchored at `started_at`).
- Record `tokens_in_this_iter`, `tokens_out_this_iter`, and `dollars_this_iter` as JSON **`null`** (never fake `0`) when exact counts are unavailable outside `run_workflow`.
- **Condition #12 (`--max-dollars N`)** activates only when token counts are available (e.g., via `run_workflow` `tokens_used()`) **and** the project explicitly defines a `#### Loop Cost Rates` table in its active memory file (`AGENTS.md` / `GEMINI.md` / `CLAUDE.md`) under `### SDD Configuration`:

```markdown
#### Loop Cost Rates
| Model | Input ($/Mtok) | Output ($/Mtok) |
|-------|----------------|------------------|
| your-model-id | 0.00 | 0.00 |
```

When `#### Loop Cost Rates` is absent, set `rate_table_source = "none"` and leave `dollars_estimate` as `null` — the plugin does **not** ship hardcoded vendor dollar tables that silently rot to `$0.00`.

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
| `dollars_estimate` | number \| null | Computed from `#### Loop Cost Rates` when configured, else `null` |
| `comments_pushed` | int | Top-level + reply comments pushed (`sdd-review`) |
| `merges_attempted` | int | Merge calls attempted (`sdd-review`) |
| `agents_dispatched` | int | Subagents spawned across the run |
| `qmd_failures_consecutive` | int | Resets to `0` on any successful iteration; trips #11 at `2` |
| `rate_table_source` | string | `"{memory-file} SDD config"` or `"none"` |

### First-write rule & `--resume`

On first write, record all active ceilings (`max_iterations`, `max_prs`, `max_minutes`, `max_dollars`), `started_at`, and `rate_table_source`. On `--resume`, restore counters from the most recent `{skill}.history.jsonl` line while keeping the budget file's recorded ceilings authoritative.

## Implementation Checklist

- `acquire_lock(skill, mode, max_minutes, lease_minutes=30) -> {PROCEED, SKIP_TICK, HALT, WALL_CLOCK_BUDGET_EXHAUSTED}`
- `renew_lease(skill, owner_id, lease_minutes=30)` — atomic heartbeat renewal immediately before and after blocking steps (or between `run_workflow` stages)
- `release_lock(skill, owner_id)` — owner-checked unlink after final report & telemetry (warns and leaves the lock alone if `lock.owner_id != owner_id`)
- `check_lease_expiry(lock) -> {ACTIVE, EXPIRED, AMBIGUOUS}`
- `read_budget(path)` / `write_budget_atomic(path, budget)` / `init_budget(path, ceilings, started_at)`
- `dedup_pr(budget, pr_id)` / `record_comment_pushed(budget)` / `record_merge_attempt(budget)`
- `evaluate_cost_stop(budget) -> bool` — active only when `dollars_estimate != null`, `max_dollars > 0`, and `dollars_estimate >= max_dollars`
- Telemetry writer/validator: `python3 {plugin-root}/scripts/sdd-telemetry.py`
