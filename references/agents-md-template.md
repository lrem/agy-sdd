## Architecture Context

This project uses the [SDD plugin for Antigravity](https://github.com/lrem/agy-sdd) for architecture governance.

- Architecture Decision Records are in `docs/adrs/`
- Specifications are in `docs/openspec/specs/`
- Product Requirements Documents are in `docs/prds/`

### qmd Dependency

Starting with SDD v5.0.0, [qmd](https://github.com/tobi/qmd) is a hard dependency — `sdd-init` enforces qmd presence at setup, and every qmd-aware consumer skill (`sdd-prime`, `sdd-check`, `sdd-audit`, `sdd-discover`, `sdd-adr`, `sdd-spec`, `sdd-plan`, `sdd-work`, `sdd-review`) assumes qmd is installed and does not include conditional fallback paths. If qmd is installed but this repository is not yet indexed, route to `sdd-index` rather than silently degrading.

### SDD Skills

<!-- SDD-SKILLS-TABLE -->

<!--
  AUTHORING NOTE: The skills table above is generated at runtime by `sdd-init`
  from `skills/sdd-*/SKILL.md` frontmatter (name + first sentence of description),
  ordered by the canonical lifecycle list maintained in `skills/sdd-init/SKILL.md`
  under "Skills Table Generation". When `sdd-init` initializes a fresh
  `AGENTS.md` (or `GEMINI.md`), it replaces the `<!-- SDD-SKILLS-TABLE -->` marker
  with the generated GFM table. When converging an existing memory file, it merges
  the generated rows additively.

  Do NOT hand-edit a table into this file. Adding a new skill is a single
  drop-in: create `skills/sdd-<name>/SKILL.md` with `name` and `description`
  frontmatter, and the row will appear on the next `sdd-init` run.
-->

Invoke `sdd-prime` at the start of a session (optionally naming a topic) to load relevant ADRs and specs into context.

### Governing Comments

When implementing code governed by ADRs or specs, leave comments referencing the governing artifacts:

```
// Governing: ADR-0001 (chose JWT over sessions), SPEC-0003 REQ "Token Validation"
```

These comments help future sessions (and `sdd-check`) trace implementation back to decisions.

### Workflow

1. **Capture intent** (optional, client-facing capabilities only): `sdd-prd` — interrogate the request grill-first and produce a client-ready PRD for sign-off. Pure engineering decisions skip this step, and the absence of a PRD is never a finding.
2. **Decide**: `sdd-adr` — record the architectural decision.
3. **Specify**: `sdd-spec` — formalize requirements with RFC 2119 language.
4. **Plan**: `sdd-plan` — break the spec into trackable issues in your tracker.
5. **Enrich**: `sdd-organize` and `sdd-enrich` — add projects and branch conventions.
6. **Build**: `sdd-work` — pick up issues and implement in parallel using isolated subagents and git worktrees.
7. **Review**: `sdd-review` — review and merge PRs with spec-aware code review.
8. **Respond**: `sdd-respond` — address review feedback on a PR (fix, push, reply).
9. **Validate**: `sdd-check` and `sdd-audit` to catch drift.

### Session Coordination

When orchestrating multiple SDD tasks in parallel (e.g., running `sdd-work` on several issues or `sdd-review` across multiple PRs), use `invoke_subagent` (with `Workspace: "share"` / `"branch"` or `.sdd/worktrees/` for editing workers, and `"inherit"` for read-only reviewers), `send_message` for coordination, and `run_workflow` for structured batch fan-out. Do not invoke `swarm` unless the user explicitly requested `/swarm`.
