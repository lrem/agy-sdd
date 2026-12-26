---
name: sdd-list
description: List all PRDs, architecture decisions (ADRs), and OpenSpec specs in the project with their status, date, and title. Use when the user asks what decisions have been made, wants to list ADRs, PRDs, or specs, or wants an overview of architecture artifacts.
---

# List Architecture Decisions and Specs

> **Antigravity runtime.** This skill is native to Google Antigravity. Resolve `{plugin-root}` as two directories up from this `SKILL.md` and see `{plugin-root}/references/antigravity-runtime.md` for tool conventions, project memory resolution (`AGENTS.md` → `GEMINI.md` → `CLAUDE.md`), and argument handling. Citations of the form `shared-patterns.md § "Section"` refer to one `##` heading in `{plugin-root}/references/shared-patterns.md` — load only that section.

List all PRDs, ADRs, and specs in the project with their status, date, and title.

## Process

<!-- Governing: ADR-0016 (Workspace Mode), SPEC-0014 REQ "Artifact Path Resolution" -->

0. **Resolve artifact paths**: Follow the **Artifact Path Resolution** pattern from `{plugin-root}/references/shared-patterns.md` § "Artifact Path Resolution" to determine the ADR, spec, and PRD directories. If the user's request includes `--module <name>`, resolve paths relative to that module; otherwise, in a workspace, aggregate across all modules. The resolved ADR directory is `{adr-dir}`, spec directory is `{spec-dir}`, and PRD directory is `{prd-dir}` (default `docs/prds/`, per ADR-0036).

   <!-- Governing: ADR-0016 (Workspace Mode), SPEC-0014 REQ "Cross-Module Aggregation" -->

   **Cross-module aggregation**: When in aggregate mode (no `--module`, workspace detected), list artifacts from all modules. Add a `Module` column to the output tables with module names in square brackets (e.g., `[api]`). Sort by module name first, then by artifact number. When `--module` is provided, scope to that single module — no module column needed. When in single-module mode (no workspace), operate normally.

1. **Parse filter**: Check the user's request for a filter keyword:
   - `adr` -- only show ADRs
   - `prd` -- only show PRDs
   - `spec` -- only show specs
   - `all` or empty -- show all (default)

2. **Run the fast catalog helper** (deterministic inventory — do NOT read every artifact file in full):

   ```bash
   python3 {plugin-root}/skills/sdd-graph/lib/summary.py catalog --root . --format json
   ```

   Pass `--module <name>` when `--module` is set. The helper reuses `skills/sdd-graph/lib/graph.py` discovery and frontmatter parsing across single-module and workspace repos, excludes `0000-template.md` and `README.md`, extracts `title`, `status`, `date`, and `superseded_by` using the canonical **Status Field Extraction** algorithm in `sdd-prime` Step 3a (YAML frontmatter `status:` or H1-anchored inline `- **Status:**` bullets with refinement notes stripped, flagging dual-format corruption), natural-sorts by ID (and by module name first in workspace aggregate mode), and tags entries with `module` when aggregating.

3. **Filter and include both authoritative and non-authoritative artifacts** (unlike `sdd-prime`, `sdd-list` is an exhaustive inventory, so combine `authoritative[bucket]` and `non_authoritative[bucket]` sorted by module then ID number):
   - Include `prds` unless filter is `adr` or `spec`. PRDs are optional (ADR-0036): when `prds` is empty, omit the PRD section entirely — never show an empty section or prompt to create one. Render PRDs ahead of ADRs and specs, matching the `PRD → ADR → spec` lineage.
   - Include `adrs` unless filter is `prd` or `spec`.
   - Include `specs` unless filter is `prd` or `adr`.
   - Surface any `warnings` from the helper (such as dual-format status corruption) in a short trailing note.

3a. **Status Field Extraction**: handled deterministically by `summary.py catalog`, mirroring `sdd-prime` Step 3a (YAML frontmatter `status:` first, then H1-anchored inline bullet within 30 lines, stripping parenthetical refinement notes, flagging dual-format corruption). Render missing statuses as `—` when *some* artifacts in the rendered corpus have status, or drop the Status column entirely when *zero* do.

4. **Present results** as a formatted table:

   **Single-module or `--module` mode:**

   ```
   ## Architecture Decisions

   | ID | Title | Status | Date |
   |----|-------|--------|------|
   | ADR-0001 | Choose frontend framework | accepted | 2025-01-15 |
   | ADR-0002 | Choose PostgreSQL | proposed | 2025-02-01 |

   ## Specifications

   | ID | Title | Status | Date |
   |----|-------|--------|------|
   | SPEC-0001 | Web Dashboard | approved | 2025-01-20 |
   ```

   **Workspace aggregate mode:**

   ```
   ## Architecture Decisions ({N} across {K} modules)

   | Module | ID | Title | Status | Date |
   |--------|----|-------|--------|------|
   | [api] | ADR-0001 | Choose REST over GraphQL | accepted | 2025-01-15 |
   | [api] | ADR-0002 | Choose PostgreSQL | proposed | 2025-02-01 |
   | [worker] | ADR-0001 | Choose Redis for queues | accepted | 2025-01-20 |

   ## Specifications ({M} across {K} modules)

   | Module | ID | Title | Status | Date |
   |--------|----|-------|--------|------|
   | [api] | SPEC-0001 | Web Dashboard | approved | 2025-01-20 |
   | [worker] | SPEC-0001 | Job Processing | draft | 2025-02-01 |
   ```

5. **Handle empty results**: If no ADRs or specs exist, tell the user:
   - "No ADRs found. Create one with `sdd-adr [description]`."
   - "No specs found. Create one with `sdd-spec [capability]`."
   - Say nothing about PRDs. They are optional and client-facing-only (ADR-0036), so "no PRDs found" reads as a gap where there is none — omit the section instead. Mention `sdd-prd` only when the user explicitly filtered on `prd`.

## Rules

- MUST invoke `python3 {plugin-root}/skills/sdd-graph/lib/summary.py catalog --root .` (with `--module <name>` when set) instead of manually reading every artifact file in full
- MUST support both YAML-frontmatter and inline-bullet formats via `summary.py catalog` (Step 3a) — leaving Status blank for legacy repos that use `- **Status:** {value}` is misleading and was reported as a real-world bug
- MUST drop the Status column entirely when zero artifacts in the rendered corpus have a parseable status; render `—` for missing entries when the column is partially populated. **Workspace aggregate mode**: the rendered corpus is the union across all modules — drop the column only when ZERO artifacts across ALL modules have status. If even one module has status, keep the column
- MUST strip parenthetical refinement notes from extracted status values (preserved in source files; not rendered in tables)
