# Trigger Eval Sets

Per-skill query corpora for evaluating and optimizing each `SKILL.md`'s `description` field for triggering accuracy.

Governing: [ADR-0021](../../docs/adrs/ADR-0021-skill-evaluation-and-ci-testing.md), SPEC-0017 REQ "Description Optimization".

## What this is for

Each skill's `SKILL.md` frontmatter has a `description` field that determines whether Antigravity triggers the skill in response to a user prompt. A vague or noisy description means the model either over-triggers (firing the skill on near-misses) or under-triggers (missing the cases the skill exists to handle).

An offline trigger evaluation loop iteratively scores and refines each description against a graded corpus of trigger queries until it maximizes the trigger rate for cases that *should* fire and minimizes it for cases that *should not*. This directory holds the corpora.

## Per-skill file format

Each skill has a JSON file at `evals/triggers/{skill_name}.json`:

```json
[
  {"query": "Plan SPEC-0015 into stories for example/sample-app", "should_trigger": true},
  {"query": "Plan a vacation to Barcelona", "should_trigger": false}
]
```

Per SPEC-0017 each standard file targets a balanced **20 queries: 10 with `should_trigger: true` and 10 with `should_trigger: false`** (some newer or loop-extended skills carry additional queries). The balance lets an evaluator compute precision and recall against a stratified train/test split.

## Authoring guidelines

**Should-trigger (positive) queries** — vary the surface form to cover what real users would type:
- Direct slash invocation: `"sdd-plan SPEC-0015"`
- Natural language: `"break SPEC-0015 into trackable issues"`
- Indirect / inferred intent: `"now that the spec is approved, what's next?"`
- With workflow context: `"create the GitHub issues for the auth work"`
- Multi-artifact: `"plan SPEC-0014 and SPEC-0015"`
- Constraint-bearing: `"plan SPEC-0015 but only foundation stories"`

Avoid 10 paraphrases of the same sentence — variation is the whole point.

**Should-NOT-trigger (adversarial) queries** — pick near-misses, not random off-topic prompts. The optimizer learns most from queries that *look* like the skill's domain but aren't:
- Same keyword, different meaning: `"plan a vacation to Spain"` (`sdd-plan` only)
- Adjacent SDD skill territory: `"create an ADR for using Redis"` (should fire `sdd-adr`, not `sdd-plan`)
- Read-only when the skill writes: `"what does ADR-0012 say?"` (should fire `sdd-list` or nothing, not `sdd-adr`)
- Meta-questions about the skill: `"what does sdd-plan do?"` (asking *about* the skill is not invoking it)
- Tooling questions: `"how do I configure GitHub issue templates?"` (Q&A, not a skill task)
- Generic vocabulary collisions: `"address bar broken in browser"` (collides with ADR / "addr")

A purely off-topic query like `"what's the weather?"` is fine to include 1–2 of but doesn't teach the optimizer much.

## Running trigger evaluations

Run each skill's corpus in clean-context Antigravity sessions against the skill's `SKILL.md` frontmatter `description` (with no cached conversation history):

1. Select a skill corpus at `evals/triggers/sdd-<name>.json`.
2. Evaluate each `query` with your team's production Antigravity model (matching day-to-day usage rather than tuning on a smaller model that may have a different triggering boundary).
3. Use a stratified holdout split (e.g., 70% train / 30% test) to avoid overfitting when proposing description edits.
4. **Do not auto-commit description changes** — per SPEC-0017 REQ "Description Optimization", review before/after descriptions and train/test scores before updating `SKILL.md`.

Note: `docs-site` also renders up to the first 5 `should_trigger: true` queries from each file as an Example Invocations block on the generated skill reference page.

## Files

| Skill | Tier | File | Queries |
|-------|------|------|---------|
| `sdd-audit` | 1 | [`sdd-audit.json`](sdd-audit.json) | 20 (10+ / 10-) |
| `sdd-plan` | 1 | [`sdd-plan.json`](sdd-plan.json) | 20 (10+ / 10-) |
| `sdd-respond` | 1 | [`sdd-respond.json`](sdd-respond.json) | 20 (10+ / 10-) |
| `sdd-review` | 1 | [`sdd-review.json`](sdd-review.json) | 26 (14+ / 12-) |
| `sdd-work` | 1 | [`sdd-work.json`](sdd-work.json) | 27 (15+ / 12-) |
| `sdd-check` | 2 | [`sdd-check.json`](sdd-check.json) | 20 (10+ / 10-) |
| `sdd-discover` | 2 | [`sdd-discover.json`](sdd-discover.json) | 20 (10+ / 10-) |
| `sdd-docs` | 2 | [`sdd-docs.json`](sdd-docs.json) | 20 (10+ / 10-) |
| `sdd-spec` | 2 | [`sdd-spec.json`](sdd-spec.json) | 20 (10+ / 10-) |
| `sdd-adr` | 3 | [`sdd-adr.json`](sdd-adr.json) | 20 (10+ / 10-) |
| `sdd-enrich` | 3 | [`sdd-enrich.json`](sdd-enrich.json) | 20 (10+ / 10-) |
| `sdd-index` | 3 | [`sdd-index.json`](sdd-index.json) | 20 (12+ / 8-) |
| `sdd-init` | 3 | [`sdd-init.json`](sdd-init.json) | 20 (10+ / 10-) |
| `sdd-list` | 3 | [`sdd-list.json`](sdd-list.json) | 20 (10+ / 10-) |
| `sdd-organize` | 3 | [`sdd-organize.json`](sdd-organize.json) | 20 (10+ / 10-) |
| `sdd-prd` | 3 | [`sdd-prd.json`](sdd-prd.json) | 8 (5+ / 3-) |
| `sdd-prime` | 3 | [`sdd-prime.json`](sdd-prime.json) | 20 (10+ / 10-) |
| `sdd-status` | 3 | [`sdd-status.json`](sdd-status.json) | 20 (10+ / 10-) |
| `sdd-triage` | 3 | [`sdd-triage.json`](sdd-triage.json) | 20 (10+ / 10-) |

Total: **381 trigger queries** (196 should-trigger, 185 should-NOT-trigger) across 19 skills.
