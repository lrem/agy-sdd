<!-- Governing: ADR-0010 (Parallel PR Review and Response Skill), ADR-0015 (SDD Configuration), ADR-0028 (/loop Autonomous Mode), ADR-0030 (Post-PR Chain Pattern), ADR-0038 (Antigravity-Native Port), ADR-0039 (Two-Stage PR Review Ritual and Bug Catcher), SPEC-0020 REQ "Telemetry Schema", SPEC-0020 REQ "Resume Contract", SPEC-0020 REQ "Resume Contract Reconciliation", SPEC-0020 REQ "Chain Outcome Telemetry" -->

# Loop Telemetry and Resume Contract

This reference defines the **per-iteration telemetry record** (`{sdd-root}/.sdd/loop/{skill}.history.jsonl`, where `{sdd-root}` is resolved via `resolve_sdd_root` in `scripts/sdd-telemetry.py` — the primary non-bare worktree root, using `core.bare` + `git worktree list --porcelain` for bare-repo linked worktrees and `core.worktree` for linked worktrees of git submodules, falling back to `git rev-parse --show-toplevel`), the **stdout status block** every iteration emits, and the **`--resume` reconciliation contract**. Use the bundled stdlib helper `python3 {plugin-root}/scripts/sdd-telemetry.py` (`append` / `validate`) rather than improvising inline JSON scripts. It complements `references/loop-primitives.md` (lease lockfile + `run_workflow` budget).

This is the implementation contract for SPEC-0020 story #140 and feeds the wiring stories #144, #145, and #148.

The `{skill}` placeholder is `work` for `sdd-work --loop` and `review` for `sdd-review --loop`.

## Status Block (stdout)

Every iteration MUST emit a stdout status block before returning. **Including iterations skipped due to lock contention** (per SPEC-0020 REQ "Telemetry Schema" — "Status block is always emitted") — the user sampling the session needs to see the outcome of every tick.

The canonical layout (per ADR-0028 design; the wrapped skill MAY add lines but MUST NOT remove these):

```
## Loop Iteration {N}/{max} — sdd-{skill} --loop

Started: {iso-8601-utc}
Backlog: {unblocked} unblocked, {blocked} blocked, {in-progress} in-progress     # sdd-work only
Iteration plan: {short summary of what will be attempted}                         # sdd-work only
Tracked PR: #{N} ({state}, head_sha {short})                                      # sdd-review --pr only

Budget remaining: {iters_left} iterations, {prs_left} PRs, {minutes_left} minutes, {dollars_left_or_na}
Stop conditions evaluated: {list or "none triggered"}
Concurrency: {lock-state-summary}

Outcome: {summary}

Next tick: scheduled via schedule tool                                            # or "Loop ended" on halt
```

For a **skipped** tick (lockfile held), the block MUST include the spec-quoted skip note in the `Outcome` line:

```
Outcome: Previous iteration {N-1} still active (owner {owner_id}, lease until {lease_expires_at}) — skipping this tick
```

The status block is informational; durable state lives in `history.jsonl`.

## history.jsonl Schema

### Path

`{sdd-root}/.sdd/loop/{skill}.history.jsonl` (append-only; written and validated via `scripts/sdd-telemetry.py`)

### Per-line schema

Each line is a complete JSON object representing one iteration. Required fields (per SPEC-0020 REQ "Telemetry Schema"):

| Field | Type | Notes |
|-------|------|-------|
| `iteration` | int | Iteration number, 1-based |
| `skill` | string | `"work"` or `"review"` |
| `started_at` | string (ISO 8601 UTC) | When the iteration entered |
| `ended_at` | string (ISO 8601 UTC) | When the iteration exited (including skipped ticks) |
| `outcome` | string | One of `"ok"`, `"halted"`, `"skipped_lock"`, `"errored"` |
| `prs_touched_this_iter` | string[] | PR identifiers (e.g., `"#142"`) touched in this iteration only |
| `agents_dispatched_this_iter` | int | Worker / reviewer / responder `invoke_subagent` spawns this iteration |
| `tokens_in_this_iter` | int \| null | Exact input tokens from `run_workflow` `tokens_used()`, or `null` when unavailable (never fake `0`) |
| `tokens_out_this_iter` | int \| null | Exact output tokens from `run_workflow` `tokens_used()`, or `null` when unavailable (never fake `0`) |
| `dollars_this_iter` | number \| null | Cost accumulated from `#### Loop Cost Rates` × known tokens and/or headless `claude -p --output-format json` (`claude-cli-json`) `total_cost_usd` spend (even when `#### Loop Cost Rates` is absent and `tokens_in_this_iter` / `tokens_out_this_iter` remain `null`), else `null` |
| `budget_snapshot` | object | Mirror of `budget.json` after this iteration's writes |
| `tracked_prs` | object[] | Typed PR-state input for resume (see below) |
| `active_worktrees` | object[] | Typed worktree-state input for resume (see below) |
| `gates` | object[] | Every `ask_question` invocation in this iteration, verbatim |
| `stop_conditions_fired` | string[] | Stop conditions that triggered this iteration (empty if iteration completed normally) |

Compliant `--loop` writers MUST emit all fields in the table above. To stay compatible with minimal and historical records, `scripts/sdd-telemetry.py` requires the core loop keys (`started_at`, `ended_at`, `skill`, `outcome`, `iteration`, `gates`, `stop_conditions_fired`, `tracked_prs`, `active_worktrees`) and strictly type-checks `prs_touched_this_iter`, `agents_dispatched_this_iter`, `tokens_*`, `dollars_this_iter`, `budget_snapshot`, and chain fields whenever present.

#### Optional post-PR-chain fields (per SPEC-0020 REQ "Chain Outcome Telemetry")

These are emitted by `sdd-work --loop` per ADR-0030. They are part of the `history.jsonl` schema but their presence depends on whether the chain ran:

| Field | Type | Presence rule |
|-------|------|---------------|
| `chain_invoked` | bool | Present on `sdd-work` lines that opened or drained a PR (`true` unless `--no-chain` or `--dry-run` skipped the chain; omitted on `skipped_lock` or ticks where no PR entered Post-PR Chain evaluation) |
| `review_outcome` | string | Present only when `chain_invoked == true`. One of `"approve"`, `"changes-requested"`, `"needs-human"`, `"blocked-ci"`, `"interrupted"`, `"errored"`. On single-PR lines (`len(tracked_prs) == 1`), MUST match `tracked_prs[0].review_outcome` (when present). On multi-PR lines (`len(tracked_prs) > 1`), MUST equal the worst `review_outcome` among entries **processed this tick** (those carrying `respond_invoked`; carried-forward entries omit it): `"errored"` > `"interrupted"` > `"needs-human"` > `"blocked-ci"` > `"changes-requested"` > `"approve"` |
| `respond_invoked` | bool | Present only when `chain_invoked == true`. On single-PR lines (or empty / pre-ADR-0039 legacy-bare lines), MUST be `false` when `review_outcome` is `"errored"`, `"needs-human"`, or `"interrupted"`, and MUST match `tracked_prs[0].respond_invoked` (when present). On ADR-0039 multi-PR lines, MUST be `true` exactly when at least one processed entry has `respond_invoked == true` |
| `respond_invocation_status` | string | Required whenever `chain_invoked == true` and (`review_outcome != "errored"` or `respond_invoked == true`). One of `"accepted"`, `"completed"`, `"skipped"`, `"unavailable"`, `"errored"`. Omitted when `review_outcome == "errored"` and `respond_invoked == false`. On single-PR lines, MUST be `"skipped"` when `review_outcome` is `"needs-human"` or `"interrupted"`, and match `tracked_prs[0].respond_invocation_status` (when `respond_invoked` is present). On multi-PR lines, when `respond_invoked == false` it MUST be `"skipped"` (or omitted if `review_outcome == "errored"`); when `respond_invoked == true` it MUST equal the worst non-`"skipped"` status among responded entries (`"errored"` > `"unavailable"` > `"accepted"` > `"completed"`) |

When `--no-chain` is set, the line MUST record `chain_invoked: false` and MUST OMIT top-level `review_outcome`, `respond_invoked`, and `respond_invocation_status` (per SPEC-0020 REQ "Chain Outcome Telemetry"). Carried-forward `tracked_prs[]` entries from prior ticks may still retain all six ADR-0039 per-PR fields (all-or-none per entry). Deprecated `autofix_*` aliases are rejected by `scripts/sdd-telemetry.py`.

Note: `review_outcome`, `respond_invoked`, and `respond_invocation_status` record the **final** `sdd-review` invocation on a PR in that tick and whether `sdd-respond` ran **after** it (an initial `blocked-ci` CI-fix pass sets `review_outcome: "blocked-ci"`, `respond_invoked: true` only when CI stays red/pending and no re-review runs; once CI turns green and `sdd-review` runs on the fixed SHA, the fields reflect that re-review's outcome and post-re-review respond status).

### `gates[]` schema

Every `ask_question` invocation in the iteration MUST be captured **verbatim**:

```json
{
  "name": "ambiguous-criteria",
  "question": "Issue #149 has ambiguous criteria. Skip, escalate, or proceed with my best interpretation?",
  "answer": "escalate",
  "at": "2026-05-09T14:54:13Z"
}
```

| Field | Type | Notes |
|-------|------|-------|
| `name` | string | One of: `backlog-drift`, `ambiguous-criteria`, `budget-escalation`, `post-feedback-merge`, `force-unlock`, `repeated-failure`, `resume-divergence`, `max-rounds-reached`, `bug-catcher-runtime-error`. Stable identifier across iterations. |
| `question` | string | The exact prompt text shown to the user, with all interpolations resolved |
| `answer` | string | The user's option choice or free-text response (e.g., `"continue"`, `"raise"`, `"hold"`, `"stop"`, `"42"`). Per-PR hold-only gates (`max-rounds-reached`, `bug-catcher-runtime-error`) MUST use `"hold"` — never `"stop"` (`scripts/sdd-telemetry.py` rejects `"stop"` on those two gates). `max-rounds-reached` covers Stage 1, Stage 2, and post-Stage-2 ripple pass/re-entry cap holds. |
| `at` | string (ISO 8601 UTC) | When the gate was answered |

The `gates[]` array is the **most important debug surface** for "why did the loop stop?". A post-mortem can reconstruct exactly which gates fired and what the user answered. `answer: "hold"` holds **only that PR** without triggering Condition #10 or halting subsequent loop ticks; only `answer: "stop"` halts the loop.

### `tracked_prs[]` schema

One entry per PR the iteration interacted with. These are the **typed inputs for the resume contract** — the recorded fields are authoritative; resume MUST NOT use external probing in their place.

```json
{
  "number": 142,
  "branch": "feature/123-foo",
  "head_sha_at_iteration_start": "abc1234",
  "head_sha_at_iteration_end": "def5678",
  "state_at_end": "open",
  "review_outcome": "approve",
  "ritual_rounds": 1,
  "bug_catcher_rounds": 1,
  "bug_catcher_backend": "claude-code-opus-high",
  "fallback_reason": null,
  "post_stage2_ripple_checked": false
}
```

| Field | Type | Notes |
|-------|------|-------|
| `number` | int | PR number (`>= 1`) |
| `branch` | string | Head branch name (used for `git ls-remote` on resume) |
| `head_sha_at_iteration_start` | string | Full or short SHA observed at iteration entry (for newly opened PRs, the initial PR HEAD SHA captured at creation *before* any Post-PR Chain commits) |
| `head_sha_at_iteration_end` | string | Full or short SHA observed at iteration exit (after any pushes by the loop) |
| `state_at_end` | string | One of `"open"`, `"merged"`, `"closed"` |
| `is_cross_repository` | bool (optional) | Optional; defaults to `false` when omitted. Set `true` for cross-repo fork PRs so `--resume` defers SHA comparison until Step 5 fetch (zero external tracker API probing on resume entry). |

On each `tracked_prs[]` entry, the six ADR-0039 review telemetry fields follow an **all-or-none** rule: either omit all six (for unreviewed `--no-chain` PRs, legacy pre-ADR-0039 deferred PRs, or historical logs) or include all six (for reviewed PRs and carried-forward outcomes, including on `chain_invoked: false` ticks). Partial subsets (`1..5` of 6) fail validation:

| Field | Type | Notes |
|-------|------|-------|
| `review_outcome` | string | One of `"approve"`, `"changes-requested"`, `"needs-human"`, `"blocked-ci"`, `"interrupted"`, `"errored"` |
| `ritual_rounds` | int | Stage 1 SDD Ritual Reviewer rounds executed (`>= 0`) |
| `bug_catcher_rounds` | int | Stage 2 Adversarial Bug Catcher rounds executed (`>= 0`) |
| `bug_catcher_backend` | string | One of `"carbon-then-claude-code"`, `"claude-code-opus-high"`, `"claude-code"`, `"gemini-carbon-high"`, `"inherit"`, `"skipped"` (`"skipped"` whenever `bug_catcher_rounds == 0`, including Stage 1 halts, `blocked-ci`, `claude` absent under `Bug Catcher Fallback: never`, or Round 1 pre-run integrity/budget halts; `"gemini-carbon-high"` for `--backend carbon` with `>= 1` round, any `carbon-then-claude-code` run with `carbon_rounds >= 1, opus_rounds == 0`, or single-phase `claude-code` Round-1 Carbon fallback; `"carbon-then-claude-code"` when `carbon_rounds >= 1` and `opus_rounds >= 1`; `"claude-code-opus-high"` [default Opus High] or `"claude-code"` [non-default model/effort] for single-phase `claude-code` with `opus_rounds >= 1`; `"inherit"` for `--backend inherit` with `>= 1` round) |
| `fallback_reason` | string \| null | Non-empty reason when Stage 2 fell back (e.g., `"claude-cli-absent"`), else `null` |
| `post_stage2_ripple_checked` | bool | `true` if a final cold Stage 1 ripple check ran after Stage 2 pushed commits, else `false` |

Per-PR `respond_invoked` (`bool`) and `respond_invocation_status` are permitted inside `tracked_prs[]` only when `skill == "work"` and `chain_invoked == true` (forbidden on `skill == "review"` and when `chain_invoked` is `false` or absent), follow the same consistency rules against that entry's `review_outcome` (omitted when `"errored"`, `"skipped"` when `"needs-human"`/`"interrupted"`), and require all six ADR-0039 fields above. On lines with more than one tracked PR (`len(tracked_prs) > 1`, `chain_invoked == true`), entries **processed this tick** MUST include `respond_invoked` (at least one processed entry is required unless all entries are legacy pre-ADR-0039 bare entries with zero ADR-0039/respond fields); **carried-forward** entries from earlier ticks MUST omit `respond_invoked` and `respond_invocation_status` so they never relax or override this tick's top-level rollup. On lines with one tracked PR, if `tracked_prs[0]` carries `review_outcome` or `respond_invoked`, the top-level fields MUST match it.

The `head_sha_at_iteration_end` field is also the input for `sdd-review --loop`'s "no new commits since prior iteration" check (per SPEC-0020 REQ "Concurrency Invariants for sdd-review"): SHA equality with the live remote HEAD means no new commits, defer review (unless prior `review_outcome` is `"blocked-ci"` / `"interrupted"`, or a hold label was removed on `"needs-human"` / `"errored"`).

### `active_worktrees[]` schema

One entry per worktree the iteration left on disk (whether successful or **failed**). Failed-issue worktrees MUST be included so the resume contract can report them without scanning the filesystem (per `skills/sdd-work/SKILL.md` Rules: "MUST preserve worktrees for failed issues — never auto-clean failures").

```json
{
  "path": ".sdd/worktrees/feature/123-foo",
  "branch": "feature/123-foo",
  "head_sha": "def5678"
}
```

| Field | Type | Notes |
|-------|------|-------|
| `path` | string | Absolute or repo-relative path to the worktree |
| `branch` | string | The branch checked out in the worktree |
| `head_sha` | string | The worktree branch's HEAD SHA at iteration exit |

### Canonical example

A complete `history.jsonl` line from a successful `sdd-work --loop` iteration that opened one PR and ran the chain:

```json
{
  "iteration": 2,
  "skill": "work",
  "started_at": "2026-05-09T14:50:00Z",
  "ended_at": "2026-05-09T14:58:00Z",
  "outcome": "ok",
  "prs_touched_this_iter": ["#142"],
  "agents_dispatched_this_iter": 1,
  "tokens_in_this_iter": 412300,
  "tokens_out_this_iter": 98417,
  "dollars_this_iter": 3.21,
  "budget_snapshot": {
    "iterations_used": 2,
    "prs_touched": ["#141", "#142"],
    "minutes_elapsed": 18,
    "tokens_in": 1843210,
    "tokens_out": 412057,
    "dollars_estimate": 14.92,
    "comments_pushed": 0,
    "merges_attempted": 0,
    "agents_dispatched": 4,
    "qmd_failures_consecutive": 0,
    "rate_table_source": "AGENTS.md SDD config"
  },
  "tracked_prs": [
    {"number": 142, "branch": "feature/123-foo", "head_sha_at_iteration_start": "abc1234", "head_sha_at_iteration_end": "def5678", "state_at_end": "open", "review_outcome": "approve", "ritual_rounds": 1, "bug_catcher_rounds": 1, "bug_catcher_backend": "claude-code-opus-high", "fallback_reason": null, "post_stage2_ripple_checked": false}
  ],
  "active_worktrees": [
    {"path": ".sdd/worktrees/feature/123-foo", "branch": "feature/123-foo", "head_sha": "def5678"}
  ],
  "chain_invoked": true,
  "review_outcome": "approve",
  "respond_invoked": false,
  "respond_invocation_status": "skipped",
  "gates": [],
  "stop_conditions_fired": []
}
```

This line MUST round-trip through any compliant writer/reader without loss.

### Skipped-tick line

When the lockfile is held and `--lock=skip` returns `SKIP_TICK` (per `references/loop-primitives.md` § Acquisition flow), the iteration MUST still append a history line:

```json
{
  "iteration": 3,
  "skill": "work",
  "started_at": "2026-05-09T15:00:00Z",
  "ended_at": "2026-05-09T15:00:00Z",
  "outcome": "skipped_lock",
  "prs_touched_this_iter": [],
  "agents_dispatched_this_iter": 0,
  "tokens_in_this_iter": null,
  "tokens_out_this_iter": null,
  "dollars_this_iter": null,
  "budget_snapshot": { ... unchanged from previous line ... },
  "tracked_prs": [],
  "active_worktrees": [],
  "gates": [],
  "stop_conditions_fired": []
}
```

Note: `iterations_used` in `budget_snapshot` MUST NOT be incremented for a skipped tick (per SPEC-0020 REQ "Lockfile Contention Skip").

## Sensitive content (treat-as-secret)

Per SPEC-0020 REQ "Telemetry Schema" sensitive-content note, `history.jsonl` is potentially sensitive: `gates[].question` may interpolate user-supplied content (issue bodies, PR titles, branch names) and `gates[].answer` may include free-text user input.

### Storage and transmission

- The file MUST be written under `.sdd/loop/` which is covered by the `.sdd/` gitignore entry from SPEC-0019.
- The file MUST NOT be uploaded to telemetry (any external or third-party service) without explicit user opt-in.
- The file MUST be documented as treat-as-secret in the same class as `.env` and tracker tokens. The first time the file is created in a repo, the wrapped skill MUST emit a one-line warning:

  ```
  Created .sdd/loop/{skill}.history.jsonl — this file may contain sensitive content (issue bodies, user answers). It is gitignored. Do not upload to external telemetry.
  ```

### Optional redaction (project memory file `#### Loop Logging`)

If the active project memory file (`AGENTS.md`, `GEMINI.md`, or `CLAUDE.md`, resolved per `references/antigravity-runtime.md` § Project Memory File) contains a `#### Loop Logging` block under `### SDD Configuration`, the wrapped skill SHOULD apply the listed redaction patterns before writing the line. Format:

```markdown
### SDD Configuration

#### Loop Logging

| Pattern | Replace with |
|---------|--------------|
| `(?i)token=\S+` | `token=<redacted>` |
| `(?i)api[_-]?key=\S+` | `api_key=<redacted>` |
```

Each row's `Pattern` is a regex (Python `re` / Go `regexp` flavor); `Replace with` is the substitution string. Patterns are applied to `gates[].question` and `gates[].answer` only (the user-supplied surfaces). Counters and structured fields are not subject to redaction.

When no `#### Loop Logging` block is present, no redaction is applied — the file is treat-as-secret as a whole.

## --resume Contract

`--resume` is the recovery path after a crash, host reboot, or explicit pause. The resumed run reads the **most recent active-run loop record** in `history.jsonl` (`mode != "single-shot"`, carrying `iteration` and `budget_snapshot`): when `{skill}.budget.json` exists with `started_at`, require `record.started_at >= budget.started_at` as a **hard lower bound** (slicing from the latest fresh `iteration == 1` reset boundary within that range if needed, and preserving `{skill}.budget.json`'s initialized zero counters / empty snapshots at `iteration = 1` when zero records satisfy `record.started_at >= budget.started_at`). Use `"since the latest fresh iteration == 1 boundary"` alone **only** when `{skill}.budget.json` is absent.

### Restored from the latest active-run loop record (authoritative)

| Field | Source in latest active-run loop record |
|-------|------------------------------------------|
| `iterations_used` | `budget_snapshot.iterations_used` |
| `prs_touched` | `budget_snapshot.prs_touched` |
| `comments_pushed` | `budget_snapshot.comments_pushed` |
| `merges_attempted` | `budget_snapshot.merges_attempted` |
| `minutes_elapsed` | `budget_snapshot.minutes_elapsed` |
| `tokens_in`, `tokens_out` | `budget_snapshot.{tokens_in,tokens_out}` |
| `agents_dispatched` | `budget_snapshot.agents_dispatched` |
| `dollars_estimate` | `budget_snapshot.dollars_estimate` |
| `rate_table_source` | `budget_snapshot.rate_table_source` |
| `qmd_failures_consecutive` | `budget_snapshot.qmd_failures_consecutive` (reset to `0` on resume when the prior run halted with `"qmd_unreachable"` in `stop_conditions_fired` or the restored value is `>= 2`) |
| Iteration counter | `iteration` (next iteration is `iteration + 1`) |
| `tracked_prs` (typed inputs) | Whole point-in-time `tracked_prs` array from the **single most recent active-run post-body loop record** matching `outcome != "skipped_lock"` and `record.budget_snapshot.iterations_used > (prev_active_run_record.budget_snapshot.iterations_used if prev_active_run_record is not None else 0)` (baseline `0` for the first active-run loop record — ignoring pre-body Step 3/4 entry halts while never resurrecting PRs merged/closed externally between ticks; skipping terminal `merged`/`closed`) |
| `active_worktrees` (typed inputs) | Whole point-in-time `active_worktrees` array from the **single most recent active-run post-body loop record** matching `outcome != "skipped_lock"` and `record.budget_snapshot.iterations_used > (prev_active_run_record.budget_snapshot.iterations_used if prev_active_run_record is not None else 0)` (baseline `0` for the first active-run loop record — preserving legitimate exit-time `active_worktrees: []` snapshots and never resurrecting auto-cleaned worktrees) |
| Recorded `gates[]` | `gates` (audit context only — see no-replay rule) |

### Recomputed on resume entry

| What | Why |
|------|-----|
| Next iteration's stop-condition evaluation | Conditions depend on current state, not a frozen snapshot |
| Next iteration's gate evaluation | The no-replay rule (below) — stale judgments do NOT carry over |
| Per-iteration timestamp (`started_at` of the new iteration) | A resumed iteration is a new wall-clock event |
| Elapsed-since-last-tick wall-clock delta | The pause duration is irrelevant; only `minutes_elapsed` from `budget_snapshot` matters |
| Lockfile state | Treated as stale per the lease-expiry rule from `references/loop-primitives.md` § Lease-expiry check (`now_utc > lease_expires_at`). The resumed iteration MUST reap an expired lease and acquire a fresh one. If the recorded lease is still active, resume aborts (see below). |

### No-replay rule (gate answers)

Recorded `gates[]` answers are loaded as **audit context only**. They MUST NOT be replayed as silent answers in the resumed run.

If a gate fires in the first iteration of the resumed run, the wrapped skill MUST call `ask_question` again — even if the same gate answered `continue` (or `raise`, etc.) in the prior session. The trade is explicit: a stale "continue" answer in a different session context could rubber-stamp work the user no longer wants. Re-asking is the conservative default.

### Resume entry abort: active lease

If the lockfile's recorded lease has not expired (`now_utc <= lease_expires_at`), the prior run may still be active. The resumed run MUST abort with a one-line note directing the user to use `--lock=force` or wait for the lease to expire:

```
Resume aborted: lockfile lease for {owner_id} is active until {lease_expires_at}. Wait for expiry or pass --lock=force to override.
```

The resume run MUST NOT proceed to the iteration body in this case.

## Resume Reconciliation

Per SPEC-0020 REQ "Resume Contract Reconciliation", on resume entry the wrapped skill MUST reconcile prior-iteration artifacts using the typed inputs from the **single most recent active-run post-body loop record** (`record.get("mode") != "single-shot"`, `outcome != "skipped_lock"`, `record.budget_snapshot.iterations_used > (prev_active_run_record.budget_snapshot.iterations_used if prev_active_run_record is not None else 0)` — scoped to `record.started_at >= budget.started_at` when `{skill}.budget.json` exists with `started_at`, slicing from the latest fresh `iteration == 1` within that range if needed, or using `"since the latest fresh iteration == 1 boundary"` alone only when `{skill}.budget.json` is absent). **External probing of GitHub or the filesystem to discover prior PRs or worktrees MUST NOT substitute for the typed inputs**; the recorded fields are authoritative.

### PR reconciliation

```
for pr in last_active_run_post_body_loop_record(history).tracked_prs:

    if pr.state_at_end == "merged" or pr.state_at_end == "closed":
        emit_one_line(f"PR #{pr.number} was already {pr.state_at_end} at prior iteration end — not re-attaching")
        continue

    # state_at_end == "open"
    recorded_sha = pr.head_sha_at_iteration_end

    # Cross-repo fork PRs: defer SHA comparison until Step 5 PR fetch (no tracker API probe on resume entry)
    if pr.get("is_cross_repository"):
        emit_one_line(f"PR #{pr.number}: cross-repo fork PR — deferring SHA reconciliation until Step 5 fetch")
        register_pr_for_deferred_step5_reconciliation(pr)
        continue

    # Same-repo PRs: `git ls-remote --heads origin refs/heads/{pr.branch}` returning
    # (current_sha, status) where status in {"ok", "missing", "error"}:
    # - non-zero exit status -> "error" (transient remote read error)
    # - exit 0 with empty stdout -> "missing" (remote branch deleted)
    # - exit 0 with single 40-char hex SHA -> "ok"
    current_sha, status = resolve_origin_branch_sha(pr.branch)

    if status == "error":
        # Transient remote read error — warn, retain/carry forward without enqueueing this tick
        # (neither dropped from tracked_prs[] nor reviewed without resume-divergence)
        emit_one_line(f"PR #{pr.number}: unable to read remote HEAD — deferring reconciliation and carrying forward this tick")
        defer_pr_reconciliation_and_carry_forward(pr)
        continue
    elif status == "ok" and sha_prefix_equal(recorded_sha, current_sha):  # case-insensitive hex-prefix match
        # Silent re-attach — no new commits since prior iteration ended
        register_pr_for_this_run(pr)
    else:
        # status == "missing" (deleted remote branch) or mismatched SHA — fire resume-divergence gate
        answer = ask_question(
            f"PR #{pr.number} has diverged since the prior iteration crashed — re-attach, skip, or stop the loop?",
            options=["re-attach", "skip", "stop"]
        )
        record_gate("resume-divergence", question, answer, now_utc)
        if answer == "re-attach":
            register_pr_for_this_run(pr)
        elif answer == "skip":
            # Exclude PR from Step 5/6 enqueue_for_review for the remainder of this resumed run
            exclude_pr_for_resumed_run(pr.number)
        else:
            halt_loop()
```

The drift gate MUST appear in the resumed iteration's `gates[]` array exactly like any other gate.

### Worktree reconciliation

```
for wt in last_active_run_post_body_loop_record(history).active_worktrees:
    actual_branch = current_branch(wt.path) if exists(wt.path) else None
    actual_sha    = current_head(wt.path)   if exists(wt.path) else None

    if exists(wt.path) and actual_branch == wt.branch and sha_prefix_equal(actual_sha, wt.head_sha):
        # Silent re-attach
        register_worktree_for_this_run(wt)
    else:
        # Worktrees with mismatched SHA, missing path, or different branch checked out
        # MUST be reported but NOT auto-cleaned (per skills/sdd-work/SKILL.md Rules)
        emit_one_line(
            f"Worktree {wt.path} {'missing' if not exists(wt.path) else 'diverged'} — "
            f"leaving in place per worktree-preservation rule"
        )
```

Worktrees with **no associated open PR** in `tracked_prs` are also reported (one-line note) but never auto-cleaned. The user owns worktree cleanup.

### Why typed inputs over external probing

The contract is explicit about not using `gh pr list` or filesystem scans on resume because:

1. **Reproducibility.** A resumed run that discovers PRs by querying GitHub will see whatever state GitHub shows *now* — possibly different from what the iteration recorded. Typed inputs are deterministic.
2. **Confidentiality.** External probing can leak the resume into rate-limit / audit-log territory the user did not authorize on resume.
3. **Worktree preservation.** Filesystem scans would surface worktrees from much older iterations as if they were this run's state. The `active_worktrees[]` array tells us exactly which worktrees this run owns.

A code-review check during implementation MUST flag any external probe in the resume reconciliation path that should have used the typed inputs.

## Implementation checklist

A skill body that satisfies SPEC-0020 story #140 MUST implement (or its language-equivalent):

- `emit_status_block(...)` — stdout block layout per "Status Block" above
- `append_history_line(skill, record)` — atomic append to `.sdd/loop/{skill}.history.jsonl` (per the canonical schema; `outcome` field present for every line including skipped ticks)
- `read_last_loop_history_line(skill) -> Line | None` — most recent active-run loop record (`mode != "single-shot"`, `record.started_at >= budget.started_at` when `{skill}.budget.json` exists with `started_at`; `"since latest fresh iteration == 1"` alone only when `{skill}.budget.json` is absent) for `--resume` counter restoration (preserving `budget.json` zero counters when none match)
- `read_last_post_body_loop_record(skill) -> Line | None` — single most recent active-run post-body loop record (`outcome != "skipped_lock"`, `record.budget_snapshot.iterations_used > (prev_active_run_record.budget_snapshot.iterations_used if prev_active_run_record is not None else 0)`) for `tracked_prs` / `active_worktrees` snapshot restoration
- `reconcile_tracked_prs(prs)` — silent re-attach on SHA match; resume-divergence gate on mismatch; skip with note on terminal state
- `reconcile_active_worktrees(wts)` — silent re-attach on full match; one-line note on mismatch / missing
- `apply_logging_redactions(text, memory_file_path)` — `#### Loop Logging` redaction pass; pass-through if no block declared
- `record_gate(name, question, answer, at)` — adds the entry to the in-progress iteration record so it lands in the next history-line append
- `record_chain_outcome(chain_invoked, review_outcome, respond_invoked, respond_invocation_status)` — sets the post-PR chain fields per SPEC-0020 REQ "Chain Outcome Telemetry" presence rules (implemented in `scripts/sdd-telemetry.py`)

These helpers consume the budget surface from `references/loop-primitives.md` (e.g., `budget_snapshot` is a structured copy of the budget after the iteration's writes) and are consumed by the wiring stories #144 (work loop), #145 (review loop), and #148 (post-PR chain).
