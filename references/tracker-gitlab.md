<!-- Governing: SPEC-0007 REQ "Tracker Detection", SPEC-0011 -->

# GitLab Tracker Access Reference

Load this reference on demand **only** when the resolved tracker is GitLab. GitHub- and Gitea-configured repositories do not need to load this file.

## GitLab Access

<!-- Governing: SPEC-0007 REQ "Tracker Detection" -->

Every GitLab step names a `glab` command, the way Gitea steps name `tea` and GitHub steps name `gh`. A connected GitLab MCP server may stand in for a command where it exposes the same operation, but no step depends on one. Do not `curl` the API with a token from the environment.

1. **Check the login once per run** for the configured host (`gitlab.com` unless the `#### Tracker` config or the `origin` remote says otherwise):

   ```bash
   glab auth status --hostname {host}
   ```

   Non-zero exit → stop and ask the user to run `glab auth login --hostname {host}`. Never ask for, construct, or paste a token, and never run `glab auth status --show-token`.

2. **Pass the project explicitly** on every subcommand: `-R {owner}/{repo}`. On GitLab `{owner}` is a namespace path and can hold subgroups (`group/subgroup`), so keep it whole rather than splitting on the first `/`. For any host other than `gitlab.com`, pass the full URL instead (`-R https://{host}/{owner}/{repo}`) so the call cannot land on `gitlab.com`.

3. **Issues and merge requests are numbered separately.** Issues are `#N`, merge requests are `!N`, and each has its own sequence per project, so issue `#12` and MR `!12` are unrelated. `glab issue …` takes an issue number, `glab mr …` takes an MR number. Close keywords (`Closes #N`) go in the MR description and close the issue when the MR merges into the default branch.

4. **Use the long flag for JSON: `--output json`.** The short form differs between commands (`glab issue list` uses `-O`, `glab mr list` and the `view` commands use `-F`), so a short flag copied from one command breaks the next. List commands return 30 items by default; pass `--per-page 100` and walk `--page` for more.

5. **`glab issue list` returns only open issues by default.** Pass `--all` to search every state, `--closed` for closed only. `glab mr list` likewise needs `--all`, `--merged`, or `--closed`.

6. **Useful subcommands**: `glab issue list|view|create|update|close|note`, `glab mr list|view|diff|create|merge|note|approve`, `glab label list|create`, `glab milestone list|create`, `glab issue board create`, `glab ci status|view`. Labels change with `glab issue update {n} --label {add} --unlabel {remove}`; assignees with `glab issue update {n} --assignee "+{username}"`, where `{username}` comes from `glab api --hostname {host} user | jq -r .username` (no `@me` shortcut for writes).

7. **Anything without a subcommand goes through `glab api`**, with paths relative to `/api/v4/` and the project as its URL-encoded path (`group%2Fsubgroup%2Frepo`):

   ```bash
   glab api --hostname {host} [-X METHOD] [-f key=value ...] projects/{encoded-path}/...
   ```

   Common ones: `merge_requests/{n}/diffs` (changed files: add `--paginate --output ndjson` and read `.new_path`), `issues/{n}/links` (POST `target_project_id`, `target_issue_iid`, `link_type` for a dependency), `issues?scope=all&state=all&updated_after={iso-date}&per_page=100` (incremental fetch), `merge_requests/{n}/discussions` (review threads). `glab api` exits non-zero on an HTTP error and prints the `message`, so a failed call is visible; still read a write back before reporting it done.

8. **Merge requests: review, threads, merge.**
   - **CI state** of an MR is `.head_pipeline.status` from `glab mr view {n} -R {owner}/{repo} --output json` (`success` is the only passing value). `glab ci status` reports a *branch*, so pass `--branch {source-branch}` if you use it.
   - **Comments**: `glab mr note create {n} -R {owner}/{repo} -m "..."` for a thread; add `--file {path} --line {n}` for a line comment and `--reply {discussion-id}` to answer an existing thread. `glab mr note list {n} -R {owner}/{repo} --state unresolved --output json` lists open threads with their discussion IDs. Resolve one with `glab api --hostname {host} -X PUT projects/{encoded-path}/merge_requests/{n}/discussions/{discussion-id} -f resolved=true`. (`glab mr note` is marked experimental in glab 1.123; on an older `glab` without it, use the same `merge_requests/{n}/discussions` endpoint through `glab api`.)
   - **Verdicts**: `glab mr approve {n}` approves. GitLab has no "request changes" verdict a CLI can send, so a rejection is a resolvable thread carrying the findings plus `glab mr revoke {n}` if this reviewer approved earlier; unresolved threads block the merge wherever the project requires them resolved.
   - **Merge**: `glab mr merge {n} -R {owner}/{repo} --yes --auto-merge=false --sha {reviewed-head-sha}` plus `--squash` or `--rebase` per config. `--auto-merge` defaults to **on**: without `--auto-merge=false`, a merge requested while a pipeline runs only *schedules* the merge and exits 0. `--sha` refuses the merge if commits landed after the review. Confirm `.state == "merged"` from `glab mr view {n} --output json` before reporting it merged.

9. **Some features are tier-gated.** `blocks` / `is_blocked_by` issue links, group epics, and iterations need GitLab Premium or higher, and the API answers a Free-tier project with an error rather than a downgrade. When a gated write fails, use the Free fallback the calling skill names (a `relates_to` link plus a `Blocked by: #N` body line for dependencies; a milestone for an epic) and say so in the report. Do not retry the gated call.

## Common GitLab Operations

- **Label creation exception (create first, then apply)**: GitLab never returns "label not found" — applying a missing label via `glab issue update --label` or `glab issue create --label` silently auto-creates it with the default color. List labels once per run with `glab label list -R {owner}/{repo} --output json --per-page 100`, create missing ones with `glab label create -R {owner}/{repo} --name {label} --color "#{hex}" --description "..."`, then apply.
- **Issue create/update**: `glab issue create -R {owner}/{repo} --title "..." --description-file {file} --label ... --yes` (prints URL; number follows `/-/issues/`). Update bodies with `glab issue update {n} -R {owner}/{repo} --description-file {file}` (file avoids shell quoting issues). Update labels with `--label {add} --unlabel {remove}` and assignees with `--assignee "+{username}"` (`{username}` from `glab api --hostname {host} user | jq -r .username`).
- **Issue & MR search by spec**:
  - Issues: `glab issue list -R {owner}/{repo} --search "SPEC-XXXX" --all --output json --per-page 100` (`--all` is required to include closed issues).
  - MRs: `glab mr list -R {owner}/{repo} --search "SPEC-XXXX" --output json --per-page 100`, then `glab mr view {n} -R {owner}/{repo} --output json`.
- **Changed files in an MR**: `glab api --hostname {host} projects/{encoded-path}/merge_requests/{n}/diffs --paginate --output ndjson | jq -r .new_path` (`glab mr diff` has no `--name-only` flag).
- **Milestones & boards (epic grouping)**: `glab milestone create -R {owner}/{repo} --title "{epic title}" --description "{spec reference}"`, `glab issue update {n} -R {owner}/{repo} --milestone "{epic title}"`, `glab milestone edit {id} -R {owner}/{repo} --description ...`, and `glab issue board create -R {owner}/{repo} --name "{spec title}"` (label lists via `POST projects/{encoded-path}/boards/{board-id}/lists -f label_id={id}`).
- **Dependencies**: Read via `glab api --hostname {host} projects/{encoded-path}/issues/{n}/links` (treat `link_type: "is_blocked_by"` as blockers). Create via `POST .../issues/{n}/links -f target_project_id={project-id} -f target_issue_iid={blocker} -f link_type=is_blocked_by`; on Free-tier projects where that fails, fall back to `link_type=relates_to` plus a `Blocked by: #{blocker}` body line.
- **Worktree cleanup merge check**: `glab mr list -R {owner}/{repo} --merged --source-branch {branch-name} --output json`.
