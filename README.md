# agy-sdd

An **Antigravity-native** Spec-Driven Development (SDD) plugin for architecture governance: PRDs, MADR ADRs, OpenSpec specifications, sprint planning, parallel implementation, code review, drift detection, artifact graphing, `qmd` semantic indexing, and Docusaurus documentation generation.

Ported natively from Joe Stump's MIT-licensed [`joestump/claude-plugin-sdd`](https://github.com/joestump/claude-plugin-sdd) (v5.6.0) for Google Antigravity — see [ADR-0038](docs/adrs/ADR-0038-antigravity-native-port.md) for the porting decisions.

## Highlights

- **Antigravity-native skills**: All 22 skills use the `sdd-` prefix to prevent collisions in Antigravity's flat skill namespace, clean `name` + `description` frontmatter, and Antigravity's native tool surface (`read_file`, `edit_file`, `write_file`, `run_command`, `ask_question`, `invoke_subagent`, `send_message`, `run_workflow`, `schedule`, `update_steps`, `update_focus`).
- **Dual-harness friendly**: Project configuration resolves `AGENTS.md` → `GEMINI.md` → `CLAUDE.md` without duplication, so repositories shared between Antigravity and Claude Code stay in sync. Fresh `sdd-init` writes to `AGENTS.md`.
- **`qmd` semantic search (required)**: Preserves the upstream v5.0.0+ requirement that [`qmd`](https://github.com/tobi/qmd) is installed on `PATH`.
- **Native parallel orchestration**: `sdd-work`, `sdd-review`, and `--scrum`/`--review` modes use `invoke_subagent` (with `.sdd/worktrees/` or isolated subagent workspaces), `send_message`, and `run_workflow`; `--loop` mode uses `schedule` paired with `.sdd/loop/` lockfile/budget/telemetry.

## Prerequisites

- **Google Antigravity** (desktop app, IDE, or CLI)
- **[`qmd`](https://github.com/tobi/qmd)** on `PATH` (hard dependency, matching upstream v5.0.0+):
  ```bash
  npm install -g @tobilu/qmd
  # or
  bun install -g @tobilu/qmd
  ```
- **Python 3** (for `skills/sdd-graph/lib/graph.py`)
- **Tracker CLI** (optional; falls back to `tasks.md`): `gh` (GitHub), `glab` (GitLab), or `tea` (Gitea)

## Installation

### Global install (all workspaces)

```bash
git clone https://github.com/lrem/agy-sdd.git ~/.gemini/config/plugins/agy-sdd
```

### Workspace install (single project)

```bash
git clone https://github.com/lrem/agy-sdd.git .agents/plugins/agy-sdd
```

Antigravity discovers the root `plugin.json` automatically and exposes all 22 `sdd-*` skills by name and natural-language description.

## Skills

Invoke any skill by name (e.g., `sdd-init`, `sdd-adr`) or by describing the task in natural language ("create an ADR for our queue choice", "pick up issue 64 and implement it").

| Group | Skill | Description |
|-------|-------|-------------|
| **Creating Artifacts** | `sdd-prd` | Create a Product Requirements Document for a client-facing capability (grill-first, EARS criteria) |
| | `sdd-adr` | Create an ADR using MADR format with Mermaid diagrams (`--quick` for single-option decisions) |
| | `sdd-spec` | Create paired `spec.md` + `design.md` with RFC 2119 requirements, security-by-default, and accessibility checks |
| **Sprint Planning** | `sdd-plan` | Break a spec into trackable issues (`--scrum` for multi-subagent grooming ceremony) |
| | `sdd-organize` | Retroactively group existing issues into tracker-native projects |
| | `sdd-enrich` | Add branch naming and PR conventions to existing issue bodies |
| | `sdd-triage` | Verdict each open issue, close stale ones only on evidence from `main`, apply one `size/*` label |
| **Implementation** | `sdd-work` | Implement tracker issues in parallel using isolated subagents and `.sdd/worktrees/` (`--loop` supported) |
| | `sdd-review` | Review and merge PRs using reviewer-responder subagent pairs (`--loop` supported) |
| | `sdd-respond` | Address review feedback on a PR: fix code, push, and reply to each thread |
| **Drift Detection** | `sdd-check` | Quick-check code against ADRs, specs, and constitution rules for drift |
| | `sdd-audit` | Comprehensive drift audit (`--scrum` for prioritized remediation themes) |
| **Discovery** | `sdd-discover` | Discover implicit architecture from an existing codebase |
| | `sdd-search` | Hybrid semantic search across indexed ADRs, specs, PRDs, code, and issues |
| **Documentation** | `sdd-docs` | Generate Docusaurus documentation (scaffold, integrate, and upgrade modes) |
| | `sdd-graph` | Build and query the artifact DAG (`validate`, `impact`, `ancestors`, `chain`, `orphans`, `cycles`, `backfill`) |
| | `sdd-index` | Index ADRs, specs, PRDs, code, and issues into `qmd` collections |
| **Session Management** | `sdd-init` | Set up `AGENTS.md` (or converge existing `GEMINI.md`/`CLAUDE.md`) and `.gitignore` |
| | `sdd-prime` | Load relevant ADR and spec context into the session |
| **Lifecycle Management** | `sdd-list` | List all PRDs, ADRs, and specs with their status |
| | `sdd-status` | Update the status of a PRD, ADR, or spec (with constitution impact check) |
| | `sdd-report-friction` | File a feedback issue against `lrem/agy-sdd` when a skill causes significant churn |

## Configuration

Run `sdd-init` in your project to initialize `### SDD Configuration` in `AGENTS.md` (or converge into an existing `GEMINI.md` / `CLAUDE.md`):

```markdown
### SDD Configuration

#### Tracker
- **Type**: github
- **Owner**: your-org
- **Repo**: your-project

#### Worktrees
- **Base Dir**: .sdd/worktrees/
- **Max Agents**: 4
- **Auto Cleanup**: false
- **PR Mode**: ready

#### Constitution
- **Enabled**: true
- **Path**: docs/constitution.md
```

See [`references/antigravity-runtime.md`](references/antigravity-runtime.md) for tool mappings, plugin root resolution, memory file precedence, and sequential fallback rules.

## Development & Verification

```bash
make check
```

| Target | What it does |
|--------|--------------|
| `make check` | Runs `test`, `lint`, and `scan` |
| `make test` | Runs `docs-site` script unit tests (`node --test`), `sdd-graph` Python unit tests, and full Docusaurus build |
| `make lint` | Runs `scripts/check-structure.sh` (manifest, frontmatter, cleanliness, evals, constitution, `JSX.Element`, `shellcheck`), `sdd-graph` validator on `docs/`, and `docs-site` TypeScript typecheck |
| `make scan` | Runs `scripts/gitleaks-scan.sh` over git history and the working tree (`brew install gitleaks`) |
| `make dev` | Starts the Docusaurus docs site locally with live content reload |

A ready-to-enable GitHub Actions workflow mirroring `make check` is provided at [`docs/ci/ci.yml`](docs/ci/ci.yml) (copy it to `.github/workflows/ci.yml` from an admin account).

## License & Attribution

MIT License — see [LICENSE](LICENSE).

Originally created as [`claude-plugin-sdd`](https://github.com/joestump/claude-plugin-sdd) by **Joe Stump** (Copyright (c) 2025 Joe Stump). Antigravity port by **Remigiusz Modrzejewski** (Copyright (c) 2026 Remigiusz Modrzejewski).
