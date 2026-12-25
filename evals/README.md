# Skill Evaluations

Evaluation definitions for the `agy-sdd` Antigravity plugin skills (ported from `joestump/claude-plugin-sdd`).

## Tier Structure

| Tier | Skills | Threshold | Description |
|------|--------|-----------|-------------|
| 1 | `sdd-plan`, `sdd-work`, `sdd-review`, `sdd-respond`, `sdd-audit` | **>80% required** | High-complexity, multi-subagent or PR-mutating skills |
| 2 | `sdd-spec`, `sdd-check`, `sdd-discover`, `sdd-docs` | Tracked | Medium-complexity analysis skills |
| 3 | `sdd-adr`, `sdd-init`, `sdd-prime`, `sdd-list`, `sdd-status`, `sdd-organize`, `sdd-enrich` | Tracked | Low-complexity, fast-executing skills |

## Eval Files

- `evals.json` — All functional evals in a single canonical file.
- `pipeline/` — Cross-skill end-to-end scenarios (see [`pipeline/README.md`](pipeline/README.md)).
- `triggers/` — Per-skill trigger eval sets (`sdd-*.json`) used both for description quality and for `docs-site` example invocations (see [`triggers/README.md`](triggers/README.md)).
- `benchmarks/` — Persisted benchmark results.

## Structural Validation

`make lint` validates the shape of every eval file (`evals.json`, `evals/triggers/*.json`, `evals/pipeline/*.json`), ensuring unique IDs, non-empty prompts/assertions, and that every referenced skill matches an existing `skills/sdd-*/` directory.

## Adding Evals for a New Skill

1. Add eval entries to `evals/evals.json` with unique IDs (`1-99` Tier 1, `100-199` Tier 2, `200-299` Tier 3) and `skill: "sdd-<name>"`.
2. Add trigger cases to `evals/triggers/sdd-<name>.json` with natural-language queries and boolean `should_trigger`.
3. Run `make lint` to validate.
