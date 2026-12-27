---
name: sdd-spec
description: Create a specification with requirements, scenarios, and design rationale. Use when the user wants to write a spec, formalize requirements, convert an ADR to a specification, or says "create a spec".
---

# Create an OpenSpec Specification

> **Antigravity runtime.** Resolve `{plugin-root}` two directories up from this `SKILL.md` (`{plugin-root}/skills/sdd-spec/SKILL.md`) and follow `{plugin-root}/references/antigravity-runtime.md` for tool mappings, memory file resolution (`AGENTS.md` → `GEMINI.md` → `CLAUDE.md`), and invocation arguments. Citations of the form `shared-patterns.md § "Section"` name one `##` heading — read only that section, never the whole file. Extract the target capability or ADR reference and any `--flags` (`--review`, `--update`, `--module <name>`) from the user's request; when absent, follow the no-argument path below.

You are creating or updating an OpenSpec specification. Every spec is a **paired artifact**: `spec.md` (requirements — what the system does) and `design.md` (architecture and rationale — how and why it does it).

**You MUST ALWAYS create or update BOTH files together. They are a single unit of truth. Never create, edit, or deliver one without the other.**

**When updating an existing spec, you MUST review the companion file for alignment.** If `spec.md` changes, read `design.md` and update it where the architectural decisions or rationale no longer reflect the updated requirements — and vice versa. The two files MUST remain internally consistent at all times.

When creating a new spec from scratch, both files are created together — alignment is automatic. The pairing review obligation applies to subsequent updates where one file may change without the other.

## Process

0. **Grill-first interrogation**: Before drafting, stress-test the request per `{plugin-root}/references/shared-patterns.md` § "Grill-First Interrogation Pattern" — map the design tree, look up facts in the repo first, and work the question frontier in rounds via `ask_question` (`questions[]`, `(Recommended)` on the first option; built-in `"Other"` handles custom answers). Fall back to numbered `❓ Q1 / ➡️` prose only for open-ended questions or non-interactive/eval harnesses. Under Orchestrator Plan Mode, complete grill rounds before `exit_plan_mode` (mention `/grill-me` when helpful). Converge before drafting and record Q&A rounds in a clarification log.

<!-- Governing: ADR-0016 (Workspace Mode), SPEC-0014 REQ "Artifact Path Resolution" -->

0a. **Resolve artifact paths**: Follow the **Artifact Path Resolution** pattern from `{plugin-root}/references/shared-patterns.md` § "Artifact Path Resolution" to determine the spec directory. If the user's request contains `--module <name>`, resolve paths relative to that module. The resolved spec directory is referred to as `{spec-dir}` below.

1. **Determine the capability name**: Use kebab-case (e.g., `web-dashboard`, `webhook-trigger`). If converting from an ADR, derive from the ADR title. If the user's request provides no capability or ADR reference (ignoring flags like `--review`, `--update`, and `--module`), ask the user via `ask_question` (or plain text) what capability they want to specify.

2. **Check for existing directory**: If `{spec-dir}/{capability-name}/` already exists, ask the user via `ask_question` (or plain text) whether to update the existing spec or choose a different name. If updating: read both the existing `spec.md` and `design.md` with `read_file` before making changes, then update both files maintaining alignment between them.

3. **Determine the next SPEC number**: Scan `{spec-dir}` via `run_command` (`find` or `rg`) for existing `spec.md` files, find the highest SPEC number used, and increment. SPEC numbers are formatted as `SPEC-XXXX` (e.g., `SPEC-0001`). Start at `SPEC-0001` if none exist. **IMPORTANT**: The prefix is `SPEC-`, NOT `RFC-`. Do not confuse spec numbering with RFC 2119 (which is a language standard for requirements keywords).

3a. **qmd-aware edge pre-search** (v5.0.0+):

   <!-- Governing: ADR-0024 (qmd as hard dependency), SPEC-0019 REQ "qmd-Smart Authoring Skills" -->

   Before drafting, qmd-search the existing spec corpus to find related prior specs whose IDs SHOULD appear in the new spec's frontmatter as `requires`, `extends`, or `supersedes` edges. Also search ADRs to identify which ADRs the new spec should declare it `implements`.

   1. Construct a hybrid query per `{plugin-root}/references/qmd-helpers.md` § "Hybrid Retrieval":
      - `lex`: capability name + key technologies/concepts
      - `vec`: a one-sentence framing of what the new spec covers
      - `intent: "sdd-spec — find related prior specs and governing ADRs to suggest as frontmatter edges"`
      - `collections: ["{repo}-specs", "{repo}-adrs"]` (or per-module variants per `qmd-helpers.md` § "This-Repo Collection Identification")
      - `limit: 8`, `minScore: 0.3`

   2. Classify each result above the threshold:
      - **requires** (spec → spec): the new spec depends on capability the matched spec provides
      - **extends** (spec → spec): the new spec is a behavioral extension of the matched spec
      - **supersedes** (spec → spec): the new spec replaces the matched spec
      - **implements** (spec → ADR): the new spec realizes the matched ADR's decision

   3. Surface candidate edges via `ask_question` (or a plain-text numbered list) BEFORE writing the file. Show each with the matched artifact's ID, title, and proposed edge classification. Options for each: "Include as `{edge}`", "Include as different edge", "Skip".

   4. If qmd returns zero results above the threshold, proceed without surfacing edge suggestions and emit: "No related specs or ADRs found — drafting from scratch."

   5. On qmd unreachable / timeout per `qmd-helpers.md` § "Error Handling", surface the error and stop. Per ADR-0024, no fallback in v5.

4. **Choose drafting mode**: Check if the user's request contains `--review`.

   **Default (no `--review`)**: Single-agent mode. Research the codebase (read relevant files with `read_file`, search with `run_command` using `rg`/`find`, understand the current architecture), draft both `spec.md` and `design.md` directly, self-review against the architect's checklist in the Rules section, then write both files.

   **With `--review`**: Single-reviewer mode (do NOT invoke `swarm` unless the user explicitly requested `/swarm`).
   - Tell the user: "Drafting `spec.md` and `design.md` directly from our grill session and launching a lean architect reviewer subagent to review both. This takes a minute or two."
   - **Parent drafts both `spec.md` and `design.md` directly** (preserving Step 0 grill Q&A and confirmed Step 3a `qmd` edges — no separate spec-writer subagent dropping grill context). If converting from an ADR, read it first. Use `SPEC-XXXX` numbering, **not** `RFC-XXXX`.
   - Register **1** lean read-only reviewer via `define_subagent` (`Name: "sdd-spec-reviewer"`, `EnableWriteTools: false`, `EnableMCPTools: false`, `EnableSubagentTools: false`) and invoke via `invoke_subagent(..., TypeName: "sdd-spec-reviewer", Workspace: "inherit", Model: "inherit")`. If `define_subagent` reports `"sdd-spec-reviewer"` already exists in this session, reuse it directly instead of failing or dropping to self-review.
   - Pass both drafts (in the prompt or via `send_message`) to verify completeness, RFC 2119 compliance, `####` scenario format, `SPEC-XXXX` numbering (not `RFC-XXXX`), security/a11y/backend injection, and alignment. Run up to **2 revision rounds** via `send_message`; write to disk only after `"APPROVED"` (or after round 2 with noted concerns).
   - Update live progress via `update_focus` / `update_steps`. If subagents fail or are unavailable, fall back to single-agent self-review against the Rules checklist.

4b. **Optional call graph generation** (v5.1.0+):

   <!-- Governing: ADR-0033 (cgg call graph integration), SPEC-0034 REQ "Call Graph Generation Uses cgg With Filtering" -->

   After requirements are authored (Step 4) and before writing to disk (Step 5), ask the user whether to generate call graphs showing the current implementation scope.

   **Opt-in prompt**: Ask via `ask_question` (or plain text):

   > Generate call graphs showing current implementation scope? (yes / no / skip)

   Default to **no** on timeout or in batch/non-interactive mode. If the user answers **no** or **skip**, skip this step entirely — `spec.md` and `design.md` are written without an `## Implementation` section. No error, no deviation.

   **When user answers yes**:

   1. **Extract requirement keywords**: For each `### Requirement:` section heading in the drafted `spec.md`, extract the requirement name (text after `### Requirement:`). Apply the **From requirement keywords** filter derivation from `{plugin-root}/references/cgg-integration.md` § "Filter Derivation Strategy":
      - Lowercase and split on spaces/punctuation
      - Strip common stop words
      - Compose a regex alternation from remaining terms (e.g., `payment|processing|token|validation`)

   2. **Find implementing code files via qmd**: Search the `{repo}-code` collection (or `{repo}-{module}-code` in workspace mode) using the requirement keywords as query terms. This surfaces the file paths most likely to implement each requirement.

   3. **Invoke `scripts/sdd-cgg.py`** via `run_command` per `{plugin-root}/references/cgg-integration.md` § "cgg Invocation Pattern":
      ```bash
      python3 {plugin-root}/scripts/sdd-cgg.py <target-path> --filter "<filter-regex>" --timeout 30 --format json
      ```
      - Derive `--filter` by combining qmd file-path stems with requirement keyword terms per § "Filter Derivation Strategy" → "From qmd code matches"
      - `sdd-cgg.py` handles availability checks, subprocess timeout (30s, cross-platform), unsupported-language `warnings`, 20-node cap, and deterministic Mermaid normalization automatically; on any non-`"ok"` `status`, emit `error`/`warnings` and write `spec.md` without an `## Implementation` section
      - In workspace mode, scope `<target-path>` to the module directory per § "Workspace-Mode Scoping"

   5. **Build the `## Implementation` section**: Append to the in-memory `spec.md` draft (not yet on disk):

      ```markdown
      ## Implementation

      > Call graphs generated from current codebase. Re-run `sdd-spec --update SPEC-XXXX` after implementation to refresh.

      ### Requirement-to-Function Mapping

      **REQ "{Requirement Name}"**: functions `fn_a()` → `fn_b()` → `fn_c()`

      *(One line per requirement. List functions extracted from the call graph for that requirement's filter. If cgg returned no nodes for a requirement, omit that requirement's line rather than showing an empty entry.)*

      ### Call Graph

      <!-- Call graph: <filter used>, generated <date> -->
      ```mermaid
      graph TD
          ...
      %% Showing entry points + main flow; internal helpers omitted
      ```
      ```

   6. **Before/after for `--update`**: When running `sdd-spec --update SPEC-XXXX` and the existing `spec.md` already contains an `## Implementation` section, produce **side-by-side** Mermaid blocks labeled "Before" and "After":

      ```markdown
      ### Call Graph

      **Before** (prior to this update):

      <!-- Call graph: <prior filter>, generated <prior date> -->
      ```mermaid
      graph TD
          ... (preserved from prior run)
      ```

      **After** (current implementation scope):

      <!-- Call graph: <new filter>, generated <new date> -->
      ```mermaid
      graph TD
          ...
      ```
      ```

      Preserve the prior Mermaid block exactly as it appeared in the existing `spec.md`.

4c. **Consistency validation before writing**:

   Before writing either file, verify the drafts are internally consistent. Fix any failure before proceeding to Step 5 — each of these defects is cheap to catch at authoring time and expensive to discover later, because every downstream reference (requirement IDs, tracker issues, graph edges, cross-spec links) inherits it:

   1. **SPEC number match**: the SPEC number in the `spec.md` H1 (`# SPEC-XXXX: ...`) MUST match the number this run is authoring under. On a **new** spec that is the next sequential number determined in Step 3. On an **update** to an existing spec (the Step 2 update path) it is the number already in the file — an update MUST NOT renumber a spec, because every tracker issue, graph edge, and cross-spec reference already cites the old number. A mismatch on the new-spec path is typically a stale number carried over from a template seed or a draft renumbered after edge suggestions — reconcile it before the file exists on disk.
   2. **Frontmatter edge targets exist**: every artifact ID listed in the frontmatter edges (`implements`, `requires`, `extends`, `supersedes`) MUST resolve to an existing ADR or spec in `{adr-dir}`/`{spec-dir}`. An edge to a nonexistent artifact fails `sdd-graph validate` the moment it runs.
   3. **Relative links resolve**: every relative markdown link in both `spec.md` and `design.md` MUST point at a file that exists on disk, resolved against the linking file's directory. Check this mechanically via `run_command` (e.g., extract `](...)` targets that are relative paths and stat each) — hand-finished specs accumulate broken relative links that render silently in editors.

5. **Write both files** with `write_file` (or `edit_file` when updating):
   - `{spec-dir}/{capability-name}/spec.md` — include the user-confirmed frontmatter edges from Step 3a (per the canonical edge schema in `{plugin-root}/references/shared-patterns.md` § "Graph Edge Resolution")
   - `{spec-dir}/{capability-name}/design.md`

5a. **Tier 1 mutation update** (v5.0.0+):

   <!-- Governing: ADR-0026 (Tiered Index Freshness), SPEC-0019 REQ "Tier 1 Mutation-Aware Updates" -->

   After writing both files, trigger a narrow re-sync of `{repo}-specs` so the qmd index reflects the new artifacts. Use the canonical update pattern from `{plugin-root}/references/qmd-helpers.md` § "Update Patterns" → "Narrow update". Synchronous and silent on success. On failure, append a one-line warning to the report ("Index refresh failed for `{repo}-specs` — run `sdd-index update` manually") but report the spec creation itself as successful.

   Then check the collection's context blurb for drift per `{plugin-root}/references/qmd-helpers.md` § "Update Patterns" → "The update maintains the index, not the context". `qmd update` refreshes the index only, so a context enumerating a spec range or theme list no longer covers what was just written. Warn in one line if it has drifted; do not rewrite it silently.

6. **Clean up** any spawned subagents when done (if `--review` was used) via `manage_subagents`.

7. **Summarize** what happened (files created, spec documented, review outcome).

8. **Suggest sprint planning**: After the spec is written, suggest: "To break this spec into trackable issues, run `sdd-plan SPEC-XXXX`."

9. **Project memory file integration**: Check if this is the first spec (i.e., `{spec-dir}` was just created or contains only this new directory). If so:
   - Check the active memory file at the module root (or project root for single-module projects) in read order: `AGENTS.md`, `GEMINI.md`, then `CLAUDE.md`
   - If one exists, check if it already references the spec directory
   - If no reference exists, ask the user in plain text: "I can add an Architecture Context section to your `{memory-file}` so future sessions know about your specs. Shall I?"
   - If the user says yes, append an `## Architecture Context` section with `- Specifications are in {spec-dir}` using `edit_file`
   - If no memory file exists, suggest running `sdd-init` to create `AGENTS.md`

### Subagent Handoff Protocol (only for `--review` mode)

Follow the parent-as-drafter handoff protocol from `{plugin-root}/references/shared-patterns.md` § "Team Handoff Protocol", using `define_subagent` + `invoke_subagent` (`TypeName: "sdd-spec-reviewer"`, `Workspace: "inherit"`, `Model: "inherit"`) and `send_message`. The parent drafts both `spec.md` and `design.md` with full Step 0 grill context; the single lean architect reviewer checks both against the Rules checklist below for up to 2 revision rounds.

## Web-Facing Detection and Security Injection

<!-- Governing: ADR-0018 (Security-by-Default), SPEC-0016 REQ "Mandatory Security Section in Web Specs" -->

Before writing the spec, determine whether the capability is **web-facing**. A spec is web-facing if ANY of the following are true:

- It defines or modifies HTTP endpoints (REST API, GraphQL, gRPC-web, etc.)
- It involves web server routes or middleware
- It includes browser-rendered UI (HTML templates, HTMX, SPAs)
- It describes an API consumed over HTTP/HTTPS
- The capability name or description references: API, dashboard, webhook, web, HTTP, endpoint, route, server, frontend, UI, portal, gateway

A spec is **NOT web-facing** if it exclusively involves: CLI tools, internal libraries, batch/cron jobs, data migrations, background workers, message queue consumers, or purely offline processing.

### When the spec IS web-facing

You MUST inject a **## Security Requirements** section into `spec.md`, placed after the functional `## Requirements` section. This section MUST cover all six topics below. Use the template in the "Security Requirements Section Template" below.

Each topic MAY be satisfied one of two ways: written inline, or by an **explicit reference to a governing artifact** (an ADR or spec) that already fixes that topic project-wide — provided the reference names the artifact (e.g., "per [ADR-0010] §2") and that artifact genuinely governs the surfaces this spec touches. Prefer the reference form when the project has a security-posture ADR: restating the same six paragraphs in every web-facing spec is how copies drift apart and the baseline silently rots. Topics with no governing artifact, and anything this spec changes about the baseline, MUST be written inline.

You MUST also apply **auth-by-default**: when generating endpoint tables or lists, every endpoint MUST default to "Auth: Required". Any endpoint the spec author wants to be public MUST be listed as "Auth: Public" with an explicit justification (e.g., "Health check — required for load balancer probes"). Do NOT leave any endpoint without an auth designation.

### When the spec is NOT web-facing

Do NOT inject the Security Requirements section. Proceed with the standard spec template only.

## Security Requirements Section Template

Read the Security Requirements template from `{plugin-root}/skills/sdd-spec/references/security-requirements-template.md` with `read_file` and inject it into the spec after the functional requirements. The template covers all six required topics: authentication, rate limiting, security headers, request body size limits, CSRF protection, and redirect validation.

The template writes every topic inline. Where a governing artifact already fixes a topic (per the two-ways rule above), replace that topic's body with the citation rather than deleting the topic — the six headings stay, so an uncovered topic is visible as an empty one instead of disappearing:

```markdown
- **CSRF protection**: Per [ADR-0010](../../adrs/ADR-0010-security-posture.md) §3 — double-submit cookie on all state-changing routes. No deviation in this capability.
```

## UI-Facing Detection and Accessibility Injection

<!-- Governing: ADR-0019 (Frontend Quality Standards), SPEC-0016 REQ "Accessibility Requirements for UI Specs" -->

Before writing the spec, determine whether the capability is **UI-facing**. A spec is UI-facing if ANY of the following are true:

- It involves HTML templates or server-rendered pages (Go `html/template`, Django, Rails, Jinja, etc.)
- It includes browser-rendered UI or interactive frontend components
- It uses HTMX, Alpine.js, or other frontend interaction libraries
- It defines modals, dialogs, forms, dashboards, or other interactive UI elements
- The capability name or description references: UI, dashboard, frontend, template, page, form, modal, dialog, widget, component

A spec is **NOT UI-facing** if it exclusively involves: API-only backends consumed by other services, CLI tools, batch/cron jobs, data migrations, background workers, message queue consumers, internal libraries, or purely offline processing.

**Note:** A spec can be both web-facing AND UI-facing (e.g., a web dashboard with HTTP endpoints). When both apply, inject BOTH the Security Requirements section and the Accessibility Requirements section.

### When the spec IS UI-facing

You MUST inject an **## Accessibility Requirements** section into `spec.md`, placed after the functional `## Requirements` section (and after the Security Requirements section if both apply). This section MUST cover all six topics below. Use the template in the "Accessibility Requirements Section Template" below **verbatim** — it is deliberately compact. Do NOT expand it with the full checklist: that lives once in `{plugin-root}/references/accessibility-requirements.md`, and a project with dozens of UI specs was found carrying the same 42-line block in every one of them.

### When the spec is NOT UI-facing

Do NOT inject the Accessibility Requirements section. Proceed with the standard spec template only.

## Accessibility Requirements Section Template

```markdown
## Accessibility Requirements

This spec involves user-facing UI. The following are MANDATORY for every UI component this spec produces, per WCAG 2.1 AA:

- **WCAG 2.1 AA compliance** — the minimum conformance target
- **ARIA landmarks** — `role="banner"`, `role="navigation"`, `role="main"`, `role="contentinfo"` on page-structure elements
- **`aria-label` on icon-only controls** — every button or link with no visible text label
- **`aria-live` regions for dynamic content** — `polite` for routine updates, `assertive` for critical status changes (HTMX swaps, auto-refresh panels, real-time status)
- **Keyboard navigation** — logical tab order, Enter/Space activation, Escape to dismiss, arrow keys within composite widgets
- **Focus management in modals and dialogs** — trap focus while open, move focus to the first focusable element on open, return it to the trigger on close

The full checklist behind each line is the SDD plugin's `references/accessibility-requirements.md`; this section is the normative summary and is not expanded inline.
```

## Backend Quality Detection and Guidelines Injection

<!-- Governing: ADR-0020, SPEC-0016 REQ "Go Code Quality Guidelines" -->

Before writing the spec, determine whether the capability involves **backend quality concerns**. Detect backend projects by examining the codebase for indicators:

### Detection Signals

A spec involves backend quality concerns if ANY of the following are true:

- **Concurrency**: The capability involves parallel workers, async tasks, threads, coroutines, background jobs, worker pools, fan-out/fan-in patterns, or concurrent request handling
- **Error handling**: The capability involves service boundaries, external API calls, database operations, file I/O, network requests, or any operation that can fail at runtime
- **Database interactions**: The capability involves queries, migrations, transactions, connection pooling, or ORM usage
- **Backend manifests**: The project contains backend manifests (`go.mod`, `requirements.txt`, `Cargo.toml`, `pom.xml`, `build.gradle`, `Gemfile`, `mix.exs`, `Package.swift`, `composer.json`, or similar)

A spec does NOT involve backend quality concerns if it exclusively involves: static documentation, pure frontend UI (no backend logic), CSS/styling, or purely declarative configuration.

### When Backend Quality Concerns Are Detected

Inject the relevant subsections below into the spec's `## Requirements` section as additional requirements. Only inject subsections that match the detected signals — do not inject all subsections for every backend spec.

#### When Error Handling Is Involved

Inject error handling guidelines as a requirement:

```markdown
### Requirement: Error Handling Standards

All error-producing operations MUST follow structured error handling:

- Errors MUST be wrapped with contextual information at each layer boundary (e.g., "failed to create user: database insert failed: connection refused")
- Sentinel errors MUST be defined for domain-specific failure modes that callers need to distinguish programmatically
- Silent error swallowing MUST NOT occur — every error MUST be either returned to the caller, logged with sufficient context, or explicitly handled with a documented reason for suppression
- Structured logging MUST be used for error reporting (key-value pairs, not string interpolation)
```

#### When Concurrency Is Involved

Inject concurrency guidelines as a requirement:

```markdown
### Requirement: Concurrency Safety

All concurrent operations MUST follow safe concurrency patterns:

- Context propagation MUST be used for cancellation and timeout signaling across all concurrent boundaries (parent tasks, worker pools, background jobs)
- Worker lifecycle MUST be explicitly managed — all workers MUST have clean startup and graceful shutdown sequences
- Race safety MUST be ensured — shared mutable state MUST be protected by appropriate synchronization primitives or eliminated via message passing
- Concurrent tests MUST be run with race detection enabled in CI
```

#### When Database Interactions Are Involved

Inject database guidelines as a requirement:

```markdown
### Requirement: Database Operation Standards

All database operations MUST follow structured data access patterns:

- Transactions MUST be used for multi-step mutations that require atomicity
- Connection lifecycle MUST be explicitly managed — connections MUST be returned to the pool after use, with timeouts configured
- Query parameters MUST use parameterized queries — string interpolation in queries MUST NOT occur
```

### When Backend Quality Concerns Are NOT Detected

Do NOT inject backend quality requirements. Proceed with the standard spec template only.

## Auth-by-Default in Endpoint Tables

<!-- Governing: ADR-0018 (Security-by-Default), SPEC-0016 REQ "Auth-by-Default" -->

When a web-facing spec includes an endpoint table or endpoint list, you MUST apply auth-by-default:

1. Every endpoint defaults to **"Auth: Required"**
2. If the spec author identifies endpoints that should be public, mark them as **"Auth: Public"** and require a justification
3. Justifications MUST be specific (e.g., "Health check — load balancer requires unauthenticated access"), not generic (e.g., "public endpoint")

Example endpoint table with auth-by-default:

```markdown
| Method | Path | Auth | Description |
|--------|------|------|-------------|
| GET | /api/items | Required | List items |
| POST | /api/items | Required | Create item |
| GET | /health | Public | Health check — required for load balancer probes |
| GET | /login | Public | Login page — must be accessible to unauthenticated users |
```

## spec.md Template

```markdown
---
status: draft
date: {YYYY-MM-DD}
# Optional graph edges (per ADR-0023 / SPEC-0018). All fields are lists of artifact IDs.
# Only include the fields that apply; omit unused fields entirely. Forward-only:
# inverse edges (governed-by, implemented-by, depended-on-by, etc.) are derived by
# sdd-graph at build time and MUST NOT be authored.
# implements: [ADR-XXXX]              # ADRs this spec realizes
# requires: [SPEC-XXXX]               # capability dependency on another spec
# extends: [SPEC-XXXX]                # behavioral extension of another spec
# supersedes: [SPEC-XXXX]             # hard replacement; target moves to status: deprecated
---

# SPEC-XXXX: {Capability Title}

## Graph Edges

<!-- Mirrors the frontmatter edges -- regenerate this section whenever edges change.
     One bullet per edge target, naming the edge verb. Omit the entire section when
     the spec declares no edges.

     NOT named "Related Artifacts": sdd-docs appends a generated section under
     exactly that heading (the mini-DAG, per ADR-0023), and two H2s with the same
     text give the rendered page duplicate anchors and a doubled TOC entry.

     Link targets are relative to this file. The paths below assume the default
     layout (specs at {spec-dir}/{capability}/spec.md, ADRs at docs/adrs/); resolve
     them against the actual {adr-dir}/{spec-dir} from Step 0a when they differ. -->

- **Implements:** [ADR-XXXX](../../../adrs/ADR-XXXX-title.md) — {the decision this spec realizes}
- **Requires:** [SPEC-XXXX](../capability/spec.md) — {the capability this spec depends on}

## Overview

{Brief description of what this capability does and why it exists. If derived from an ADR, reference it here (e.g., "See ADR-0003").}

## Requirements

### Requirement: {Descriptive Name}

{Description using RFC 2119 keywords. Every normative statement MUST use SHALL, MUST, MUST NOT, SHOULD, SHOULD NOT, MAY, REQUIRED, RECOMMENDED, or OPTIONAL per RFC 2119.}

#### Scenario: {Scenario Name}

- **WHEN** {precondition or trigger}
- **THEN** {expected outcome}

#### Scenario: {Another Scenario}

- **WHEN** {precondition or trigger}
- **THEN** {expected outcome}

### Requirement: {Another Requirement}

{Description with RFC 2119 keywords.}

#### Scenario: {Scenario Name}

- **WHEN** {precondition or trigger}
- **THEN** {expected outcome}
```

**Note:** For web-facing specs, append the Security Requirements section (from the template above) after the functional requirements. For UI-facing specs, append the Accessibility Requirements section after the functional requirements (and after Security Requirements if both apply).

## design.md Template

```markdown
# Design: {Capability Title}

## Context

{Background, current state, constraints, stakeholders. Reference the spec and any related ADRs.}

## Goals / Non-Goals

### Goals
- {goal 1}
- {goal 2}

### Non-Goals
- {non-goal 1}
- {non-goal 2}

## Decisions

### {Decision 1 Title}

**Choice**: {what was decided}
**Rationale**: {why this over alternatives}
**Alternatives considered**:
- {alternative A}: {why rejected}
- {alternative B}: {why rejected}

### {Decision 2 Title}

**Choice**: {what was decided}
**Rationale**: {why}

## Architecture

{High-level architecture description. MUST include at least one Mermaid diagram.}

```mermaid
{Mermaid diagram: flowchart TD / flowchart LR with subgraphs for system architecture, sequenceDiagram for flows, stateDiagram-v2, classDiagram, or erDiagram for data models.}
```

## Risks / Trade-offs

- **{Risk 1}** → {Mitigation}
- **{Risk 2}** → {Mitigation}

## Migration Plan

{Steps to deploy, rollback strategy if applicable. Omit if greenfield.}

## Open Questions

- {question 1}
- {question 2}
```

## Rules

- You MUST ALWAYS create or update BOTH `spec.md` AND `design.md` together -- never one without the other
- When ANY change is made to `spec.md`, `design.md` MUST be reviewed and updated where requirements have changed the architecture, decisions, or rationale -- and vice versa. Both files MUST remain consistent with each other at all times.
- `spec.md` MUST use RFC 2119 language (SHALL, MUST, MUST NOT, SHOULD, SHOULD NOT, MAY, REQUIRED, RECOMMENDED, OPTIONAL) for ALL normative requirements
- `spec.md` MUST use spec numbering: `SPEC-XXXX` (sequential, zero-padded to 4 digits). NEVER use `RFC-XXXX` -- "RFC 2119" refers to the requirements language standard, NOT the spec numbering scheme
- When the spec declares frontmatter edges, `spec.md` MUST carry a `## Graph Edges` section immediately after the H1 that mirrors them -- one bullet per edge target naming the edge verb (`Implements` / `Requires` / `Extends` / `Supersedes`) and linking the target. The heading MUST NOT be `Related Artifacts`: `sdd-docs` appends a generated mini-DAG section under that exact heading, and a second H2 with the same text gives every rendered spec page duplicate anchors and a doubled TOC entry. Frontmatter is machine-readable; this section is the human-readable rendering, so readers of the raw or rendered page see the graph without parsing YAML. On ANY update that changes edges, the section MUST be regenerated in the same pass -- a stale section is a lie about the graph. Omit the section entirely when there are no edges
- Scenarios MUST use exactly 4 hashtags (`####`) -- using 3 hashtags or bullets will cause silent failures in downstream tooling
- Every requirement MUST have at least one scenario
- `design.md` focuses on HOW and WHY -- architecture and rationale, not line-by-line implementation details
- Self-review (default) or architect review (`--review`) MUST check for:
  - RFC 2119 compliance (every normative statement uses the proper keywords)
  - Scenario format correctness (exactly `####` level headings with WHEN/THEN)
  - Completeness of both documents
  - Alignment between spec requirements and design decisions
  - **Security section present for web-facing specs** (Governing: ADR-0018, SPEC-0016)
  - **Auth-by-default applied to all endpoint tables** (Governing: ADR-0018, SPEC-0016)
  - **Accessibility section present for UI-facing specs** (Governing: ADR-0019, SPEC-0016)
  - SPEC number consistency: the H1's `SPEC-XXXX` matches the number this run is authoring under (Step 3's next number on a new spec; the file's existing number on an update — an update never renumbers), and no stale spec number appears anywhere in either file
  - Every frontmatter edge target (`implements`/`requires`/`extends`/`supersedes`) resolves to an existing artifact
  - Every relative markdown link in both files resolves to an existing file
  - `design.md` retains its `## Open Questions` section (an explicit "None currently" is acceptable; silently dropping the section loses the designated home for unresolved questions)
- If converting from an ADR, reference the ADR number in the spec's Overview section
- `design.md` MUST include at least one Antigravity-supported Mermaid architecture diagram (`flowchart TD` / `flowchart LR` with subgraphs for system architecture, `sequenceDiagram` for flows, `stateDiagram-v2`, `classDiagram`, or `erDiagram` for data models).
- When implementing code governed by this spec, agents MUST leave governing comments per `{plugin-root}/references/shared-patterns.md` § "Governing Comment Format": `// Governing: ADR-XXXX (desc), SPEC-XXXX REQ "Requirement Name"`
- For web-facing specs: MUST inject the Security Requirements section covering authentication, rate limiting, security headers, body size limits, CSRF protection, and redirect validation (Governing: ADR-0018, SPEC-0016 REQ "Mandatory Security Section in Web Specs")
- For web-facing specs: MUST apply auth-by-default — every endpoint defaults to "Auth: Required"; public endpoints need "Auth: Public" with explicit justification (Governing: ADR-0018, SPEC-0016 REQ "Auth-by-Default")
- MUST NOT inject the Security Requirements section for non-web specs (CLI tools, libraries, batch jobs, data migrations, background workers)
- For UI-facing specs: MUST inject the Accessibility Requirements section covering WCAG 2.1 AA, ARIA landmarks, `aria-label` on icon-only controls, `aria-live` for dynamic content, keyboard navigation, and focus management (Governing: ADR-0019, SPEC-0016 REQ "Accessibility Requirements for UI Specs")
- MUST NOT inject the Accessibility Requirements section for non-UI specs (API-only, CLI, batch jobs, background workers, internal libraries)
- **v5.0.0+**: MUST run qmd-aware edge pre-search per Step 3a — surface candidate `requires`/`extends`/`supersedes`/`implements` edges to the user before drafting (`ask_question` or a plain-text numbered list). The user's confirmed edges land in the new spec's frontmatter (Governing: ADR-0024, SPEC-0019 REQ "qmd-Smart Authoring Skills")
- **v5.0.0+**: MUST trigger Tier 1 `{repo}-specs` re-sync after writing both files per Step 5a — best-effort, silent on success (Governing: ADR-0026, SPEC-0019 REQ "Tier 1 Mutation-Aware Updates")
- MUST check the `{repo}-specs` context blurb for drift after the Tier 1 re-sync per Step 5a — the re-sync maintains the index only, and a stale context is asserted to every consumer on every query
- **v5.0.0+**: On qmd unreachable / timeout during the edge pre-search, MUST surface the error and stop — never fall back to "draft without edge suggestions" (per ADR-0024)
- For backend specs with error handling: MUST inject error wrapping, sentinel errors, no silent swallowing, and structured logging requirements (Governing: SPEC-0016 REQ "Go Code Quality Guidelines")
- For backend specs with concurrency: MUST inject context propagation, worker lifecycle, race safety, and race detection CI requirements (Governing: SPEC-0016 REQ "Go Code Quality Guidelines")
- For backend specs with database interactions: MUST inject transaction, connection lifecycle, and parameterized query requirements
- ALL backend quality guidelines MUST be language-agnostic — use "structured logging" not "slog", "error wrapping" not "%w", "project manifest" not "go.mod", "parallel workers" not "goroutines"
- MUST NOT inject backend quality requirements for non-backend specs (static docs, pure frontend, CSS, declarative config)
- **v5.1.0+ call graph (opt-in)**: MUST ask "Generate call graphs showing current implementation scope? (yes / no / skip)" AFTER requirements are drafted and BEFORE writing files (Step 4b), via `ask_question` or plain text. Default to **no** on timeout or in batch mode (Governing: ADR-0033, SPEC-0034 REQ "Call Graph Generation Uses cgg With Filtering")
- **v5.1.0+ call graph (opt-in)**: When user answers yes, MUST probe for cgg availability before invoking; if unavailable, surface the one-line notice from `{plugin-root}/references/cgg-integration.md` § "Availability Check" and write `spec.md` without `## Implementation` section — no hard failure (Governing: ADR-0033, SPEC-0034)
- **v5.1.0+ call graph (opt-in)**: When generating, MUST derive `--filter` from requirement keywords per `{plugin-root}/references/cgg-integration.md` § "Filter Derivation Strategy" → "From requirement keywords"; MUST apply 20-node cap and Mermaid normalization per that reference; MUST handle all exit codes and degradation cases (Governing: SPEC-0034 REQ "Call Graph Generation Uses cgg With Filtering")
- **v5.1.0+ call graph (opt-in)**: The `## Implementation` section MUST list each requirement name alongside the functions from the call graph in the format: `**REQ "{name}"**: functions \`fn_a()\` → \`fn_b()\` → \`fn_c()\`` (Governing: SPEC-0034)
- **v5.1.0+ call graph (opt-in)**: When user answers no or skip, MUST write `spec.md` without `## Implementation` section; MUST NOT produce any error or deviation from normal workflow (Governing: SPEC-0034)
- **v5.1.0+ call graph (opt-in)**: When `sdd-spec --update SPEC-XXXX` is used and existing `spec.md` already has `## Implementation`, MUST produce side-by-side "Before" / "After" Mermaid blocks preserving the prior block exactly as it appeared (Governing: SPEC-0034)
- **v5.1.0+ call graph (opt-in)**: MUST NOT produce unfiltered call graphs by default; `--unfiltered` escape hatch is only available when explicitly passed (Governing: SPEC-0034 REQ "Call Graph Generation Uses cgg With Filtering")

## Graph Edge Frontmatter (per ADR-0023 / SPEC-0018)

<!-- Governing: ADR-0023 (Frontmatter DAG and /sdd:graph Skill), SPEC-0018 REQ "Frontmatter Edge Schema" -->

Specs MAY declare relationships to other artifacts via optional frontmatter fields. All edge fields MUST be lists of artifact IDs. All edge fields are OPTIONAL — a spec with no declared edges is valid.

| Field | Meaning | Example |
|-------|---------|---------|
| `implements` | ADRs this spec realizes | `implements: [ADR-0009, ADR-0011]` |
| `requires` | Capability dependency on another spec | `requires: [SPEC-0007]` |
| `extends` | Behavioral extension of another spec | `extends: [SPEC-0007]` |
| `supersedes` | Hard replacement — referenced spec moves to status `deprecated` | `supersedes: [SPEC-0XXX]` |

**Forward-only convention.** Only forward edges are authored. Reverse edges (`governed-by`, `implemented-by`, `depended-on-by`, `extended-by`) are derived by `sdd-graph` at build time and MUST NOT appear in frontmatter — the graph builder will reject them with a warning. See `{plugin-root}/references/shared-patterns.md` § "Graph Edge Resolution" for the full forward→inverse derivation table.

**Cross-module edges (workspace mode).** When referencing artifacts in another module, use the quoted `[module]/ID` syntax: `requires: ["[shared-lib]/SPEC-0001"]`. The unquoted form `[[shared-lib]/SPEC-0001]` parses as YAML nested lists and will be rejected.

**`status` and `date` fields.** The frontmatter `status` field uses the spec status enum (`draft | review | approved | implemented | deprecated`); see `sdd-status` for transitions. The `date` field (YYYY-MM-DD) is consumed by `sdd-list` and `sdd-docs` for sorting and display.

**When to add edges.** Add edges as relationships become structural — typically when a spec realizes an ADR (always declare `implements`), depends on another capability (`requires`), or extends an existing spec (`extends`). Backfilling existing specs is supported via `sdd-graph backfill`.
