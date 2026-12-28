---
name: sdd-audit
description: Comprehensive audit of design artifact alignment across all six drift categories, with optional multi-agent review and scrum triage ceremony. Use when the user asks to audit the architecture, generate a full drift report, or run a thorough review of spec compliance and ADR adherence. Do NOT use for meta or documentation questions asking what sdd-audit or its modes (like --scrum or --review) do.
---

# Comprehensive Design Audit

> **Antigravity runtime.** This skill is native to Google Antigravity. Resolve `{plugin-root}` two directories up from this `SKILL.md` and consult `{plugin-root}/references/antigravity-runtime.md` for tool mappings, project memory file order (`AGENTS.md`, `GEMINI.md`, then `CLAUDE.md`), and subagent conventions. Load only the named `##` heading when a step cites `shared-patterns.md § "Section"`. Extract any scope and `--flags` from the user's request; when none are provided, follow this skill's documented no-argument path.

You are performing a deep, comprehensive audit of design artifact alignment across the project or a specified scope. This skill covers all six drift categories and produces a structured report with prioritized findings.

## Process

<!-- Governing: ADR-0016 (Workspace Mode), SPEC-0014 REQ "Artifact Path Resolution" -->

0. **Resolve artifact paths**: Follow the **Artifact Path Resolution** pattern from `{plugin-root}/references/shared-patterns.md` § "Artifact Path Resolution" to determine the ADR and spec directories. If the user's request contains `--module <name>`, resolve paths relative to that module; otherwise, in a workspace, aggregate across all modules. The resolved ADR directory is `{adr-dir}`, spec directory is `{spec-dir}`, and PRD directory is `{prd-dir}` (default `docs/prds/`, per ADR-0036).

   <!-- Governing: ADR-0016 (Workspace Mode), SPEC-0014 REQ "Cross-Module Aggregation" -->

   **Cross-module aggregation**: When in aggregate mode (no `--module`, workspace detected), iterate over all discovered modules and run the full audit analysis (steps 4–6) per module. Label every finding with its source module in the output tables (add a `Module` column). After per-module analysis, include a **Cross-Module Summary** section that aggregates finding counts per module and highlights any cross-module inconsistencies (e.g., one module's ADR contradicting another module's spec). When `--module` is provided, scope to that single module — no module labels needed. When in single-module mode (no workspace), operate normally.

   0a. **Resolve the project constitution**: Follow `{plugin-root}/references/shared-patterns.md` § "Constitution Resolution" once for the run; the resolved file is `{constitution-path}` and its parsed rules are `{constitution}`. In aggregate mode, resolve per module. When a project has no constitution, skip all `Constitution vs. Design` checks silently: no finding, no section, no summary row, no output line, and no suggestion to create one (Governing: ADR-0037).

1. **Parse arguments**: Extract the scope and flags from the user's request.
   - Scope can be a topic keyword (`security`, `api`, `database`), a directory path (`src/`), or omitted for a full project audit.
   - `--review`: Enable multi-agent review mode. Default: off. Mutually exclusive with: `--scrum`.
   - `--scrum`: Enable scrum triage ceremony. Default: off. Mutually exclusive with: `--review`.
   - `--module <name>`: Resolve artifact paths relative to the named module. Default: none.
   - If scope matches nothing, report: "No design artifacts or source files matched the scope \"{scope}\". Try a broader scope, or run `sdd-audit` without a scope for a full project audit."

2. **Locate design artifacts**:
   - Scan `{adr-dir}` for ADR files. If the directory does not exist, report: "The `{adr-dir}` directory does not exist. Run `sdd-adr [description]` to create your first ADR."
   - Scan `{spec-dir}` for spec files. If the directory does not exist, report: "The `{spec-dir}` directory does not exist. Run `sdd-spec [capability]` to create your first spec."
   - If neither ADRs nor specs exist, report: "No design artifacts found. Create an ADR with `sdd-adr` or a spec with `sdd-spec` first."
   - It is valid for only ADRs or only specs to exist -- proceed with whatever is available and note which categories cannot be checked.

3. **Choose execution mode**: Check if the user's request contains `--scrum` or `--review`. `--scrum` takes precedence over `--review` if both are present.

   **Default (no `--review`, no `--scrum`)**: Single-agent mode.
   - Perform the full analysis yourself across all six categories.
   - Self-review the findings for accuracy and completeness before producing the report.
   - Verify that severity assignments follow the rules in this document.

   **With `--review`** (and no `--scrum`): Multi-agent review mode using `define_subagent`, `invoke_subagent`, and `send_message`.
   - Tell the user: "Launching auditor and reviewer subagents to analyze and review findings. This takes a few minutes."
   - Define/spawn an **auditor** subagent to perform the full analysis and return a structured draft audit report (without dumping raw file contents into the parent context):
     - Note that `EnableWriteTools: false` removes **both** file edits and `run_command`. Use `define_subagent` (`Name: "sdd-audit-auditor"`, `EnableWriteTools: false`, `EnableMCPTools: true`, `EnableSubagentTools: false`; reuse if already defined) when connected `qmd` MCP tools cover all queries without `run_command`, OR use `TypeName: "self"` with explicit read-only instructions when `qmd` CLI fallback via `run_command` is needed (never `EnableWriteTools: false` when `run_command` is required, and never `TypeName: "research"`).
     - Invoke via `invoke_subagent(..., TypeName: ..., Workspace: "inherit", Model: "inherit")`.
   - Define/spawn a lean **reviewer** subagent via `define_subagent` (`Name: "sdd-audit-reviewer"`, `EnableWriteTools: false`, `EnableMCPTools: false`, `EnableSubagentTools: false`; reuse if already defined) + `invoke_subagent(..., TypeName: "sdd-audit-reviewer", Workspace: "inherit", Model: "flash")` to validate the auditor's findings for accuracy, completeness, and correct severity assignments.
   - If `define_subagent` reports a type name already exists in this session, invoke the existing type directly rather than failing or dropping to self-review.
   - Coordinate handoffs and revision rounds with `send_message` per the **Subagent Review Handoff Protocol** below. Do **not** invoke `swarm` unless the user explicitly requested `/swarm`.
   - If spawning subagents fails or is unavailable, fall back to single-agent mode following sequential fallback hygiene (`{plugin-root}/references/antigravity-runtime.md` § "Subagent & Sequential Fallback Hygiene") and tell the user: "Subagent creation failed. Proceeding with single-agent audit and self-review."

   **With `--scrum`**: Scrum triage mode — see the **Scrum Triage Ceremony** section below. When `--scrum` is set, complete the standard audit analysis (steps 4–8) first, then enter the ceremony. Do NOT run `--review` mode when `--scrum` is set.

3a. **Tier 3 staleness check** (v5.0.0+):

   <!-- Governing: ADR-0024 (qmd as hard dependency), ADR-0026 (Tiered Index Freshness), SPEC-0019 REQ "qmd Assumption in Consumer Skills", SPEC-0019 REQ "Tier 3 Staleness Threshold for Consumer Skills" -->

   On entry, check the `qmd` index's last-modified timestamp for this repo's collections (use the exact-prefix match algorithm from `{plugin-root}/references/qmd-helpers.md` § "This-Repo Collection Identification"). If no collections exist for this repo **or `qmd` is unreachable/errors** (per `{plugin-root}/references/qmd-helpers.md` § "Error Handling"), **halt the entire audit immediately** and instruct the user to run `sdd-index` first (or fix `qmd` and retry). Do **not** proceed to `graph.py`, `static_checks.py`, or any local-only checks (spec pairing, PRD status gates, Constitution vs. Design, Security Lint, Template Quality, or policy checks) — per ADR-0024, there is no degraded or partial local-only mode when `qmd` is unindexed or unreachable. If older than the configured staleness threshold (default 120m, configurable in the project memory file `AGENTS.md`, `GEMINI.md`, or `CLAUDE.md` under `### SDD Configuration` → `#### Index Freshness` → `**Staleness Threshold**` per the **Config Resolution** pattern), trigger a silent `qmd update` via `run_command` first. Emit a one-line note in the report header: `Index was {age} stale — refreshed before running.` On fresh, proceed silently. On `qmd update` failure, surface the error per `qmd-helpers.md` § "Error Handling" and continue best-effort.

3b. **Graph + static pre-pass and clustered `qmd` retrieval** (v5.0.0+, runs only after Step 3a succeeds):

   <!-- Governing: ADR-0018, ADR-0019, ADR-0023, ADR-0024, ADR-0036, ADR-0037, SPEC-0016, SPEC-0018, SPEC-0019 -->

   Run the deterministic pre-passes first so explicit `Governing:` headers, Coverage Gaps, and static checks are resolved in milliseconds before querying `qmd`:

   ```bash
   python3 {plugin-root}/skills/sdd-graph/lib/graph.py validate --json --root . [--module <name>]
   python3 {plugin-root}/skills/sdd-graph/lib/graph.py orphans --json --root . [--module <name>]
   python3 {plugin-root}/skills/sdd-check/scripts/static_checks.py --root . [--module <name>] --format json
   ```

   - **Pre-Pass 1 (`graph.py`)**: Run `validate --json` first (`nodes`, `authored_edges`, `derived_edges`, `diagnostics`), then `orphans --json` to populate Category 4 Coverage Gaps directly from `results.code_files_without_governing`, `results.code_files_with_unrecognized_governing`, `results.adrs_without_implementing_spec`, and `results.specs_without_implementing_code`. If `orphans --json` exits `1` with `code: "graph-has-errors"`, surface the hard graph errors from `validate` and proceed using `validate` diagnostics + `static_checks.py` + `qmd` retrieval (do not treat omitted orphan lists as zero orphans).
   - **Pre-Pass 2 (`static_checks.py`)**: Collect spec pairing, PRD compliance (including `prd-committed-no-governs`), Constitution syntax & dangling/deprecated `Governs` pointers (`ADR-0037`), Security Lint (`ADR-0018`), and Template Quality (`ADR-0019`, allowlisting Antigravity's `https://www.gstatic.com/antigravity/web/dev/tailwindcss.min.js`) so `sdd-audit` acts genuinely as a superset of `sdd-check`.
   - **Clustered `qmd` hybrid retrieval**: Prefer connected Antigravity `qmd` MCP tools if loaded; otherwise invoke `qmd query --json` via `run_command`, per `{plugin-root}/references/qmd-helpers.md` § "Hybrid Retrieval":
     - **Governed files (not in `results.code_files_without_governing`)**: Do NOT issue a per-file `qmd query` loop over every governed file. Read each file's declared `Governing:` ADR/spec headers directly with `read_file` (since `graph.py` JSON reports orphan/unrecognized lists rather than a per-file edge map), and run `qmd` queries at the **subsystem/directory cluster** level to catch undeclared or conflicting artifacts while still validating semantic drift against both declared targets and `qmd` candidates.
     - **Ungoverned files (`results.code_files_without_governing`)**: Group by subsystem/directory cluster (or per file when the ungoverned set is small) and query `{repo}-adrs` and `{repo}-specs` (`limit: 8`, `minScore: 0.3`) to identify missing governing comments and semantic drift.
     - Query construction: `lex` (basename/cluster terms, exported symbols), `vec` (one-sentence summary of the subsystem/file), `intent: "sdd-audit {scope} — find ADRs and specs governing {cluster_or_file}"`, `collections: ["{repo}-adrs", "{repo}-specs"]` (or per-module variants).

   On `qmd` unreachable / timeout per `qmd-helpers.md` § "Error Handling", surface the error and stop (instruct the user to fix `qmd` or run `sdd-index` if collections are missing). Per ADR-0024 / SPEC-0019 REQ "qmd Assumption in Consumer Skills", fallback paths were eliminated in v5; the failure mode is "fix `qmd`, retry."

4. **Validate spec artifact pairing** (from `static_checks.py`): Include `spec-missing-design` and `spec-missing-spec` findings from Step 3b as `[WARNING]` under "Stale Artifacts": "Unpaired spec artifact: {path} exists but {missing-file} is missing. Per ADR-0003, spec.md and design.md are a paired unit." (Governing: ADR-0003, SPEC-0003)

5. **Analyze across all six categories**:

   **Code vs. Specification Drift**: Does the implementation match spec requirements and scenarios?
   - Read each spec's requirements and scenarios
   - Find implementing code files by semantic relevance
   - Check MUST/SHALL requirements -- violations are `[CRITICAL]`
   - Check SHOULD/RECOMMENDED requirements -- violations are `[WARNING]`
   - Check scenario coverage -- missing scenarios are `[WARNING]`

   **Code vs. ADR Drift**: Does the implementation follow accepted ADR decisions?
   - Read each accepted ADR's decision outcome and consequences
   - Find implementing code files
   - Check that the chosen approach is implemented -- violations are `[CRITICAL]`
   - Check architectural constraints -- violations are `[WARNING]`

   **ADR vs. Spec Inconsistencies**: Are ADR decisions consistent with spec requirements?
   - Cross-reference ADR decisions with related spec requirements
   - Check for contradictions -- contradictions are `[CRITICAL]`
   - Check for terminology or approach mismatches -- mismatches are `[WARNING]`

   **Coverage Gaps**: What code areas have no governing ADR or spec?
   - Seed directly from `graph.py orphans --json` (`results.code_files_without_governing`, `results.code_files_with_unrecognized_governing`, `results.adrs_without_implementing_spec`, and `results.specs_without_implementing_code`), noting any `graph-has-errors` exit from Step 3b rather than treating missing output as zero gaps
   - Cross-check with clustered `qmd` queries to note likely governing artifacts when a file is ungoverned
   - All coverage gaps are `[INFO]`

   **Stale Artifacts**: Do artifact statuses match implementation reality?
   - Include `spec-missing-design` / `spec-missing-spec` from Step 4 (`[WARNING]`) and graph status/cycle diagnostics from `graph.py validate --json`
   - Check for ADRs with status `proposed` that have existing implementations -- `[WARNING]`
   - Check for specs with status `draft` that have deployed implementations -- `[WARNING]`
   - Check for `accepted` ADRs whose decisions have been overridden in code -- `[WARNING]`

   **Policy Violations**: Are specs internally consistent in their use of RFC 2119 keywords?
   - Check for SHOULD where MUST appears intended (e.g., security requirements using SHOULD instead of MUST) -- `[INFO]`
   - Check for contradictory requirements within the same spec -- `[CRITICAL]`
   - Check for requirements that are untestable or ambiguous -- `[INFO]`

   **Constitution vs. Design** (skip silently when `metadata.constitution_present` is `false`; Governing: ADR-0037):
   - Include structural and pointer findings from `static_checks.py` (`[WARNING]`): fenced code blocks, missing/misplaced `## Rules`, malformed or duplicate rules, missing `Decision`, invalid `Status`/`Applies to`/`Governs`, dangling `Governs` pointers, and rules citing `deprecated`/`superseded` artifacts.
   - For each entry in `metadata.constitution_rules_with_governs` whose target exists, read the governed ADR decision or spec requirement and compare it with the rule's `decision`. A contradiction is `[CRITICAL]`: "Rule {N} ({title}) contradicts {ADR-XXXX / SPEC-XXXX Req N}: {one line on the conflict}. The rule and its source cannot both be followed."
   - If the constitution has no `Governs` pointers, report nothing for semantic contradiction rather than inventing findings.

   **Security Lint & Template Quality** (from `static_checks.py`, Governing: ADR-0018, ADR-0019):
   - Include all `Security Lint` findings (`[WARNING]`, 6 regex patterns) and `Template Quality` findings (5 patterns; Antigravity's `https://www.gstatic.com/antigravity/web/dev/tailwindcss.min.js` is exempt from Pattern 4) emitted in Step 3b so `sdd-audit` is genuinely a superset of `sdd-check`.

   **PRD Status Gates** (from `static_checks.py`, per ADR-0036 and SPEC-0037; skip entirely only when `metadata.prd_dir_present` is `false` **and** `metadata.has_prd_findings` is `false`): PRDs are optional and client-facing-only, so **never report an ADR or spec for having no upstream PRD** — absence of a PRD is never a finding (ADR-0036 commitment 1). Include all `PRD Compliance` findings from Step 3b (`prd-committed-no-governs`, `prd-shipped-no-spec` `[CRITICAL]`, `prd-shipped-unmet-criteria` `[CRITICAL]`, `prd-unresolved-open-questions`, `prd-non-ears-criterion`, `prd-invalid-status`, `prd-invalid-filename`, `prd-misplaced-in-specs`).

6. **Produce the audit report** using the standard format below. Format local file paths in findings tables as clickable GitHub-style `file://` links (`[basename](file:///abs/path#LNN)` or `[basename](file:///abs/path)` without a line number) instead of bare `src/path/file.ts:45` strings **for local display only** — whenever findings are copied into tracker issues (`sdd-audit --scrum` Phase 6), PR bodies, or any shared output, convert them back to repo-relative paths (`src/path/file.ts:45`) so local usernames and host paths never leak. When running interactively in Antigravity with an active conversation `<Artifact Directory Path>`, write extensive multi-section audit reports to `<Artifact Directory Path>/sdd-audit-report.md` via `write_file` with `ArtifactMetadata: { UserFacing: true, RequestFeedback: false, Summary: "..." }`, and output a concise chat summary (Summary counts table, top critical findings, recommended next action, and a clickable link to the Artifact). When no Artifact Directory is active (e.g., eval harness or non-artifact runs) or on clean zero-finding runs, output the full markdown report inline.

   ```
   ## Design Audit Report

   Scope: {scope or "Full project"}
   Analyzed: {N} ADRs, {M} specs, {P} source files
   Total findings: {X} ({C} critical, {W} warning, {I} info)

   ---

   ### Code vs. Specification Drift

   | Severity | Finding | Spec | Location |
   |----------|---------|------|----------|
   | [CRITICAL] | {description} | SPEC-XXXX | [file.ts](file:///abs/path/src/path/file.ts#LNN) |

   ### Code vs. ADR Drift

   | Severity | Finding | ADR | Location |
   |----------|---------|-----|----------|
   | [WARNING] | {description} | ADR-XXXX | [file.ts](file:///abs/path/src/path/file.ts#LNN) |

   ### ADR vs. Spec Inconsistencies

   | Severity | Finding | ADR | Spec |
   |----------|---------|-----|------|
   | [CRITICAL] | {description} | ADR-XXXX | SPEC-XXXX |

   ### Coverage Gaps

   | Severity | Area | Description |
   |----------|------|-------------|
   | [INFO] | src/path/ | {description} |

   ### Stale Artifacts

   | Severity | Artifact | Issue |
   |----------|----------|-------|
   | [WARNING] | ADR-XXXX | {description} |

   ### Policy Violations

   | Severity | Finding | Source | Location |
   |----------|---------|--------|----------|
   | [INFO] | {description} | SPEC-XXXX | {spec-dir}/path/spec.md |

   ### Constitution vs. Design
   (Omit this entire section and its summary row when the project has no constitution — ADR-0037.)

   | Severity | Finding | Source | Location |
   |----------|---------|--------|----------|
   | [CRITICAL] | {description} | ADR-XXXX | [constitution.md](file:///abs/path/docs/constitution.md#LNN) |

   ### Security Lint

   | Severity | Finding | Source | Location |
   |----------|---------|--------|----------|
   | [WARNING] | {pattern}: {description} | ADR-0018 | [file.go](file:///abs/path/src/path/file.go#LNN) |

   ### Template Quality

   | Severity | Finding | Source | Location |
   |----------|---------|--------|----------|
   | [WARNING] | {pattern}: {description} | ADR-0019 | [page.html](file:///abs/path/templates/page.html#LNN) |

   ### PRD Compliance
   (Omit this entire section and its summary row only when `{prd-dir}` does not exist and no `PRD Compliance` findings were emitted — ADR-0036, SPEC-0037.)

   | Severity | Finding | Source | Location |
   |----------|---------|--------|----------|
   | [CRITICAL] | {description} | PRD-XXXX | docs/prds/PRD-XXXX-slug.md |

   ---

   ### Summary

   | Category | Critical | Warning | Info | Total |
   |----------|----------|---------|------|-------|
   | Code vs. Spec | N | N | N | N |
   | Code vs. ADR | N | N | N | N |
   | ADR vs. Spec | N | N | N | N |
   | Coverage Gaps | N | N | N | N |
   | Stale Artifacts | N | N | N | N |
   | Policy Violations | N | N | N | N |
   | Constitution vs. Design *(if present)* | N | N | N | N |
   | Security Lint | N | N | N | N |
   | Template Quality | N | N | N | N |
   | PRD Compliance *(if `{prd-dir}` or findings present)* | N | N | N | N |
   | **Total** | **N** | **N** | **N** | **N** |

   ### Recommended Actions
   1. [CRITICAL] {action}
   2. [WARNING] {action}
   3. [INFO] {action}
   ```

   **Workspace aggregate mode** adds these sections to the report:

   - A `Module` column in every findings table (e.g., `| [api] | [CRITICAL] | ... |`)
   - A **Cross-Module Summary** section after the per-category summary:

   ```
   ### Cross-Module Summary

   | Module | Critical | Warning | Info | Total |
   |--------|----------|---------|------|-------|
   | [api] | N | N | N | N |
   | [worker] | N | N | N | N |
   | **Total** | **N** | **N** | **N** | **N** |

   ### Cross-Module Inconsistencies
   | Severity | Finding | Module A | Module B |
   |----------|---------|----------|----------|
   | [CRITICAL] | {description of cross-module contradiction} | [api] ADR-XXXX | [worker] SPEC-XXXX |
   ```

   If no cross-module inconsistencies are found, omit the "Cross-Module Inconsistencies" table and note: "No cross-module inconsistencies detected."

7. **Add recommended actions** at the end, ordered by severity:
   - For stale artifact findings, suggest `sdd-status` to update
   - For coverage gaps suggesting missing ADRs, suggest `sdd-adr`
   - For coverage gaps suggesting missing specs, suggest `sdd-spec`
   - Never suggest `sdd-check` (audit is a superset of check)

8. **Handle clean results**: If no drift is found across any category:

   ```
   ## Design Audit Report

   Scope: {scope or "Full project"}
   Analyzed: {N} ADRs, {M} specs, {P} source files

   No drift detected. All implementation aligns with governing ADRs and specs.
   ```

---

## Scrum Triage Ceremony (`--scrum`)

When `--scrum` is set, run the standard audit analysis (steps 4–8 above) first, then read and follow the Triage Ceremony in `{plugin-root}/skills/sdd-audit/references/triage-ceremony.md`. The triage ceremony groups audit findings into functional themes, runs a 5-persona triage team via `run_workflow` (lean `sdd-scrum-persona` type, `model="flash"`) or `invoke_subagent` (with sequential fallback) to prioritize and dispute findings, and produces a triage report with remediation priorities and optional issue creation. Governing: SPEC-0013, ADR-0014.

---

### Subagent Review Handoff Protocol (only for `--review` mode)

1. The auditor subagent performs the full analysis and returns the draft audit report to the parent agent via `send_message`.
2. The parent agent forwards the draft audit report to the reviewer subagent via `send_message`: "Audit report ready for review."
3. The reviewer subagent validates the findings by:
   - Checking that each finding is accurate (the drift actually exists)
   - Checking that severity assignments follow the rules
   - Checking for findings the auditor may have missed
   - Verifying the summary matrix counts are correct
4. The reviewer subagent either:
   a. Replies `"APPROVED"` via `send_message`, or
   b. Replies with specific revision requests (e.g., "Finding #3 severity should be WARNING not CRITICAL because the requirement uses SHOULD"), which the parent forwards to the auditor subagent via `send_message`.
5. Maximum 2 revision rounds. After that, the reviewer approves with noted concerns.
6. The parent agent presents the final report only after receiving `"APPROVED"`.
7. Release completed subagents with `manage_subagents` when done.

## Severity Assignment Rules

See `{plugin-root}/references/shared-patterns.md` § "Severity Assignment Rules" for the full mapping. Key: MUST/SHALL violations → CRITICAL, SHOULD violations → WARNING, coverage gaps → INFO.

## Rules

- Analyze ALL six drift categories. This is a comprehensive audit, not a quick check.
- When scope is provided, filter artifacts and code to only those relevant to the scope. When scope is omitted, audit the entire project.
- In single-agent mode, self-review all findings before producing the final report. Verify each finding is accurate and severity is correctly assigned.
- In `--review` mode, follow the subagent review handoff protocol exactly. Do not present the report until the reviewer sends `"APPROVED"`.
- Never invoke `swarm` from this skill unless the user explicitly invoked `/swarm`.
- Omit any category section from the report if it has zero findings (but always include it in the summary matrix with zeros).
- Always use full artifact identifiers in output: `ADR-0001`, `SPEC-0002`, `Req 3`. Do not abbreviate.
- Include file paths with line numbers as clickable `file://` links in the Location column for local display (e.g., `[login.ts](file:///abs/path/src/auth/login.ts#L45)`), but MUST convert them back to repo-relative paths (`src/auth/login.ts:45`) before writing tracker issues, PR bodies, or other shared outputs.
- Use `##` for the top-level heading (report title) and `###` for sections within the report.
- The Recommended Actions list must be ordered by severity (critical first, then warning, then info).
- Present findings within each category ordered by severity (critical first).
- MUST validate `spec.md` + `design.md` pairing in step 4 — report unpaired artifacts as `[WARNING]` under Stale Artifacts (Governing: ADR-0003, SPEC-0003)
- When `--scrum` is set, MUST run the full standard audit analysis first, then the triage ceremony — never skip the standard analysis (Governing: SPEC-0013 REQ "Scrum Flag and Mode Activation")
- `--scrum` and `--review` are mutually exclusive; `--scrum` takes precedence if both are provided
- ADRs (`accepted`) and specs (`approved`/`implemented`) are the source of truth — code deviation is presumed wrong unless the Architect explicitly reclassifies a finding as an artifact update (Governing: SPEC-0013 REQ "Source of Truth Principle")
- In workspace aggregate mode, MUST label every finding with its source module and include a Cross-Module Summary section (Governing: ADR-0016, SPEC-0014 REQ "Cross-Module Aggregation")
- **v5.0.0+**: MUST run Tier 3 staleness check on entry per Step 3a — if the index is older than the configured threshold (default 120m), trigger silent `qmd update` and emit a one-line note (Governing: ADR-0026, SPEC-0019 REQ "Tier 3 Staleness Threshold for Consumer Skills")
- **v5.0.0+**: After Step 3a succeeds, run the `graph.py` + `static_checks.py` pre-passes and clustered `qmd` hybrid retrieval per Step 3b (resolving explicit `Governing:` targets deterministically and querying `qmd` per subsystem/ungoverned cluster rather than issuing an O(files) per-file `qmd` loop) (Governing: ADR-0023, ADR-0024, SPEC-0019 REQ "qmd-Smart Drift Skills")
- **v5.0.0+**: Strict `qmd` gate — when `qmd` has no collections for this repo or is unreachable / errors in Step 3a or Step 3b, MUST surface the error, route to `sdd-index` (or fixing `qmd`), and halt the entire audit. NEVER fall back to a corpus scan and NEVER run `graph.py`, `static_checks.py`, or partial local-only checks (spec pairing, PRD status gates, Constitution vs. Design, Security Lint, Template Quality, or policy checks) without a working, indexed `qmd` store (Governing: ADR-0024, SPEC-0019 REQ "qmd Assumption in Consumer Skills")
- Include `Constitution vs. Design` (`ADR-0037`) when a constitution exists, and stay completely silent (no section, no summary row, no prompt) when no constitution exists — making `sdd-audit` genuinely a superset of `sdd-check`.
- In workspace aggregate mode, MUST check for cross-module inconsistencies (e.g., conflicting ADR decisions across modules)
- Themes MUST be grouped by functional area, not by drift category (Governing: SPEC-0013 REQ "Functional Theme Grouping")
- Engineer B MUST challenge findings with substantive arguments — "this looks intentional" is not acceptable justification; an architecturally-sound reason is required (Governing: SPEC-0013 REQ "Triage Team Composition")
- MUST/SHALL violations the PO proposes to defer MUST be documented with Engineer B's objection and the PO's written justification in the accepted-for-now list (Governing: SPEC-0013 REQ "Triage Team Composition")
- Do NOT spawn the triage team if the standard audit found zero findings — report clean audit directly (Governing: SPEC-0013 REQ "Functional Theme Grouping")
