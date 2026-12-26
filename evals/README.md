# Skill Evaluations

Evaluation definitions for the `agy-sdd` Antigravity plugin skills (ported from `joestump/claude-plugin-sdd`).

## Tier Structure

| Tier | Skills | Threshold | Description |
|------|--------|-----------|-------------|
| 1 | `sdd-plan`, `sdd-work`, `sdd-review`, `sdd-respond`, `sdd-audit` | **>80% required** | High-complexity, multi-subagent or PR-mutating skills |
| 2 | `sdd-spec`, `sdd-check`, `sdd-discover`, `sdd-docs` | Tracked | Medium-complexity analysis skills |
| 3 | `sdd-adr`, `sdd-init`, `sdd-prime`, `sdd-list`, `sdd-status`, `sdd-organize`, `sdd-enrich` | Tracked | Low-complexity, fast-executing skills |

## Eval Files

- `evals.json` — All functional evals in a single canonical file, including top-level `runner_config` and per-eval `fixture` references.
- `fixtures/` — Offline repository-state presets (`repos/`) and mock GitHub tracker snapshots (`tracker/`) (see [`fixtures/README.md`](fixtures/README.md)).
- `pipeline/` — Cross-skill end-to-end scenarios (see [`pipeline/README.md`](pipeline/README.md)).
- `triggers/` — Per-skill trigger eval sets (`sdd-*.json`) used both for description quality and for `docs-site` example invocations (see [`triggers/README.md`](triggers/README.md)).
- `benchmarks/` — Persisted benchmark results.

## Offline Fixtures

Each entry in `evals.json` carries a `fixture` object (`{ "repo": "<preset>", "isolated": true|false, "tracker": "<path-or-null>" }`) pointing into `evals/fixtures/`. Harnesses materialize isolated presets into a fresh temp directory with `git init` and serve tracker snapshots locally so evals run deterministically offline without touching live GitHub repositories or leaking `agy-sdd`'s own state. See [`fixtures/README.md`](fixtures/README.md) for the full schemas.

## Grader Harness Requirements (No Response Truncation)

Complex Tier 1 skills (`sdd-plan`, `sdd-work`, `sdd-review`, `sdd-audit`) regularly emit full outputs exceeding 25k characters. Eval runners and grader harnesses **MUST** capture full skill responses without silent truncation:

- Honor `runner_config.min_response_capture_chars` (currently `100000`) and `runner_config.truncate_responses: false` from `evals/evals.json`.
- Do **not** clip responses at a low fixed limit (e.g., 25k chars), which drops trailing tables, reports, and next-step assertions and causes false failures.
- If a runner hits a hard transport or context cap and must truncate, fail the eval run loudly as a harness error rather than grading a truncated transcript.

## Structural Validation

`make lint` validates the shape of every eval file (`evals.json`, `evals/triggers/*.json`, `evals/pipeline/*.json`), ensures every string `files` entry and `fixture` path resolves on disk, verifies unique IDs and non-empty prompts/assertions, checks that every referenced skill matches an existing `skills/sdd-*/` directory, and rejects stale Claude-era tokens in `evals/evals.json` and `evals/triggers/*.json`.

## Adding Evals for a New Skill

1. Add eval entries to `evals/evals.json` with unique IDs (`1-99` Tier 1, `100-199` Tier 2, `200-299` Tier 3) and `skill: "sdd-<name>"`.
2. Add trigger cases to `evals/triggers/sdd-<name>.json` with natural-language queries and boolean `should_trigger`.
3. Run `make lint` to validate.
