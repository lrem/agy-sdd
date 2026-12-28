---
name: sdd-docs
description: Generate, integrate, or upgrade a Docusaurus documentation site from the project's PRDs, ADRs, and OpenSpec specs. Use when the user asks to generate docs, create a docs site, integrate architecture docs into an existing Docusaurus site, upgrade an SDD docs site, or publish architecture decisions.
---

# Generate Docusaurus Documentation Site

> **Antigravity runtime.** This skill is native to Google Antigravity. Resolve `{plugin-root}` as two directories up from this `SKILL.md` and see `{plugin-root}/references/antigravity-runtime.md` for tool conventions, project memory resolution (`AGENTS.md` → `GEMINI.md` → `CLAUDE.md`), and argument handling. Citations of the form `shared-patterns.md § "Section"` refer to one `##` heading in `{plugin-root}/references/shared-patterns.md` — load only that section.

Transform ADRs and OpenSpec specs (located via the **Artifact Path Resolution** pattern from `{plugin-root}/references/shared-patterns.md` § "Artifact Path Resolution") into a polished documentation website with:

- RFC 2119 keyword highlighting (MUST, SHALL, MAY, etc.)
- ADR cross-reference linking (ADR-0001 becomes a clickable link)
- SPEC cross-reference linking (PREFIX-NNN links to spec requirement anchors)
- Status/Date/Domain badge components
- Requirement box components for spec tables
- Consequence keyword highlighting (Good/Bad/Neutral) in ADRs
- Dark mode support
- Auto-generated sidebars

Supports four modes:
- **Scaffold mode**: Creates a standalone `docs-site/` with its own Docusaurus installation
- **Integration mode**: Generates a build-time plugin into an existing Docusaurus site
- **Upgrade mode**: Updates an existing `.sdd-docs.json`-tracked site with manifest conflict detection
- **Preview mode (`--preview`)**: Renders a zero-install, self-contained HTML architecture & DAG explorer Artifact (via Antigravity `generative_ui` conventions) without Node.js, `npm install`, `docs-site/`, or `.sdd-docs.json`

## Process

### Step 0: Resolve Artifact Paths

<!-- Governing: ADR-0016 (Workspace Mode), SPEC-0014 REQ "Artifact Path Resolution" -->

Follow the **Artifact Path Resolution** pattern from `{plugin-root}/references/shared-patterns.md` § "Artifact Path Resolution" to determine the ADR, spec, and PRD directories. If the user's request includes `--module <name>`, resolve paths relative to that module; otherwise, in a workspace, aggregate across all modules. The resolved ADR directory is `{adr-dir}`, spec directory is `{spec-dir}`, and PRD directory is `{prd-dir}` (default `docs/prds/`, per ADR-0036).

<!-- Governing: ADR-0016 (Workspace Mode), SPEC-0014 REQ "Cross-Module Aggregation" -->

**Cross-module aggregation**: When in aggregate mode (no `--module`, workspace detected), include all modules' artifacts in the docs site. Organize the sidebar navigation by module:

```
Architecture/
├── api/
│   ├── ADRs/
│   │   ├── ADR-0001: Choose REST over GraphQL
│   │   └── ADR-0002: Choose PostgreSQL
│   └── Specs/
│       └── SPEC-0001: Web Dashboard
├── worker/
│   ├── ADRs/
│   │   └── ADR-0001: Choose Redis for queues
│   └── Specs/
│       └── SPEC-0001: Job Processing
└── Overview (cross-module index page)
```

Each module's artifacts are transformed independently and placed under a module-named directory in the docs output. The index page lists all modules with artifact counts. When `--module` is provided, generate docs for that single module only (flat structure, no module subdirectory). When in single-module mode (no workspace), operate normally with the existing flat structure.

### Step 1: Pre-flight Checks

- **If `--preview` is passed**: Skip the Node.js check, Step 2 Docusaurus site detection, and Step 4 `.sdd-docs.json` manifest creation. Validate only that at least one PRD, ADR, or spec exists; if none exist, inform the user and stop. Then jump directly to **Step 3D: Preview Mode (`--preview`)**.
- Check if Node.js is installed (Scaffold/Integration/Upgrade modes only). If not, tell the user: "Node.js is required to run the docs site. Please install it from https://nodejs.org/ and re-run this command (or run `sdd-docs --preview` for a zero-install Artifact explorer)." and stop.
- Check if `{adr-dir}` has any ADR `.md` files
- Check if `{prd-dir}` has any `PRD-*.md` files. PRDs are optional (ADR-0036): when the directory is absent or empty, generate no PRD section and no empty placeholder page. When PRDs exist, give them their own sidebar section ahead of ADRs, matching the `PRD → ADR → spec` lineage, and render each PRD's `governs:` edges as links to the ADR and spec pages it governs.
- Check if `{spec-dir}` has any spec directories (containing `spec.md`). Validate spec pairing per `{plugin-root}/references/shared-patterns.md` § "Spec Pairing Validation".
- If NEITHER has content, tell the user: "No ADRs or specs found. Create some first with `sdd-adr` or `sdd-spec`, then re-run `sdd-docs`." and stop.
- If only one has content, proceed but note which is empty (e.g., "No specs found yet -- the docs site will only include ADRs for now.")

### Step 2: Detect Existing Docusaurus Site and Upgrade State

#### 2.1: Check for upgrade manifest

Check if `.sdd-docs.json` exists at the project root.

**If `.sdd-docs.json` exists:**
- Read and parse the manifest
- Check if the `siteDir` referenced in the manifest still exists on disk
  - **If siteDir exists** → enter **Upgrade Mode** (Step 3C). Skip Steps 2.2 and 2.3.
  - **If siteDir is missing** → warn the user: "Found `.sdd-docs.json` but the site directory `{siteDir}` no longer exists." Use `ask_question` to offer:
    - "Re-scaffold a new docs site" → proceed with **Scaffold Mode** (Step 3A)
    - "Cancel" → stop

**If `.sdd-docs.json` does NOT exist**, continue to Step 2.2.

#### 2.2: Scan for existing Docusaurus sites

Scan the project root for directories containing `docusaurus.config.ts` or `docusaurus.config.js`:

```bash
find . -maxdepth 2 -name 'docusaurus.config.*' -not -path './docs-site/*' -not -path './node_modules/*' 2>/dev/null
```

#### 2.3: Choose mode

**If an existing docs site directory is detected** (`docs-site/` exists or an integration site was found in 2.2) **but no `.sdd-docs.json`**:
- Warn: "Upgrade tracking unavailable — `.sdd-docs.json` not found."
- Use `ask_question` to offer:
  - "Create manifest from current state" → compute SHA-256 checksums of all managed files in the existing site, write `.sdd-docs.json` using the current state as baseline, then enter **Upgrade Mode** (Step 3C)
  - "Continue without upgrade tracking" → proceed to mode selection below
  - "Cancel" → stop

**If an existing non-scaffold Docusaurus site is found** (from Step 2.2), use `ask_question` to let the user choose:
- Option A: "Integrate into {directory}" -- proceed with **Integration Mode** (Step 3B)
- Option B: "Scaffold a new docs site" -- proceed with **Scaffold Mode** (Step 3A)

**If no existing site is found**, proceed directly with **Scaffold Mode** (Step 3A).

---

### Step 3A: Scaffold Mode

Read and follow `{plugin-root}/skills/sdd-docs/references/scaffold-mode.md` with `read_file` for the full scaffold workflow. After completion, proceed to Step 4 below.

---

### Step 3B: Integration Mode

Read and follow `{plugin-root}/skills/sdd-docs/references/integration-mode.md` with `read_file` for the full integration workflow. After completion, proceed to Step 4 below.

---

### Step 3C: Upgrade Mode

Read and follow `{plugin-root}/skills/sdd-docs/references/upgrade-mode.md` with `read_file` for the full upgrade workflow. This handles manifest-based file management, conflict resolution, and new template detection.

---

### Step 3D: Preview Mode (`--preview`)

<!-- Governing: ADR-0004 (Docusaurus docs), ADR-0023 (Artifact Graph), ADR-0038 (Antigravity-Native Port) -->

Zero-install, read-only visual explorer rendered as a standalone Antigravity HTML Artifact using `generative_ui` conventions (no `docs-site/`, no `npm install`, no `.sdd-docs.json`, no Node.js required).

1. **Gather catalog & graph JSON** using the bundled stdlib Python helpers (respecting `--module <name>` when set):
   ```bash
   python3 {plugin-root}/skills/sdd-graph/lib/summary.py catalog --root . [--module <name>] --format json
   python3 {plugin-root}/skills/sdd-graph/lib/graph.py validate --root . [--module <name>] --json
   python3 {plugin-root}/skills/sdd-graph/lib/graph.py orphans --root . [--module <name>] --json
   ```
   Optionally run `graph.py impact <ID> --json` or `graph.py chain <ID> --json` for focused drill-downs. If `orphans --json` exits `1` with `code: "graph-has-errors"`, surface the validation errors in the explorer's Health panel rather than aborting.

2. **Build the standalone HTML Artifact**: Write `<Artifact Directory Path>/sdd-architecture-preview.html` via `write_file` with `ArtifactMetadata: { UserFacing: true, RequestFeedback: false, Summary: "Interactive SDD architecture catalog and DAG explorer" }`:
   - **Standalone side-pane delivery**: Do NOT emit `<agent-embed>` (multi-tab catalog + DAG explorers need full-pane space).
   - **CSP & theming (`generative_ui` conventions)**: Load ONLY Antigravity's allowlisted Tailwind asset (`<script src="https://www.gstatic.com/antigravity/web/dev/tailwindcss.min.js"></script>`). Use zero other external CDNs — render the interactive DAG with inline SVG/Canvas + vanilla JS (no external Mermaid/D3 scripts). Use Antigravity semantic theme tokens (`--background`, `--card`, `--card-border`, `--foreground`, `--muted-foreground`, `--primary`, `--success`, `--warning`, `--error`, `--chart-1`..`--chart-6`), no hardcoded dark/light utility colors, no `:root` color fallbacks, and redraw canvas views on `themechange`.
   - **Explorer features**: Filterable PRD/ADR/Spec catalog (search, status filter, module filter in workspace mode), interactive DAG node selection showing upstream/downstream relationships and clickable `file://` source links, and a Graph Health panel displaying validation diagnostics and orphan lists.

3. **Fallback & report**: If no Artifact Directory is active, inform the user and offer markdown output via `sdd-list` / `sdd-graph` (or full Scaffold mode). Otherwise link to the generated Artifact and share a concise count summary (PRDs/ADRs/specs, edges, warnings, orphans). Do NOT run Step 4 (manifest creation).

---

### Step 4: Create Manifest

Runs after Step 3A or 3B to establish upgrade tracking.

**Determine managed files** based on mode:
- **Scaffold**: files in `docs-site/plugins/sdd-content/`, `docs-site/src/components/`, `docs-site/src/css/`, `docs-site/src/theme/`
- **Integration**: files in `{site}/plugins/sync-spec-docs/`, `{site}/src/components/design-docs/`, `{site}/src/css/design-docs.css`, `{site}/src/theme/MDXComponents.tsx` (if created/modified)

Compute SHA-256 checksum for each file (`shasum -a 256 {file-path}` via `run_command`), then write `.sdd-docs.json` with `write_file`:

```json
{
  "version": "<plugin version from plugin.json>",
  "mode": "scaffold" | "integration",
  "siteDir": "<relative path to site dir>",
  "createdAt": "<ISO 8601>",
  "updatedAt": "<ISO 8601>",
  "files": {
    "<relative-path>": { "checksum": "sha256:<hex-digest>", "managed": true }
  }
}
```

Tell the user: "Created `.sdd-docs.json` with {N} tracked files. Future runs of `sdd-docs` will detect changes and offer upgrades."

---

## Key Template Files Reference

### Scaffold Mode Templates (`templates/docusaurus/`)

The templates directory contains production-ready versions of all files. The `cp -r` approach copies everything; you only need to customize `docusaurus.config.ts` and `package.json`.

#### Docusaurus Plugin (plugins/sdd-content/)
- `index.js` -- Consolidated Docusaurus plugin that:
  - Uses `lib-artifact-transforms` for YAML frontmatter parsing (replaces ~120 lines of custom YAML)
  - Builds the artifact graph per SPEC-0018 edge schema with 5 ADR edge types + 4 spec edge types
  - Generates MDX files from ADRs and specs with badges, RFC 2119 keyword highlighting, cross-references (Governing: ADR-0006, SPEC-0004)
  - Generates index pages (landing page, ADR section, spec section) with sidebar hierarchy diagrams
  - Generates the artifact graph page with stats, full Mermaid flowchart, and orphan lists
  - Implements `getPathsToWatch()` for native Docusaurus hot reload (replaces chokidar-cli + concurrently)

### Integration Mode Templates (`templates/integration/sync-spec-docs/`)

A self-contained Docusaurus plugin with adapted transform scripts.

#### Plugin Entry
- `index.js` -- Docusaurus plugin that runs transforms during `loadContent()` and watches source files via `getPathsToWatch()`

#### Transform Scripts (lib/)
- `transform-adrs.js` -- ADR transforms with parameterized paths
- `transform-openspecs.js` -- OpenSpec transforms with parameterized paths
- `transform-utils.js` -- Shared utilities (RFC 2119 keywords, cross-references, link fixing)
- `mdx-escape.js` -- MDX v3 safety escaping
- `build-spec-mapping.js` -- Spec ID mapping (returns data instead of writing files)
- `generate-index.js` -- Index page generation with parameterized paths

### Shared: React Components (templates/docusaurus/src/components/)

Used by both modes. In scaffold mode, they live at `docs-site/src/components/`. In integration mode, they're copied to `{site}/src/components/design-docs/`.

- `StatusBadge.tsx` -- Status with emoji (accepted, proposed, draft, etc.)
- `DateBadge.tsx` -- Date display with calendar emoji
- `DomainBadge.tsx` -- Domain/category badge
- `PriorityBadge.tsx` -- P0-P4 priority levels
- `SeverityBadge.tsx` -- Critical/High/Medium/Low/Info
- `RFCLevelBadge.tsx` -- Maps RFC 2119 keywords to severity colors
- `RequirementBox.tsx` -- Bordered container for spec requirements with ID anchors
- `Field.tsx` / `FieldGroup.tsx` -- Metadata label-value pairs

### Shared: Theme and CSS (templates/docusaurus/src/)
- `src/theme/MDXComponents.tsx` -- Registers all custom components for use in MDX
- `src/css/custom.css` -- All badge, keyword, component, and dark mode styles

## Rules

- Always read templates from `{plugin-root}/templates/` using `read_file`, don't recreate from memory
- Preserve React 19 compatibility in component templates: return types use `React.JSX.Element` (or `ReactElement` imported from `'react'`), never bare `JSX.Element`
- Configure the Docusaurus site for the current project (title, URLs, etc.)
- The transform scripts must work with the project's actual directory structure
- Don't include OpenAPI plugin config unless the project has an OpenAPI spec
- Keep `spec-emojis.json` and `spec-mapping.json` as generated files (populated by build-spec-mapping.js)
- In integration mode, NEVER overwrite the existing site's `docusaurus.config.ts` wholesale -- only add the plugin entry and CSS import
- In integration mode, ALWAYS namespace components under `design-docs/` to avoid collisions with existing components
- In integration mode, generated files go to `{site}/docs/architecture/` -- this directory is gitignored and regenerated on every build
- Always create `.sdd-docs.json` after a fresh scaffold or integration install (Step 4)
- Never delete or skip manifest creation -- it is required for upgrade tracking
- During upgrades (Step 3C), always ask before overwriting user-modified files
- The manifest `files` object uses project-root-relative paths as keys
- Checksum format is always `sha256:<hex-digest>` (lowercase hex)
- When creating a manifest from an existing site (Step 2.3 "Create manifest from current state"), set all files to `managed: true` and use their current checksums as the baseline
- In workspace aggregate mode, MUST organize docs navigation by module with per-module subdirectories (Governing: ADR-0016, SPEC-0014 REQ "Cross-Module Aggregation")
- In workspace aggregate mode, MUST generate a cross-module index page listing all modules with artifact counts
- In workspace aggregate mode, transform scripts run per-module with output directed to module-named subdirectories
- When `--preview` is passed, MUST NOT require Node.js, MUST NOT run `npm install`, MUST NOT create `docs-site/` or `.sdd-docs.json`, and MUST follow Antigravity `generative_ui` CSP/theming rules (allowlisted gstatic Tailwind script only; inline SVG/Canvas + vanilla JS for the DAG)
- When `--module` is provided, generate docs for that single module only using flat structure
