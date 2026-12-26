<!-- Governing: SPEC-0007 REQ "Tracker Detection", SPEC-0011 REQ "Gitea Native Dependencies" -->

# Gitea Tracker Access Reference

Load this reference on demand **only** when the resolved tracker is Gitea. GitHub- and GitLab-configured repositories do not need to load this file.

## Gitea Access

<!-- Governing: SPEC-0007 REQ "Tracker Detection" -->

Every Gitea operation goes through the `tea` CLI, the way GitHub goes through `gh` and GitLab through `glab`. Do not use a Gitea MCP server, and do not `curl` the API with a token from the environment: agent shells rarely carry one, and a write sent with an empty token fails without anyone noticing.

1. **Resolve the login once per run.** Match the configured `Host` against `tea`'s logins and keep the name:

   ```bash
   tea logins list -o json | jq -r --arg h "{host}" '.[] | select(.url == $h) | .name'
   ```

   No match → stop and ask the user to run `tea login add` for that host. Never ask for, construct, or paste a token.

2. **Pass the login and repo explicitly** on every call: `tea <subcommand> --login {login} --repo {owner}/{repo}`. Useful subcommands: `tea issues ls|create|edit|close`, `tea pulls ls|create|merge|review-comments`, `tea comment`, `tea labels ls`, `tea milestones`, `tea actions runs ls|logs`.

3. **Anything without a subcommand goes through `tea api`**, with paths relative to `/api/v1/`:

   ```bash
   tea api --login {login} [-X METHOD] [-d @body.json | -d @-] repos/{owner}/{repo}/...
   ```

   Common ones: `pulls/{n}.diff` (the diff), `pulls/{n}/reviews` (POST `{event, body}` submits a review), `pulls/{n}/requested_reviewers`, `commits/{sha}/status`, `issues?q=...&type=issues|pulls&state=...&since=...`, `issues/{n}/dependencies`, `milestones`.

4. **`tea api` exits 0 on an HTTP error.** Read the response body (`.message`) or read the object back before reporting success; the exit code proves nothing.

5. **Never `tea --debug` or `tea api -i`** in a recorded session. Both dump raw HTTP detail into the transcript, and debug output can carry the auth header.

## Common Gitea Operations

- **Labels**: List existing labels with `tea labels ls --login {login} --repo {owner}/{repo}` and create missing ones with `tea labels create --login {login} --repo {owner}/{repo} --name {label} --color {hex-no-hash} --description "..."`.
- **Issue edits**: `tea issues edit --login {login} --repo {owner}/{repo} --add-labels {label} {number}` and `--add-assignees {user}`. Close with `tea issues close --login {login} --repo {owner}/{repo} {number}`.
- **Milestones (epic grouping)**: Gitea exposes no project API (`repos/{owner}/{repo}/projects` 404s on 1.27), so group each epic as a milestone with `tea milestones create --login {login} --repo {owner}/{repo}`. Report that a project board, if wanted, must be created in the web UI.
- **Issue search by spec**: `tea api --login {login} 'repos/{owner}/{repo}/issues?q=SPEC-XXXX&type=issues&state=all&limit=50'`
- **PR search by spec**: `tea api --login {login} 'repos/{owner}/{repo}/issues?q=SPEC-XXXX&type=pulls&state=open&limit=50'`, then `repos/{owner}/{repo}/pulls/{n}` for each.
- **Native dependencies**: Read with `GET repos/{owner}/{repo}/issues/{index}/dependencies` and create with `POST repos/{owner}/{repo}/issues/{index}/dependencies` via `tea api --login {login}`; read back to verify since `tea api` exits 0 on errors.
- **PR diffs & reviews**: `tea api --login {login} repos/{owner}/{repo}/pulls/{n}.diff` for diffs and `POST repos/{owner}/{repo}/pulls/{n}/reviews` with `{event, body}` to submit a review.
