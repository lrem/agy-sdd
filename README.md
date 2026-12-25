# agy-sdd

An **Antigravity-native** Spec-Driven Development (SDD) plugin for architecture governance: PRDs, MADR ADRs, OpenSpec specifications, sprint planning, parallel implementation, code review, drift detection, artifact graphing, `qmd` semantic indexing, and Docusaurus documentation generation.

Ported natively from Joe Stump's MIT-licensed [`joestump/claude-plugin-sdd`](https://github.com/joestump/claude-plugin-sdd) (v5.6.0) for Google Antigravity — see [ADR-0038](docs/adrs/ADR-0038-antigravity-native-port.md) for the porting decisions.

## Why Spec-Driven Development?

Chat context is ephemeral. When you build non-trivial software by prompting an agent directly into code, architectural reasoning evaporates as soon as the session ends. Later sessions improvise conflicting patterns, parallel agents step on each other's files, and reviewers are left guessing what "correct" actually looks like.

**Spec-Driven Development** flips the order so design decisions and requirements live in your repository alongside the code:

- **Ask, don't guess:** Built around a *grill-first* rule — *"facts are yours; decisions are theirs."* Agents look up codebase facts themselves, then ask structured rounds of clarifying questions with recommended answers before drafting a PRD, ADR, or spec. During implementation, workers pause on ambiguous scope rather than improvising (unless covered by standing owner rules in an optional `docs/constitution.md`).
- **Durable memory across sessions:** Architecture Decision Records (ADRs) capture *why* a choice was made; specs capture *what* the system must do (`MUST`/`SHALL` rules and `WHEN`/`THEN` scenarios). Future sessions load only what's relevant instead of rediscovering your architecture from scratch.
- **Safer parallel execution:** Breaking a spec into dependency-ordered, story-sized issues lets isolated subagents implement independent stories simultaneously in dedicated `.sdd/worktrees/` branches without colliding.
- **Faster, stricter code reviews:** Inline `// Governing: ADR-XXXX, SPEC-XXXX` comments link implementation back to the design, so reviews and drift checks catch violations against decisions you actually made.
- **Living documentation:** Your ADRs, specs, and artifact dependency graph stay versioned in git and can be published straight to a Docusaurus site.

### Example Workflow

Suppose you are adding **signed outbound webhooks** to a web service. Instead of jumping straight into editing handlers, you drive the workflow with plain prompts in Antigravity:

1. **Initialize the repo (once):**
   > *"Initialize SDD in this repo and index our codebase."*

   `sdd-init` adds the SDD config block to `AGENTS.md` (and gitignores `.sdd/`), and `sdd-index` builds local semantic search collections for your code and docs.

2. **Record the architectural decision:**
   > *"Create an ADR for delivering outbound webhooks via a Postgres transactional outbox instead of synchronous HTTP calls."*

   Before writing a word, `sdd-adr` checks existing ADRs via `qmd`, surfaces related decisions, and asks a short round of clarifying questions with recommended defaults — for example:
   - *At-least-once delivery or strict per-tenant FIFO ordering?*
   - *Worker polling on the outbox table or Postgres `LISTEN/NOTIFY`?*
   - *How long should delivered payloads be retained for debugging?*

   Once you answer, it records the Q&A in the ADR's clarification log and drafts `docs/adrs/ADR-0004-webhook-transactional-outbox.md` with context, alternatives considered, trade-offs, and a Mermaid diagram.

3. **Write a testable specification:**
   > *"Write a spec from ADR-0004 covering HMAC-SHA256 signing, exponential backoff retries, and automatic endpoint disabling."*

   `sdd-spec` follows up on edge cases and security decisions left open by the ADR (such as *who can rotate signing secrets*, *replay-protection timestamp tolerance*, and *how many consecutive `5xx` failures disable an endpoint*), then produces paired `spec.md` and `design.md` files under `docs/openspec/specs/outbound-webhooks/` with RFC 2119 requirements, `WHEN`/`THEN` scenarios, security-by-default checklists, and zero placeholders.

4. **Plan and implement in parallel:**
   > *"Break SPEC-0004 into GitHub issues."*
   > *"Work on the SPEC-0004 issues."*

   `sdd-plan` decomposes the spec into story-sized issues (flagging foundation stories and merge-conflict hotspots). `sdd-work` proposes the concrete batch of unblocked stories for your approval before spawning isolated Antigravity subagents in separate `.sdd/worktrees/` branches to implement them concurrently, add `// Governing: ADR-0004, SPEC-0004` comments, and open PRs — pausing to ask rather than guessing if a ticket hits genuinely ambiguous scope.

5. **Review and guard against drift:**
   > *"Review the open PRs for SPEC-0004."*
   > *"Check `src/webhooks/` for drift against our ADRs and specs."*

   `sdd-review` pairs reviewers and responders against the governing spec before you merge; `sdd-check` and `sdd-audit` catch divergence later as the codebase evolves.

## Installation & Setup

### 1. Clone the plugin

**Global install (available in all workspaces):**

```bash
git clone https://github.com/lrem/agy-sdd.git ~/.gemini/config/plugins/agy-sdd
```

**Workspace install (single project):**

```bash
git clone https://github.com/lrem/agy-sdd.git .agents/plugins/agy-sdd
```

Antigravity discovers the root `plugin.json` automatically — no extra registration is needed.

### 2. Install `qmd` (required)

```bash
npm install -g @tobilu/qmd
# or
bun install -g @tobilu/qmd
```

`sdd-init` checks for [`qmd`](https://github.com/tobi/qmd) on `PATH` and refuses to run without it. Indexing your ADRs, specs, code, and issues locally with `qmd` (hybrid BM25 + vector search and reranking) saves a ton of tokens by answering simple retrieval queries on your machine instead of stuffing entire directories into model context on every turn.

### 3. Install a tracker CLI (optional)

If you want `sdd-plan`, `sdd-work`, and `sdd-review` to manage real issues and pull requests, install and authenticate the CLI for your forge:

- **GitHub:** [`gh`](https://cli.github.com/) (`gh auth login`)
- **GitLab:** [`glab`](https://gitlab.com/gitlab-org/cli) (`glab auth login`)
- **Gitea:** [`tea`](https://gitea.com/gitea/tea) (`tea login add`)

If no tracker CLI is configured, SDD works out of the box using a local `tasks.md` fallback.

## Skills

Invoke any skill by name (e.g., `sdd-init`, `sdd-adr`) or just describe what you want done in natural language ("create an ADR for our queue choice", "pick up issue 64 and implement it"). Every skill uses the `sdd-` prefix to stay collision-free alongside other Antigravity plugins.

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

Run `sdd-init` in your project to add `### SDD Configuration` to `AGENTS.md`:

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

`agy-sdd` is also **dual-harness friendly**: it looks for existing SDD sections in `AGENTS.md`, then `GEMINI.md`, then `CLAUDE.md` and updates whichever file already holds them instead of duplicating configuration. If you share a repository between Antigravity and Claude Code (running upstream `claude-plugin-sdd`), both tools work off the exact same config and design artifacts.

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
