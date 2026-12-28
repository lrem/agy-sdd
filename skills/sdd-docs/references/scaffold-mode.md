# Scaffold Mode (Step 3A)

Creates a standalone Docusaurus site at `docs-site/`.

1. **Check for existing docs-site**: Look for `docs-site/` in the project root. If it exists, ask the user before overwriting.

2. **Copy the plugin's Docusaurus templates** using `cp -r` via `run_command` from `{plugin-root}/templates/docusaurus/` to `docs-site/` in the project root.

3. **Customize for the project** by reading (`read_file`) and modifying (`edit_file`) only these files:
   - `docs-site/package.json` -- update the project name from the user's request or inferred from the repo
   - `docs-site/docusaurus.config.ts` -- update title, baseUrl, and GitHub URL for this project
   - **Optionally** customize the `sdd-content` plugin options if your ADRs/specs are in non-standard locations:
     - `adrsDir` (default: `../docs/adrs`)
     - `specsDir` (default: `../docs/openspec/specs`)
     - `outputDir` (default: `../docs-generated`)

   Keep template component return types as `React.JSX.Element` (or `ReactElement` from `'react'`) for React 19 safety; do not replace them with bare `JSX.Element`.

4. **Run `npm install`** in the `docs-site` directory via `run_command`.

5. **Update `.gitignore`**: Check if `.gitignore` exists at the project root. If not, create it with `write_file`. Ensure entries exist to ignore:
   ```
   docs-site/node_modules/
   docs-site/build/
   docs-site/.docusaurus/
   ```
   If `.gitignore` already exists, append any missing entries with `edit_file`.

6. **Report and offer live preview**: Tell the user what was created, then ask via `ask_question` (or plain text): "Docs site created! Want me to start the dev server (`cd docs-site && npm run start`) and open it in Antigravity's browser pane?" If accepted, start the dev server via `run_command` with `IsDaemon: true`, then delegate opening the local URL (e.g., `http://localhost:3000` or the configured `baseUrl`) to Antigravity's built-in `browser` subagent (`invoke_subagent(..., TypeName: "browser", Model: "flash", Role: "Docs Site Previewer")`).

After completion, proceed to **Step 4: Create Manifest** (back in SKILL.md).
