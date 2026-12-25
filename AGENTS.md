## Architecture Context

This project uses the [SDD plugin for Antigravity](https://github.com/lrem/agy-sdd) for architecture governance (ported from Joe Stump's [claude-plugin-sdd](https://github.com/joestump/claude-plugin-sdd)).

- Architecture Decision Records are in `docs/adrs/`
- Product Requirements Documents are in `docs/prds/`
- Specifications are in `docs/openspec/specs/`

### qmd Dependency

`agy-sdd` preserves the upstream v5.0.0+ requirement that [qmd](https://github.com/tobi/qmd) is a hard dependency — `sdd-init` refuses to initialize if `qmd` is not on `PATH`, and qmd-aware consumer skills (`sdd-prime`, `sdd-check`, `sdd-audit`, `sdd-discover`, `sdd-adr`, `sdd-spec`, `sdd-plan`, `sdd-work`, `sdd-review`) assume `qmd` is installed. If a repo is not yet indexed, route to `sdd-index` rather than silently degrading.

### SDD Skills

| Skill | Purpose |
|-------|---------|
| `sdd-prd` | Create a Product Requirements Document for a client-facing capability |
| `sdd-adr` | Create a new Architecture Decision Record |
| `sdd-spec` | Create a new specification |
| `sdd-list` | List all PRDs, ADRs, and specs with status |
| `sdd-status` | Update the status of an ADR or spec |
| `sdd-docs` | Generate a documentation site |
| `sdd-init` | Set up `AGENTS.md` (or `GEMINI.md`) with architecture context |
| `sdd-prime` | Load architecture context into session |
| `sdd-check` | Quick-check code against ADRs and specs for drift |
| `sdd-audit` | Comprehensive design artifact alignment audit |
| `sdd-discover` | Discover implicit architecture from existing code |
| `sdd-plan` | Break a spec into trackable issues with project grouping and branch conventions |
| `sdd-organize` | Retroactively group issues into tracker-native projects |
| `sdd-enrich` | Add branch naming and PR conventions to existing issues |
| `sdd-triage` | Give each open issue a verdict, close only on evidence from `main`, and apply exactly one `size/*` label |
| `sdd-work` | Pick up tracker issues and implement them in parallel using isolated subagents and git worktrees |
| `sdd-review` | Review and merge PRs using reviewer-responder subagent pairs |
| `sdd-respond` | Address review feedback on a PR: make the code fixes, push, and reply to each thread |
| `sdd-graph` | Build and query the artifact graph (validate, impact, ancestors, chain, orphans, cycles, backfill) |
| `sdd-index` | Index ADRs, specs, and code into qmd collections for hybrid semantic search |
| `sdd-search` | Hybrid semantic search across indexed SDD artifacts |
| `sdd-report-friction` | File a feedback issue against `lrem/agy-sdd` when a skill caused significant churn |

Run `sdd-prime` at the start of a session (optionally naming a topic) to load relevant ADRs and specs into context.

### Governing Comments

When implementing code governed by ADRs or specs, leave comments referencing the governing artifacts:

```
// Governing: ADR-0001 (chose JWT over sessions), SPEC-0003 REQ "Token Validation"
```

These comments help future sessions (and `sdd-check`) trace implementation back to decisions.

### Workflow

1. **Capture intent** (optional, client-facing only): `sdd-prd` — interrogate the request grill-first and produce a client-ready PRD for sign-off. Pure engineering decisions skip this; the absence of a PRD is never a finding.
2. **Decide**: `sdd-adr` — record the architectural decision.
3. **Specify**: `sdd-spec` — formalize requirements with RFC 2119 language.
4. **Plan**: `sdd-plan` — break the spec into trackable issues in your tracker.
5. **Enrich**: `sdd-organize` and `sdd-enrich` — add projects and branch conventions.
6. **Build**: `sdd-work` — pick up issues and implement in parallel using git worktrees / isolated subagents.
7. **Review**: `sdd-review` — review and merge PRs with spec-aware code review.
8. **Respond**: `sdd-respond` — address review feedback on a PR (fix, push, reply); the author-side counterpart to `sdd-review`.
9. **Validate**: `sdd-check` and `sdd-audit` to catch drift.

### Session Coordination

When orchestrating multiple SDD tasks in parallel (e.g., running `sdd-work` on several issues or `sdd-review` across multiple PRs), use `invoke_subagent` (with `Workspace: "share"` / `"branch"` or `.sdd/worktrees/` for editing workers, and `"inherit"` for read-only reviewers), `send_message` for coordination, and `run_workflow` for structured multi-item fan-out. Do not invoke `swarm` unless the user explicitly requested `/swarm`.

### SDD Configuration

#### Tracker
- **Type**: github
- **Owner**: lrem
- **Repo**: agy-sdd

#### Branch Conventions
- **Enabled**: true
- **Prefix**: feature
- **Epic Prefix**: epic
- **Slug Max Length**: 50

#### Worktrees
- **Base Dir**: .sdd/worktrees/
- **Max Agents**: 4
- **Auto Cleanup**: false
- **PR Mode**: ready

### Tests and Linting

Run `make check` (`make test` + `make lint` + `make scan`) before pushing.

- `make test` runs the docs-site build-script unit tests (`node --test`), the `sdd-graph` helper's unit tests (`python3 -m unittest` over `skills/sdd-graph/lib/`), and then a full docs-site build.
- `make lint` runs `scripts/check-structure.sh` — root `plugin.json` manifest validation, `skills/sdd-*/SKILL.md` frontmatter and Antigravity-native cleanliness checks, `skills/_index.json` consistency, eval definition shape, constitution file format, bare `JSX.Element` checks, and `shellcheck` — plus a docs-site TypeScript typecheck.
- `make scan` runs `scripts/gitleaks-scan.sh` — `gitleaks` over git history and the working tree. Install with `brew install gitleaks`; fails loudly if missing.

The LLM-graded skill evals under `evals/` are not invoked by `make test`.

`docs/ci/ci.yml` contains a ready-to-enable GitHub Actions CI template mirroring the `Makefile` targets (`lint`, `test`, `gitleaks`). Copy it to `.github/workflows/ci.yml` from an account with `workflows: write` permission.

### Release Process

`main` is protected: direct pushes are rejected, and all changes arrive via PR.

When releasing a new version:
1. Bump `version` in `plugin.json` (the single canonical manifest; `make lint` rejects any stray `*plugin.json` elsewhere).
2. Open a PR with the bump and merge once checks are green (squash — linear history).
3. Tag releases as `vX.Y.Z` (e.g., `v1.0.0`).
