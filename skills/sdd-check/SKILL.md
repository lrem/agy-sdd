---
name: sdd-check
description: Quick-check code against ADRs, specs, PRDs, and project constitutions for drift, security lint issues, and template quality. Use when the user asks to check for drift, verify whether code matches a spec, or run a fast alignment check on a file, directory, ADR, or SPEC.
---

# Quick Drift Check

> **Antigravity runtime.** This skill is native to Google Antigravity. Resolve `{plugin-root}` two directories up from this `SKILL.md` and consult `{plugin-root}/references/antigravity-runtime.md` for tool mappings, project memory file order (`AGENTS.md`, `GEMINI.md`, then `CLAUDE.md`), and subagent conventions. Load only the named `##` heading when a step cites `shared-patterns.md § "Section"`. Extract any target and `--flags` from the user's request; when none are provided, follow this skill's documented no-argument path.

You are performing a fast, focused drift check on a specific target. This skill detects whether code aligns with its governing ADRs and specs.

## Process

<!-- Governing: ADR-0016 (Workspace Mode), SPEC-0014 REQ "Artifact Path Resolution" -->

0. **Resolve artifact paths**: Follow the **Artifact Path Resolution** pattern from `{plugin-root}/references/shared-patterns.md` § "Artifact Path Resolution" to determine the ADR, spec, and PRD directories. If the user's request contains `--module <name>`, resolve paths relative to that module; otherwise, in a workspace, aggregate across all modules. The resolved ADR directory is `{adr-dir}`, spec directory is `{spec-dir}`, and PRD directory is `{prd-dir}` (default `docs/prds/`, per ADR-0036). PRDs are optional: when `{prd-dir}` does not exist, skip every PRD check silently.

   <!-- Governing: ADR-0016 (Workspace Mode), SPEC-0014 REQ "Cross-Module Aggregation" -->

   **Cross-module aggregation**: When in aggregate mode (no `--module`, workspace detected), check all modules and group findings by module in the output. Add a `Module` column to the findings table and organize findings under per-module subheadings. When `--module` is provided, check only that module — no module labels needed. When in single-module mode (no workspace), operate normally.

   0a. **Resolve the project constitution**: Follow `{plugin-root}/references/shared-patterns.md` § "Constitution Resolution" once for the run; the resolved file is `{constitution-path}` and its parsed rules are `{constitution}`. In aggregate mode, resolve per module. When a project has no constitution, skip step 5b silently: no finding, no output line, no suggestion to create one (Governing: ADR-0037).

1. **Parse the target**: Extract the target from the user's request.
   - A file path: `src/auth/login.ts`
   - A directory path: `src/auth/`
   - An ADR reference: `ADR-0001`
   - A SPEC reference: `SPEC-0001`
   - If no target is provided, check all artifacts against the entire codebase.

2. **Validate the target exists**:
   - For file/directory targets: verify the path exists (using `run_command` or `read_file`). If not, report: "Target not found: `{target}`. Provide a valid file path, directory, ADR reference (ADR-XXXX), or SPEC reference (SPEC-XXXX)."
   - For ADR references: find `{adr-dir}/ADR-{number}-*.md` via `run_command` (`find`). If not found, report: "ADR-{XXXX} not found in `{adr-dir}`. Run `sdd-list adr` to see available ADRs."
   - For SPEC references: find `{spec-dir}/*/spec.md` via `run_command` (`find`) and search for the matching SPEC number. If not found, report: "SPEC-{XXXX} not found in `{spec-dir}`. Run `sdd-list spec` to see available specs."

3. **Locate design artifacts**:
   - Scan `{adr-dir}` for ADR files. If the directory does not exist, report: "The `{adr-dir}` directory does not exist. Run `sdd-adr [description]` to create your first ADR."
   - Scan `{spec-dir}` for spec files. If the directory does not exist, report: "The `{spec-dir}` directory does not exist. Run `sdd-spec [capability]` to create your first spec."
   - If neither ADRs nor specs exist, report: "No design artifacts found. Create an ADR with `sdd-adr` or a spec with `sdd-spec` first."
   - It is valid for only ADRs or only specs to exist -- proceed with whatever is available.

3a. **Tier 3 staleness check** (v5.0.0+):

   <!-- Governing: ADR-0024 (qmd as hard dependency), ADR-0026 (Tiered Index Freshness), SPEC-0019 REQ "qmd Assumption in Consumer Skills", SPEC-0019 REQ "Tier 3 Staleness Threshold for Consumer Skills" -->

   On entry, check the `qmd` index's last-modified timestamp for this repo's collections (use the exact-prefix match algorithm from `{plugin-root}/references/qmd-helpers.md` § "This-Repo Collection Identification" to identify them, then take the maximum `lastUpdated` across them). If no collections exist for this repo **or `qmd` is unreachable/errors** (per `{plugin-root}/references/qmd-helpers.md` § "Error Handling"), **halt the entire check immediately** and instruct the user to run `sdd-index` first (or fix `qmd` and retry). Do **not** proceed to `graph.py`, `static_checks.py`, or any local-only scans (spec pairing in Step 5, PRD validation in Step 5a, Constitution vs. Design in Step 5b, Security Lint in Step 6, or Template Quality in Step 7) — per ADR-0024, there is no degraded or partial local-only mode when `qmd` is unindexed or unreachable. If that timestamp is older than the configured staleness threshold, run a silent `qmd update` via `run_command` first.

   The threshold default is **120 minutes** and is configurable in the project memory file (`AGENTS.md`, `GEMINI.md`, or `CLAUDE.md`) under `### SDD Configuration` → `#### Index Freshness` → `**Staleness Threshold**` (e.g., `30m`, `4h`). Read it via the **Config Resolution** pattern in `{plugin-root}/references/shared-patterns.md` § "Config Resolution".

   On stale → update path, emit a one-line note in the report header: `Index was {age} stale — refreshed before running.` On fresh, proceed silently. On `qmd update` failure, surface the error per `{plugin-root}/references/qmd-helpers.md` § "Error Handling" and continue (best-effort; the check still runs against the existing index).

3b. **Deterministic graph & static pre-pass** (runs only after Step 3a succeeds):

   <!-- Governing: ADR-0018, ADR-0019, ADR-0023, ADR-0036, ADR-0037, SPEC-0016, SPEC-0018 -->

   Resolve explicit governing edges and run all deterministic checks in one pass before spending LLM turns on `qmd` semantic retrieval:

   ```bash
   python3 {plugin-root}/skills/sdd-graph/lib/graph.py validate --json --root . [--module <name>]
   python3 {plugin-root}/skills/sdd-graph/lib/graph.py orphans --json --root . [--scope <target>] [--module <name>]
   python3 {plugin-root}/skills/sdd-check/scripts/static_checks.py --root . [--target <path>] [--module <name>] --format json
   ```

   - Use `graph.py validate --json` first to surface graph diagnostics (`nodes`, `authored_edges`, `derived_edges`, `diagnostics`). Then run `graph.py orphans --json` to retrieve `code_files_without_governing`, `code_files_with_unrecognized_governing`, `specs_without_implementing_code`, and `adrs_without_implementing_spec`. If `graph.py orphans --json` exits `1` with `code: "graph-has-errors"`, surface the hard graph errors from `validate` and proceed using `validate` diagnostics + `static_checks.py` + `qmd` retrieval (do not treat the omitted orphan lists as zero orphans).
   - Read any explicit `Governing:` comment block directly from the target file header with `read_file` when checking a file/directory target (Step 4) — `graph.py`'s JSON summarizes graph counts/diagnostics and orphan/unrecognized lists rather than emitting a per-file edge map.
   - Use `static_checks.py` JSON output to populate Steps 5 (spec pairing), 5a (PRD status gates, EARS, open questions, shipped evidence), 5b (constitution syntax & dangling/deprecated `Governs` pointers), 6 (6 Security Lint patterns), and 7 (5 Template Quality patterns) in a single deterministic pass.
   - Keep `metadata.constitution_rules_with_governs` from `static_checks.py` for Step 5b's semantic contradiction check.
   - Never invoke `graph.py` or `static_checks.py` if Step 3a halted on an unindexed or unreachable `qmd` store (ADR-0024).

4. **Determine relevant artifacts**:

   <!-- Governing: ADR-0024 (qmd as hard dependency), SPEC-0019 REQ "qmd-Smart Drift Skills" -->

   Use `qmd` hybrid retrieval (prefer connected Antigravity `qmd` MCP tools if loaded; otherwise invoke `qmd query --json` via `run_command`) to identify the top-K candidate ADRs and specs governing the target before reading any artifact in full. The pre-v5 "read all ADRs and specs to find which ones govern the target" path is removed in v5.0.0 — `qmd` retrieval is the canonical mechanism.

   - **If the target is a file or directory**: read any explicit `Governing:` header directly from the target file(s) (and note any `code_files_with_unrecognized_governing` entries from Step 3b), then construct a hybrid query per `{plugin-root}/references/qmd-helpers.md` § "Hybrid Retrieval" to catch undeclared, newer, or conflicting ADRs and specs. The query SHOULD include:
     - `lex`: the file path basename, exported symbol names from a quick scan, and any `Governing:` comment block content (if present)
     - `vec`: a one-sentence summary of what the target file/dir does (e.g., for `src/auth/login.go` → "user authentication via JWT-based session login flow")
     - `intent: "sdd-check {target} — find ADRs and specs governing this code"`

     Filter to `collections: ["{repo}-adrs", "{repo}-specs"]` (or per-module variants in workspace mode). Set `limit: 8` and `minScore: 0.3`. Read the declared targets and top-K candidates in full with `read_file` before evaluating semantic drift.

   - **If the target is an ADR (`ADR-XXXX`)**: read the ADR directly with `read_file`. Then `qmd`-search `{repo}-specs` for related specs (those that implement or reference the ADR) and `{repo}-code` for code that should implement the decision. Same query structure as the file/dir case, with the ADR's title and decision as the `vec` query.

   - **If the target is a SPEC (`SPEC-XXXX`)**: read the spec directly with `read_file`. Then `qmd`-search `{repo}-adrs` for governing ADRs and `{repo}-code` for implementing files. Same pattern.

   On `qmd` unreachable / timeout per `qmd-helpers.md` § "Error Handling", surface the error and halt the **entire** `sdd-check` run (instruct the user to fix `qmd` or run `sdd-index` if collections are missing). Per ADR-0024 and SPEC-0019 REQ "qmd Assumption in Consumer Skills", fallback paths were eliminated in v5; the failure mode is "fix `qmd`, retry" — never fall back to scanning the entire corpus and never emit a partial local-only report (Security Lint, Template Quality, Constitution vs. Design, PRD validation, or spec pairing).

5. **Spec artifact pairing** (from `static_checks.py`): Include `spec-missing-design` and `spec-missing-spec` findings from Step 3b under **Code vs. Spec** as `[WARNING]`: "Unpaired spec artifact: {path} exists but {missing-file} is missing. Per ADR-0003, spec.md and design.md are a paired unit." (Governing: ADR-0003, SPEC-0003)

5a. **PRD status gates and success criteria** (from `static_checks.py`, per ADR-0036 and SPEC-0037; skip entirely only when `metadata.prd_dir_present` is `false` **and** `metadata.has_prd_findings` is `false` — **the absence of a PRD is never a finding**, so never report an ADR or spec for lacking one). Include all `PRD Compliance` findings emitted by `static_checks.py`:
   - `prd-invalid-status` (`[WARNING]`): `status:` outside `draft | client-review | approved | shipped`
   - `prd-invalid-filename` (`[WARNING]`) and `prd-misplaced-in-specs` (`[WARNING]`): naming/location violations (ADR-0036; still reported when `{prd-dir}` does not exist)
   - `prd-non-ears-criterion` (`[WARNING]`): bullets under `## Success criteria` not matching an EARS pattern (`The/When/While/If-then/Where … shall …`)
   - `prd-committed-no-governs` (`[WARNING]`): `approved` or `shipped` PRD governing no existing ADR or spec
   - `prd-unresolved-open-questions` (`[WARNING]`): `approved` or `shipped` PRD with unresolved entries under `## Open questions` (resolved = struck through, checked, or owner + ISO date)
   - `prd-shipped-no-spec` (`[CRITICAL]`): `shipped` PRD governing no existing spec (SPEC-0037)
   - `prd-shipped-unmet-criteria` (`[CRITICAL]`): `shipped` PRD with no success criteria or with a criterion carrying no met evidence or waiver (a bare `[x]` checkbox without a reference is not evidence)

5b. **Constitution vs. Design** (skip entirely when `metadata.constitution_present` is `false`). Findings use category **Constitution vs. Design** (Governing: ADR-0037).
   - **Deterministic syntax & pointer findings** (from `static_checks.py`, all `[WARNING]`): include `constitution-fenced-code`, `constitution-missing-rules-heading`, `constitution-malformed-rule`, `constitution-duplicate-rule`, `constitution-missing-decision`, `constitution-invalid-status`, `constitution-invalid-applies-to` (canonical skills: `sdd-work, sdd-respond, sdd-review, sdd-check, sdd-status`), `constitution-invalid-governs`, `constitution-dangling-governs`, and `constitution-stale-governs` (`deprecated`/`superseded` target).
   - **Semantic contradiction check** (LLM): for each entry in `metadata.constitution_rules_with_governs` whose target exists, read the governed ADR decision or spec requirement via `read_file` and compare it against the rule's `decision`. A contradiction is `[CRITICAL]`: "Rule {N} ({title}) contradicts {ADR-XXXX / SPEC-XXXX Req N}: {one line on the conflict}. The rule and its source cannot both be followed." If `metadata.constitution_rules_with_governs` is empty, report nothing rather than guessing.

6. **Security lint scan** (from `static_checks.py`, Governing: ADR-0018, SPEC-0016 REQ "Security Lint Patterns"): Include all `Security Lint` findings emitted in Step 3b as `[WARNING]` (false positives are acceptable — flag patterns for human review). Covers all 6 regex patterns without manual grep loops:
   - `security-unbounded-body` — Go `ReadAll(r.Body)` without `MaxBytesReader`, JS `req.on('data'` / `express.json()` without `limit`, Python `request.body`/`request.data` without upload limit
   - `security-template-bypass` — Go `template.HTML(`, React `dangerouslySetInnerHTML`, Jinja `|safe` / `autoescape false`
   - `security-user-redirect` — Go/JS/Python redirects from request query/body/params/form
   - `security-missing-auth` — Go/JS/Python route handlers without auth middleware/decorator (exempt when `// Public:` or `# Public:` appears on the same or preceding 2 lines)
   - `security-dom-injection` — `.innerHTML =` / `.innerHTML +=` assignments
   - `security-cdn-no-sri` — external `<script src="http(s)://...">` or stylesheet `<link href="http(s)://...">` missing `integrity=`

7. **Template quality scan** (from `static_checks.py`, Governing: ADR-0019, SPEC-0016 REQ "Template Quality Detection"): Include all `Template Quality` findings emitted in Step 3b:
   - `template-duplicate-script` (`[WARNING]`) — duplicate normalized inline `<script>` blocks
   - `template-duplicate-form` (`[INFO]`) — duplicate `<form>` field structures across templates
   - `template-duplicate-nav` (`[WARNING]`) — `<nav>` / `role="navigation"` across multiple templates without shared partial/include
   - `template-dev-cdn` (`[WARNING]`) — dev-only CDN URLs (`cdn.tailwindcss.com`, `unpkg.com`, `/dev/`, `/debug/`); **exempts** Antigravity's official `generative_ui` allowlisted URL (`https://www.gstatic.com/antigravity/web/dev/tailwindcss.min.js`)
   - `template-multiple-js-frameworks` (`[INFO]`) — multiple JS interaction frameworks detected across templates

8. **Analyze for drift** across three categories (plus Constitution vs. Design when applicable):

   **Code vs. Spec**: Does the implementation match the spec's requirements and scenarios?
   - Check MUST/SHALL requirements -- violations are `[CRITICAL]`
   - Check SHOULD/RECOMMENDED requirements -- violations are `[WARNING]`
   - Check scenario coverage -- missing scenarios are `[WARNING]`

   **Code vs. ADR**: Does the implementation follow the accepted ADR decisions?
   - Check that the chosen option/approach is implemented, not a rejected alternative -- violations are `[CRITICAL]`
   - Check that architectural constraints from the decision are followed -- violations are `[WARNING]`

   **ADR vs. Spec**: Are the ADR decisions consistent with spec requirements?
   - Check for contradictions between ADR decisions and spec requirements -- contradictions are `[CRITICAL]`
   - Check for terminology or approach mismatches -- mismatches are `[WARNING]`

   **Constitution vs. Design** (from step 5b, omitted when there is no constitution): does each standing rule still agree with the ADR or spec requirement it points at?
   - Contradictions between a rule and its `Governs` target -- `[CRITICAL]`
   - Dangling or deprecated pointers, and malformed rules -- `[WARNING]`

9. **Produce the findings table** using the standard format:

   ```
   ## Drift Check: {target}

   Checked {N} ADRs and {M} specs against {target}. Found {X} findings.

   ### Findings

   | Severity | Category | Finding | Source | Location |
   |----------|----------|---------|--------|----------|
   | [CRITICAL] | Code vs. Spec | {one-sentence description} | SPEC-XXXX | src/path/file.ts:NN |
   | [WARNING] | Code vs. ADR | {one-sentence description} | ADR-XXXX | src/path/file.ts:NN |
   | [WARNING] | Security Lint | {pattern name}: {matched code}. {remediation} | ADR-0018 | src/path/file.go:NN |
   | [WARNING] | Template Quality | {pattern name}: {description}. {remediation} | ADR-0019 | templates/page.html:NN |

   ### Summary
   - Critical: {N}
   - Warning: {N}
   - Info: {N}
   ```

10. **Add suggested actions** at the end based on findings:
    - If critical issues exist, suggest `sdd-audit {target} --review` for deeper analysis
    - If stale artifact findings exist, suggest `sdd-status` to update
    - If coverage gaps suggest a missing spec, suggest `sdd-spec`
    - Always provide at least one actionable fix suggestion for the highest-severity finding

11. **Handle clean results**: If no drift is found, report:

    ```
    ## Drift Check: {target}

    Checked {N} ADRs and {M} specs against {target}. No drift detected.

    All implementation in {target} aligns with governing ADRs and specs.
    ```

12. **Workspace aggregate output**: When in aggregate mode, use per-module grouping:

    ```
    ## Drift Check: {target}

    Checked {N} ADRs and {M} specs across {K} modules against {target}. Found {X} findings.

    ### [api] Findings

    | Severity | Category | Finding | Source | Location |
    |----------|----------|---------|--------|----------|
    | [CRITICAL] | Code vs. Spec | {description} | SPEC-XXXX | services/api/src/file.ts:NN |

    ### [worker] Findings

    | Severity | Category | Finding | Source | Location |
    |----------|----------|---------|--------|----------|
    | [WARNING] | Code vs. ADR | {description} | ADR-XXXX | services/worker/src/file.ts:NN |

    ### Summary
    | Module | Critical | Warning | Info | Total |
    |--------|----------|---------|------|-------|
    | [api] | N | N | N | N |
    | [worker] | N | N | N | N |
    | **Total** | **N** | **N** | **N** | **N** |
    ```

    If a module has no findings, omit its section and show "No drift detected" in the summary row.

## Severity Assignment Rules

- A finding that contradicts a MUST, SHALL, or MUST NOT requirement is always `[CRITICAL]`
- A finding that contradicts a SHOULD or RECOMMENDED requirement is always `[WARNING]`
- A coverage gap (no governing artifact) is always `[INFO]`
- A stale artifact (status does not match reality) is `[WARNING]`
- An inconsistency between ADR and spec (e.g., ADR says X, spec says Y) is `[CRITICAL]`
- A constitution rule that contradicts the ADR or spec requirement in its `Governs` pointer is `[CRITICAL]`; a dangling or deprecated pointer, and any malformed rule, is `[WARNING]` (Governing: ADR-0037)
- A project with no constitution produces no constitution finding of any kind, including an `[INFO]` suggesting one (Governing: ADR-0037)
- All security lint pattern matches are `[WARNING]` (false positives are acceptable — flag for human review)
- Template quality patterns use their individually defined severity: duplicate scripts and duplicate nav are `[WARNING]`, duplicate forms and framework sprawl are `[INFO]`, dev-only CDN is `[WARNING]`

## Rules

- This skill is always single-agent. It does NOT support `--review`.
- Analyzes three drift categories (Code vs. Spec, Code vs. ADR, ADR vs. Spec), plus Constitution vs. Design when the project has a constitution, plus two code quality scans (Security Lint, Template Quality). Coverage gaps, stale artifacts, and policy violations are NOT checked — use `sdd-audit` for a comprehensive six-category analysis.
- Keep analysis focused and fast. Read only the files relevant to the target, not the entire codebase.
- Always use full artifact identifiers in output: `ADR-0001`, `SPEC-0002`, `Req 3`. Do not abbreviate.
- Include file paths with line numbers in the Location column when possible (e.g., `src/auth/login.ts:45`).
- Use `##` for the top-level heading (report title) and `###` for sections within the report.
- When the target is a single file, the Category column may be omitted from the findings table if all findings are in the same category.
- In workspace aggregate mode, MUST group findings by module under per-module subheadings (Governing: ADR-0016, SPEC-0014 REQ "Cross-Module Aggregation")
- In workspace aggregate mode, MUST include a per-module summary table
- When `--module` is provided, check only that module — do not scan other modules
- **v5.0.0+**: MUST run Tier 3 staleness check on entry per Step 3a — if the index is older than the configured threshold (default 120m, set in the project memory file `AGENTS.md`, `GEMINI.md`, or `CLAUDE.md` under `### SDD Configuration` → `#### Index Freshness` → `**Staleness Threshold**`), trigger silent `qmd update` and emit a one-line note. On fresh, proceed silently (Governing: ADR-0026, SPEC-0019 REQ "Tier 3 Staleness Threshold for Consumer Skills")
- **v5.0.0+**: MUST use `qmd` hybrid retrieval per `{plugin-root}/references/qmd-helpers.md` to identify top-K candidate ADRs/specs; deep-read only those candidates. The pre-v5 read-everything-then-filter path is removed — `qmd` retrieval is the canonical mechanism (Governing: ADR-0024, SPEC-0019 REQ "qmd-Smart Drift Skills")
- **v5.0.0+**: Strict `qmd` gate — when `qmd` has no collections for this repo or is unreachable / errors in Step 3a or Step 4, MUST surface the error, route to `sdd-index` (or fixing `qmd`), and halt the entire check. NEVER fall back to a corpus scan and NEVER run `graph.py`, `static_checks.py`, or partial local-only scans (Security Lint, Template Quality, Constitution vs. Design, PRD validation, or spec pairing) without a working, indexed `qmd` store (Governing: ADR-0024, SPEC-0019 REQ "qmd Assumption in Consumer Skills")
- After Step 3a succeeds, run `graph.py` and `skills/sdd-check/scripts/static_checks.py` (Step 3b) to resolve explicit governing edges and deterministic checks in one pass rather than improvising manual grep loops.
