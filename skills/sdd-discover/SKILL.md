---
name: sdd-discover
description: Discover implicit architectural decisions and spec-worthy subsystems in an existing codebase without creating files. Use when the user asks to discover architecture, find what decisions exist in the code, bootstrap ADRs, or reverse-engineer design artifacts from code. Do NOT use for meta or documentation questions asking what sdd-discover outputs or how it works.
---

# Discover Implicit Architecture

> **Antigravity runtime.** This skill is native to Google Antigravity. Resolve `{plugin-root}` two directories up from this `SKILL.md` and consult `{plugin-root}/references/antigravity-runtime.md` for tool mappings, project memory file order (`AGENTS.md`, `GEMINI.md`, then `CLAUDE.md`), and subagent conventions. Load only the named `##` heading when a step cites `shared-patterns.md § "Section"`. Extract any scope and `--flags` from the user's request; when none are provided, follow this skill's documented no-argument path.

Explore an existing codebase to discover implicit architectural decisions and specification-worthy subsystems. Produces a suggestion report -- does NOT create any files.

## Process

<!-- Governing: ADR-0016 (Workspace Mode), SPEC-0014 REQ "Artifact Path Resolution" -->

0. **Resolve artifact paths**: Follow the **Artifact Path Resolution** pattern from `{plugin-root}/references/shared-patterns.md` § "Artifact Path Resolution" to determine the ADR, spec, and optional PRD directories. If the user's request contains `--module <name>`, resolve paths relative to that module; otherwise, in a workspace, aggregate across all modules. The resolved directories are `{adr-dir}`, `{spec-dir}`, and `{prd-dir}` (default `docs/prds/`, per ADR-0036).

1. **Parse the scope**: Extract the optional scope from the user's request.
   - A directory path: `src/auth/` -- limit analysis to that subtree
   - A domain keyword: `auth`, `api`, `data` -- limit by semantic relevance
   - If omitted, analyze the entire project (or module if `--module` is set)

2. **Validate the scope** (if provided):
   - For directory paths: verify the path exists (using `run_command`). If not, report: "Scope not found: `{scope}`. Provide a valid directory path or omit the scope to analyze the entire project."

2a. **Tier 3 staleness check** (v5.0.0+):

   <!-- Governing: ADR-0026 (Tiered Index Freshness), SPEC-0019 REQ "Tier 3 Staleness Threshold for Consumer Skills" -->

   On entry, check the `qmd` index's last-modified timestamp for this repo's collections (use the exact-prefix match algorithm from `{plugin-root}/references/qmd-helpers.md` § "This-Repo Collection Identification"). If no collections exist for this repo, stop and tell the user to run `sdd-index` first. If older than the configured staleness threshold (default 120m, set in the project memory file `AGENTS.md`, `GEMINI.md`, or `CLAUDE.md` under `### SDD Configuration` → `#### Index Freshness` → `**Staleness Threshold**`), trigger a silent `qmd update` via `run_command` first and emit a one-line note in the report header: `Index was {age} stale — refreshed before running.` On fresh, proceed silently.

3. **Index existing design artifacts (lightweight)**:
   - Because Step 5a runs `qmd`-based semantic duplicate suppression over `{repo}-adrs` (and `{repo}-specs` when indexed), **avoid full-corpus reads** here.
   - List `{adr-dir}/ADR-*.md` via `run_command` (`find`) and read only each file's YAML frontmatter + H1 title / short summary (e.g., first ~20 lines with `read_file`) to build the initial exclusion list. Deep-read an ADR's full body only if Step 5/5a flags a partial overlap.
   - List `{spec-dir}/*/spec.md` via `run_command` (`find`), validate spec pairing per `{plugin-root}/references/shared-patterns.md` § "Spec Pairing Validation", and read only each file's frontmatter + H1 title / brief overview.
   - If `{prd-dir}` exists (optional per ADR-0036), also list `{prd-dir}/PRD-*.md` and read only each file's frontmatter + H1 title so already-captured product intent is excluded from suggestions. If `{prd-dir}` does not exist, skip silently.
   - If no artifact directories exist, note that no existing artifacts were found (expected for first-time discovery).

4. **Analyze the codebase** across four categories. Use `invoke_subagent` with built-in **`TypeName: "research"`**, **`Model: "flash"`**, and **`Workspace: "inherit"`** to spawn four parallel research subagents — one per category. Built-in `research` is Antigravity's read-only research subagent (suitable for codebase exploration; not for tracker CLI workflows like `gh`/`glab`/`tea`). Each subagent should return only a concise list of findings with evidence (not raw file contents). Track progress with `update_focus` and release completed subagents with `manage_subagents`. If subagent spawning is unavailable or fails, run the four category analyses sequentially inline — same checklists, same findings format — and keep only each category's findings list in context (not the raw file reads) before starting the next category.

   **Subagent 1 -- Dependency & Framework Analysis**:
   - Scan for project manifests (e.g., `package.json`, `requirements.txt`, `pyproject.toml`, `Cargo.toml`, `Gemfile`, `pom.xml`, `build.gradle`, `composer.json`, and other ecosystem-specific files).
   - Read dependency lists and identify major framework/library choices
   - Look for lock files to confirm actively used dependencies
   - Identify technology choices that represent architectural decisions (e.g., "chose Next.js over Remix", "chose PostgreSQL over MongoDB", "chose REST over GraphQL")

   **Subagent 2 -- Architectural Pattern Analysis**:
   - Examine code structure for API patterns (REST controllers, GraphQL resolvers, gRPC services)
   - Look for data access patterns (ORM usage, repository pattern, direct queries)
   - Identify authentication/authorization patterns (JWT, sessions, OAuth)
   - Detect state management patterns (Redux, Context, Zustand, etc.)
   - Look for messaging/event patterns (queues, pub/sub, event emitters)
   - Identify error handling and logging patterns

   **Subagent 3 -- Project Structure & Boundary Analysis**:
   - Examine top-level directory layout and module organization
   - Identify subsystem boundaries (directories with cohesive responsibility)
   - Look for monorepo patterns (workspaces, packages/)
   - Identify API surface boundaries (routes, endpoints, public interfaces)
   - Detect data model boundaries (schema files, migration directories, model definitions)
   - Look for clear module interfaces that suggest spec-worthy subsystems

   **Subagent 4 -- Configuration & Infrastructure Analysis**:
   - Scan for Docker/container configuration (Dockerfile, docker-compose.yml, .containerignore)
   - Look for CI/CD configuration (.github/workflows/, .gitlab-ci.yml, Jenkinsfile)
   - Check for infrastructure-as-code (Terraform, CloudFormation, Pulumi)
   - Examine environment configuration (.env.example, config files)
   - Identify deployment targets and hosting decisions
   - Look for monitoring/observability configuration

5. **Merge and deduplicate findings**:
   - Combine results from all four subagents
   - Group related findings (e.g., "chose Express" and "REST API pattern" both relate to the API layer)
   - Remove findings that overlap with existing ADRs, specs, or (when `{prd-dir}` exists) PRDs from step 3
   - For partial overlaps, note what the existing artifact covers and what remains undocumented

5a. **qmd-aware duplicate suppression** (v5.0.0+):

   <!-- Governing: ADR-0024 (qmd as hard dependency), SPEC-0019 REQ "qmd-Smart Drift Skills" -->

   Step 5 already removes findings that overlap with the lightweight ADR/spec/PRD exclusion index from step 3. v5.0.0 adds a second-pass `qmd`-based check to catch near-duplicates that the header-level overlap check missed. Prefer connected Antigravity `qmd` MCP tools if loaded; otherwise invoke `qmd query --json` via `run_command`. For each remaining suggestion:

   1. Construct a `qmd` query per `{plugin-root}/references/qmd-helpers.md` § "Hybrid Retrieval" using the suggestion text:
      - `lex`: the candidate suggestion's title + key technologies/concepts
      - `vec`: the candidate suggestion's one-sentence rationale
      - `intent: "sdd-discover — rule out near-duplicates of existing decisions"`
      - `collections: ["{repo}-adrs"]` (plus `"{repo}-specs"` when indexed, matching Step 3; or per-module variants in workspace mode)
      - `limit: 5`, `minScore: 0.3`

   2. If the top result has `score >= 0.7` (semantic near-match threshold; configurable via `--similarity-threshold` flag, defaults to 0.7), suppress the suggestion. The matched ADR likely already covers it — surfacing the suggestion would be noise.

   3. Log every suppressed suggestion in the report's "Skipped (already documented)" section with the matched ADR ID, score, and a one-line note explaining the match. The user can review the suppressions to verify they were correct; if a suppression is wrong, they can re-run with `--similarity-threshold 0.85` (or higher) to be more conservative.

   On `qmd` unreachable / timeout per `qmd-helpers.md` § "Error Handling", surface the error and stop (instruct the user to fix `qmd` or run `sdd-index` if collections are missing). Per ADR-0024, the pre-v5 fallback ("just use the prose-overlap check") is gone in v5; the failure mode is "fix `qmd`, retry."

6. **Assign confidence levels** to each suggestion:
   - **High**: Explicit evidence in declarations or configuration (e.g., dependency in package.json, Dockerfile present)
   - **Medium**: Inferred from consistent code patterns across multiple files (e.g., repository pattern used in 5+ files)
   - **Low**: Inferred from limited evidence or indirect signals (e.g., a single config value suggesting a deployment target)

7. **Classify suggestions** into two categories:
   - **Suggested ADRs**: Implicit decisions where an alternative existed (technology choices, pattern choices, architectural trade-offs)
   - **Suggested Specs**: Subsystem boundaries with enough complexity to warrant formal specification (3+ files, clear interface, distinct responsibility)

7b. **Optional call graph enrichment** (v5.1.0+, `--with-graphs` flag):

   <!-- Governing: ADR-0033 (cgg call graph integration), SPEC-0034 REQ "cgg Skill Integration With /sdd:discover" -->

   This step only runs when the user's request contains `--with-graphs`. Without the flag, skip directly to Step 8 — existing behavior is fully preserved.

   For each proposed ADR from Step 7, invoke `scripts/sdd-cgg.py` directly (avoiding `sdd-search`'s 3 redundant `qmd` queries per ADR):

   1. **Derive filter regex**: From the ADR suggestion's decision title and evidence (technology, subsystem, pattern names), derive a regex alternation (`jwt|auth|middleware`) using **From requirement keywords** in `{plugin-root}/references/cgg-integration.md` § "Filter Derivation Strategy".

   2. **Determine scope**: If discovery is scoped to a directory (Step 1) or `--module <name>` was passed, set `<target-path>` to that directory per `{plugin-root}/references/cgg-integration.md` § "Workspace-Mode Scoping"; otherwise use the repo root.

   3. **Invoke `scripts/sdd-cgg.py`**: Run `python3 {plugin-root}/scripts/sdd-cgg.py <target-path> --filter "<filter-regex>" --timeout 30 --format json` via `run_command` and parse the JSON response.

   4. **Embed if available**: If `status == "ok"` and `mermaid` is non-null, embed the normalized Mermaid diagram in the ADR suggestion's `## Architecture Diagram` section in the discovery report, using the embedding format from `{plugin-root}/references/cgg-integration.md` § "Embedding in markdown":

      ````markdown
      <!-- Call graph: <filter used>, generated <YYYY-MM-DD> -->
      ```mermaid
      graph TD
          ...
      %% Showing entry points + main flow; internal helpers omitted
      ```
      ````

   5. **Graceful degradation**: If `sdd-cgg.py` returns any non-`"ok"` `status` (`"unavailable"`, `"timeout"`, `"error"`, `"all_skipped"`, `"empty"`), record the failure (emitting any `warnings`) and continue. After enriching all ADRs, if any call graphs could not be generated, add a single notice line at the top of the discovery report:

      ```
      Call graph enrichment unavailable for {N} of {total} suggested ADRs — cgg may not be installed or the codebase is too large. Install cgg with: cargo install cgg
      ```

      Never fail discovery because of `cgg` unavailability or errors.

8. **Produce the discovery report** using the output format below. Format local evidence and boundary file paths as clickable GitHub-style `file://` links (`[basename](file:///abs/path)` or `[basename](file:///abs/path#LNN)`). When running interactively in Antigravity with an active conversation `<Artifact Directory Path>` and the report is extensive (multiple suggestions or `--with-graphs` diagrams), write the full report to `<Artifact Directory Path>/sdd-discover-report.md` via `write_file` with `ArtifactMetadata: { UserFacing: true, RequestFeedback: false, Summary: "..." }` and output a concise chat summary (counts, top high-confidence suggestions, and clickable link to the Artifact). When no Artifact Directory is active (e.g., eval harness or non-artifact runs) or on empty results, output the full markdown report inline.

## Output Format

```
## Discovery Report

Analyzed {scope or "entire project"}: {N} files across {M} directories.
Found {X} suggested ADRs and {Y} suggested specs.
Existing artifacts: {A} ADRs, {B} specs (excluded from suggestions).

### Suggested ADRs

| # | Confidence | Decision | Evidence | Command |
|---|------------|----------|----------|---------|
| 1 | High | {short decision title} | {key evidence: files, deps, config} | `sdd-adr {description}` |
| 2 | Medium | {short decision title} | {key evidence} | `sdd-adr {description}` |

{For each suggestion, add a brief paragraph below the table:}

**1. {Decision title}**
{2-3 sentences explaining what was found, what the implicit decision is, and what alternatives likely existed.}
Evidence: [`file1`](file:///abs/path/file1), [`file2`](file:///abs/path/file2), `{config entry}`

### Suggested Specs

| # | Confidence | Subsystem | Boundary | Command |
|---|------------|-----------|----------|---------|
| 1 | High | {subsystem name} | {files/dirs that define it} | `sdd-spec {capability}` |
| 2 | Medium | {subsystem name} | {files/dirs} | `sdd-spec {capability}` |

{For each suggestion, add a brief paragraph below the table:}

**1. {Subsystem name}**
{2-3 sentences explaining the subsystem's responsibility, its boundaries, and why it warrants a formal spec.}
Boundary: `{dir1}/`, `{dir2}/`, [`key-file`](file:///abs/path/key-file)

### Already Documented

{List existing ADRs and specs that cover areas found in the codebase, confirming they are accounted for. Omit this section if no existing artifacts.}

- ADR-XXXX: {title} -- covers {what area}
- SPEC-XXXX: {title} -- covers {what area}

### Next Steps

Pick the suggestions you want to formalize:

{For each high-confidence suggestion, repeat the command:}
```
sdd-adr {description}
sdd-spec {capability}
```

Or prime your session with existing context first: `sdd-prime`
```

### Empty Results

If no suggestions are found:

```
## Discovery Report

Analyzed {scope or "entire project"}: {N} files across {M} directories.
No implicit architectural decisions or spec-worthy subsystems were identified.

This may indicate:
- The project is very small or early-stage
- The codebase uses highly conventional patterns that don't require explicit documentation
- A narrower scope might reveal more specific patterns: `sdd-discover src/`

### Next Steps
- Create your first ADR manually: `sdd-adr [description]`
- Create your first spec manually: `sdd-spec [capability]`
```

## Rules

- This skill is READ-ONLY on the project workspace -- it MUST NOT create, modify, or delete any repository files (writing an extensive report to the conversation's Antigravity Artifact Directory in Step 8 is allowed)
- This skill is always single-agent at the top level, but MUST use `invoke_subagent` (`TypeName: "research"`, `Model: "flash"`, `Workspace: "inherit"`) to spawn parallel read-only research subagents for the four analysis categories when subagents are available; without subagents, MUST run the four analyses sequentially inline, discarding raw file reads between categories
- Every suggestion MUST cite specific evidence from the codebase -- file paths, dependency declarations, configuration entries, or code patterns
- Suggestions MUST NOT be based on speculation or assumptions about code that was not read
- MUST build an exclusion list from existing ADRs, specs, and (when `{prd-dir}` exists) PRDs before producing suggestions — using lightweight header/title reads when Step 5a `qmd` dedup runs, avoiding unnecessary full-corpus reads
- MUST include a confidence level (High, Medium, Low) for every suggestion
- MUST include a ready-to-use `sdd-adr` or `sdd-spec` command for every suggestion
- The Command column MUST contain a complete, copy-paste-ready command with a descriptive argument
- Sort suggestions by confidence (High first, then Medium, then Low) within each section
- If the scope argument points to a nonexistent path, report the error and stop -- do NOT fall back to full-project analysis
- Do NOT suggest ADRs for trivial decisions (e.g., "chose npm over yarn" when only one package manager file exists with no evidence of evaluation)
- Do NOT suggest specs for directories with fewer than 3 files unless they represent a critical subsystem boundary
- Keep the report concise -- prefer fewer high-quality suggestions over many low-confidence ones
- Use `##` for the top-level heading and `###` for sections within the report
- **v5.0.0+**: MUST run Tier 3 staleness check on entry per Step 2a — `qmd update` if older than configured threshold (default 120m) (Governing: ADR-0026, SPEC-0019 REQ "Tier 3 Staleness Threshold for Consumer Skills")
- **v5.0.0+**: MUST run `qmd`-aware duplicate suppression per Step 5a — for each candidate suggestion, `qmd`-search `{repo}-adrs` (and `{repo}-specs` when indexed) for near-matches; if score ≥ 0.7 (configurable via `--similarity-threshold`), suppress and log to "Skipped (already documented)" section. The pre-v5 prose-overlap-only check is now first-pass; `qmd` is the second-pass net (Governing: ADR-0024, SPEC-0019 REQ "qmd-Smart Drift Skills")
- **v5.0.0+**: On `qmd` unreachable / timeout, MUST surface the error and stop. NEVER fall back to "just use the prose-overlap check" (per ADR-0024 — fallback paths were eliminated in v5)
- **v5.1.0+ (`--with-graphs`)**: When `--with-graphs` is set, MUST invoke `sdd-search "<keywords>" --output json` for each proposed ADR after Step 7 (Step 7b); MUST embed `call_graphs[0].mermaid` in the ADR's `## Architecture Diagram` when non-null; MUST degrade gracefully when `sdd-search` or `cgg` is unavailable — surface a one-line count notice and continue; MUST NOT fail discovery because of `cgg` unavailability (Governing: ADR-0033, SPEC-0034 REQ "cgg Skill Integration With /sdd:discover")
- **v5.1.0+ (`--with-graphs`)**: Without `--with-graphs`, Step 7b MUST be skipped entirely — existing `sdd-discover` behavior is unchanged (Governing: SPEC-0034 REQ "Must Not Break Existing Workflows")
