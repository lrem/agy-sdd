---
name: sdd-report-friction
description: File a sanitized, user-approved feedback issue against lrem/agy-sdd when an SDD skill causes significant friction — contradicting observed behavior, failing repeatedly, or exposing undocumented edge cases or ambiguity. Always shows the full proposed issue body for approval before submitting.
---

<!-- Governing: ADR-0015 (Markdown-Native Configuration) -->

# Report Friction with the SDD Plugin

> **Antigravity runtime.** This skill is native to Google Antigravity. Resolve `{plugin-root}` as two directories up from this `SKILL.md` and see `{plugin-root}/references/antigravity-runtime.md` for tool conventions, project memory resolution (`AGENTS.md` → `GEMINI.md` → `CLAUDE.md`), and argument handling. Citations of the form `shared-patterns.md § "Section"` refer to one `##` heading in `{plugin-root}/references/shared-patterns.md` — load only that section.

This is a meta-skill: when an SDD plugin skill burns time, breaks, or guides you wrong, you can use this to file a feedback issue against the plugin's own repository (`lrem/agy-sdd`). The user always sees and approves the entire submission first.

## When to use this skill

This skill is for **significant** friction with the SDD plugin specifically — not minor wobbles, not the user's own code, not third-party tools. The threshold is real cost: tokens wasted, work duplicated, instructions that misled. Use it sparingly.

### Examples that QUALIFY (file an issue)

- An `sdd-plan` invocation said "use the canonical Branch Naming pattern from `{plugin-root}/references/shared-patterns.md` § "Branch Naming Conventions"", but that section described a slug algorithm that produced branch names rejected by the tracker. You had to manually fix every branch name.
- `sdd-work` instructed you to send a `FILE_CLAIM` message via `send_message`, but the recipient ID format in `SKILL.md` did not match `invoke_subagent`'s returned `conversationId`. You spent ~8k tokens debugging.
- `sdd-check` told you to scan for "the first `# ` heading" to extract titles, but four files in the corpus had a leading H1 in a comment block, causing wrong titles in every report. `SKILL.md` should specify "first H1 outside frontmatter and outside HTML/comment blocks."
- The same skill failed three times in a row with the same error message. The error came from the skill's own logic, not from the user's environment.

### Examples that DO NOT qualify (don't file)

- A single tool returned an unexpected error and you adapted easily — that's normal operation.
- The user's environment was missing a CLI the skill assumed (e.g., `gh`). That belongs in the user's setup, not as a plugin issue, *unless* the SKILL.md should have done a preflight check and didn't.
- You disagreed with a SKILL.md design choice but it worked correctly. Use `sdd-adr` to propose a change instead.
- You hit a one-off race condition that you couldn't reproduce. File only if you can describe the trigger.
- The user explicitly asked you to do something the skill warned against, and friction resulted from that. That's the user's call to make, not a plugin bug.

## Process

### Step 0: Parse arguments

Extract optional flags from the user's request:
- `--from-file <path>`: Read a user-edited issue/comment body from `<path>` via `read_file` (if missing, report the error and stop). Skip Steps 2–3 (threshold & drafting), still run Step 5 sanitization scan on the loaded body, run Step 6 duplicate search unless `--comment-on` is already set, and require Step 7 approval before Step 8 submission.
- `--title "<title>"`: Override the issue title (new issues only; ignored with `--comment-on`). When `--from-file` is used without `--title`, derive the title from: (1) the first `# ` H1 heading, else (2) the first non-empty line under `## Friction summary`, else (3) the first non-empty non-heading line — capped at ~80 chars.
- `--comment-on <N>`: Post the approved body as a comment on existing issue `#{N}` on `lrem/agy-sdd` (`gh issue comment {N}`) instead of opening a new issue (skip Step 4 label selection; still show the complete sanitized body in Step 7 for explicit approval).
- `--label <name>`: Override the auto-classified secondary label (`bug` / `documentation` / `enhancement` / `usability`).

### Step 1: Preflight — verify gh CLI is available and authenticated

Run these checks in order via `run_command`. If any fails, stop and report the specific remediation.

1. `command -v gh >/dev/null 2>&1` — if missing, output: "The `gh` CLI is not installed. Install from https://cli.github.com/ and re-run." Stop.
2. `gh auth status 2>&1` — if not authenticated, output: "`gh` is not authenticated. Run `gh auth login` and re-run." Stop.
3. Verify network access to the SDD repo: `gh repo view lrem/agy-sdd --json name >/dev/null 2>&1`. If this fails, the user lacks read access to the repo OR the network is down. Output: "Cannot reach `lrem/agy-sdd` via gh. Check network and that your GitHub account can read the repo." Stop.
4. **Check per-conversation throttle marker** at `<Artifact Directory Path>/scratch/sdd-friction-filed` (falling back to `/tmp/sdd-friction-filed-{cwd-hash}` only when no Artifact Directory is active). If it exists, warn: "You already filed an issue this conversation ({prior URL}). File another only if it's a distinctly different friction." Proceed only if the user confirms. Do NOT use this throttle to refuse — the user always wins.

### Step 2: Self-evaluate against the qualification threshold

Before drafting, evaluate the friction against the "When to use this skill" criteria above. If it does not clearly qualify, output a one-line note ("Friction did not meet the report threshold — proceeding without filing.") and stop. The threshold is intentionally high; over-filing dilutes signal in the issue tracker.

A useful self-check: "If the maintainer reads this and asks 'why did the agent file this?', is the answer obviously a plugin defect, not a user error or a one-off?"

### Step 3: Draft the issue body using the canonical template

Use the **Friction Report** template from `{plugin-root}/references/issue-authoring.md` § Body Templates. The template defines seven sections: Friction summary, Affected, What the SKILL.md said vs. what happened, Reproduction context, Workaround used, Estimated cost, Suggested fix (optional).

The "Said vs. Happened" section is the load-bearing one — it gives the maintainer the diff between intent and observed reality. Without it, a friction report is just a complaint. Be honest with severity: "low / I lost ~2k tokens but worked around it" is useful signal; inflating to "high" because you were frustrated is not. Omit "Suggested fix" if you don't have a concrete one — half-baked suggestions are worse than none.

Fill every applicable section. Don't pad.

### Step 4: Determine labels

Two labels go on every issue this skill files:

1. **`skill-friction`** — auto-applied to every issue. Lets the maintainer filter all friction reports cleanly.
2. **One of**: `bug` / `documentation` / `enhancement` / `usability`. Pick based on what you observed:
   - `bug` — SKILL.md instructions produced wrong behavior (the skill is broken)
   - `documentation` — SKILL.md was correct but ambiguous, missing context, or contradictory (the skill works if you guess right)
   - `enhancement` — the skill was missing a capability you needed (the skill is incomplete)
   - `usability` — the skill worked correctly but burned tokens unnecessarily (the skill is inefficient)

If the user's request contains `--label <name>`, use that as the second label and skip the auto-classification.

**Labels are best-effort — the report matters more than its labels.** You are almost always filing into a repo you cannot write to: you are reporting friction from *your* project against *this* plugin. Creating a missing label needs write access, so `gh label create` returns HTTP 404 for an external reporter, and the **Try-Then-Create Label Pattern** in `{plugin-root}/references/shared-patterns.md` § "Try-Then-Create Label Pattern" does not apply here — that pattern assumes write access to the target repo.

This matters because `gh issue create --label` is atomic: if any named label does not exist, the command fails and **no issue is created at all**. Applied naively, a missing label turns a complete, sanitized, user-approved friction report into nothing. So treat labelling as try-then-omit, never try-then-create:

1. Attempt the create with both labels (Step 7/8).
2. If it fails and the error names a single missing label (`could not add label: '{missing}' not found`), retry once keeping the **other** valid label:
   - If `skill-friction` is missing, retry with `--label {second-label}` alone.
   - If `{second-label}` is missing, retry with `--label skill-friction` alone.
3. Only drop all `--label` flags if both labels fail or the error does not identify a single missing label.
4. On success via fallback, tell the user which label(s) could not be applied. Do not retry again, and do not attempt `gh label create`.

Never drop, truncate, or summarize the body to work around a label failure. An unlabelled issue with the full report is a good outcome; a missing issue is not.

### Step 5: Sanitization scan and redaction

Before showing the draft to the user, scan the body for sensitive content, **replace each match with a clear placeholder**, and keep a record of every redaction. The user sees the sanitized body (which is what will be submitted) plus an explicit "what was redacted" list — so they know both what's leaving the machine and what was changed.

The patterns to detect and the placeholder formats are defined canonically in `{plugin-root}/references/issue-authoring.md` § Sanitization. Brief recap (see the reference for the full table and rationale):

- Absolute paths under `/Users/`, `/home/`, `/var/`, `/opt/`, `C:\Users\` → `[REDACTED-PATH]/{basename}` (preserve trailing filename)
- URLs containing `internal`, `corp`, `staging`, `dev.`, `.local`, or non-public TLDs → `[REDACTED-URL]`
- Credential-shaped strings near keywords (`token`, `key`, `secret`, `password`, `bearer`) → `[REDACTED-CREDENTIAL]`
- Email addresses on non-public domains → `[REDACTED-EMAIL]`
- IP addresses → `[REDACTED-IP]`

After scanning, you have:

1. A **sanitized body** — the version that will actually be submitted. All placeholders in place, structure preserved.
2. A **redaction log** — a short list naming what was redacted and where (e.g., `Line 12: 1 absolute path → [REDACTED-PATH]`).

When you present the prompt to the user (Step 7), show:

- The **sanitized body in full** (this is the actual submission)
- The redaction log above or below it, clearly labelled "I sanitized N items before showing you this draft"
- An explicit option for the user to choose "edit then submit" if they want to put any redacted content back (the original values are NOT cached — by design, redaction is destructive; the user can re-add specific values if they decide a particular path or URL was actually safe to share)

This balances two goals: sensitive content does not leak even by inattention, AND the user has full visibility into what's leaving the machine. False positives are acceptable; the user can always edit to put something back.

### Step 6: Duplicate search

Run a search against the SDD repo's existing issues via `run_command`:

```bash
gh issue list --repo lrem/agy-sdd --state all \
  --search "{first 4-6 distinctive words from the friction summary}" \
  --json number,title,state,url --limit 5
```

Surface the top 3 results to the user. If a near-match exists (semantic match on title or summary), include "comment on existing" as a prompt option (Step 7).

### Step 7: User prompt — show the entire submission

When running interactively in Antigravity with an active `<Artifact Directory Path>`, write the complete sanitized draft to `<Artifact Directory Path>/sdd-friction-draft.md` via `write_file` with `ArtifactMetadata: { UserFacing: true, RequestFeedback: true, Summary: "Sanitized friction report draft for lrem/agy-sdd" }`, reference the Artifact link, and present the decision via `ask_question`. When no Artifact Directory is active, render the full sanitized body inline with the layout below.

Offer the choice with `ask_question` or a plain-text numbered list and wait for the answer. The prompt MUST expose the *complete* body (not a summary), the labels that will be applied (or target issue `#{N}` for `--comment-on`), and any sanitization warnings. Options:

1. **Submit as drafted (Recommended once reviewed)** — proceeds to Step 8 with the body exactly as shown
2. **Edit then submit** — write the body to `<Artifact Directory Path>/scratch/sdd-friction-{timestamp}.md` (falling back to `/tmp/sdd-friction-{timestamp}.md` only when no Artifact Directory is active) with `write_file`, output the path and instruction "Edit this file, then re-run `sdd-report-friction --from-file <path>`" (appending `--comment-on {N}` if targeting an existing issue). Stop.
3. **Comment on existing issue #{N}** (only when duplicate search surfaced a match and `--comment-on` is not already set) — proceeds to Step 8 with `--comment-on {N}` instead of opening a new issue
4. **Skip filing** — output "Friction noted but not filed per user choice." Stop.

Show the prompt with this layout:

```
## Proposed issue submission

**Repository**: lrem/agy-sdd
**Title**: {derived or --title issue title; omit for --comment-on}
**Labels**: skill-friction, {second-label}

### Sanitization
I sanitized {N} items before drafting the body shown below:
- Line {X}: {kind} → {placeholder}
- Line {Y}: {kind} → {placeholder}
{If N=0, write "Nothing flagged for sanitization." instead of the bullet list.}

### Duplicate search
{Top duplicates found, with URLs. Or "No similar issues found." if zero matches.}

---

{Full sanitized body — exactly what will be submitted}

---

How do you want to proceed?
```

The user MUST see the entire sanitized body — not a summary. The body shown IS the body submitted (modulo "edit then submit" path).

### Step 8: Execute the chosen action

Always write the **final approved, sanitized body** to `<Artifact Directory Path>/scratch/sdd-friction-{timestamp}.md` (falling back to `/tmp/sdd-friction-{timestamp}.md` only when no Artifact Directory is active) and pass that path via `--body-file` — never pass the raw `--from-file` path directly, so Step 5 redactions are guaranteed to apply.

#### Submit a new issue

```bash
gh issue create \
  --repo lrem/agy-sdd \
  --title "{--title, derived title for --from-file, or first line of friction summary, capped at ~80 chars}" \
  --body-file "{draft-file}" \
  --label skill-friction \
  --label {second-label}
```

If that fails with a label error (`could not add label: '{name}' not found`), **no issue was created** — the command is atomic. Retry once per Step 4's partial-preservation rule: keep the valid label when only one label is missing (dropping only the missing label), and drop all `--label` flags only if both fail or the error doesn't name a single missing label.

Then tell the user which label(s) could not be applied. Do not attempt `gh label create` — filing from your own project means you almost certainly lack write access here, and the 404 costs a round-trip without changing the outcome.

Capture the URL of the created issue from gh's output. Report it to the user.

#### Comment on existing issue

```bash
gh issue comment {N} \
  --repo lrem/agy-sdd \
  --body-file "{draft-file}"
```

Capture the comment URL from gh's output. Report it to the user.

### Step 9: Write throttle marker

After Step 8 succeeds, write the filed URL to the conversation-scoped marker file at `<Artifact Directory Path>/scratch/sdd-friction-filed` (falling back to `/tmp/sdd-friction-filed-{cwd-hash}` only when no Artifact Directory is active) so Step 1 can warn on a subsequent invocation in the same conversation.

### Step 10: Final report

```
## Friction Report Filed

{New issue created OR Comment added to existing issue}

- **URL**: {gh's returned URL}
- **Labels**: {labels actually applied, or "n/a (comment)" for --comment-on / "none (unavailable)" if all dropped}
- **Repo**: lrem/agy-sdd

The maintainer will see this in the `lrem/agy-sdd` issue tracker. No further action needed unless they reply asking for clarification.
```

## Output Templates

### After successful filing (new issue)

(See Step 10 above.)

### After "edit then submit" (mid-flow)

```
## Issue Body Saved for Editing

Wrote the proposed body to `{draft-file}`.

Edit it, then re-run:
`sdd-report-friction --from-file {draft-file}`

Or, if you decide not to file after editing, just delete the file.
```

### After "skip filing"

```
## Friction Noted, Not Filed

The friction with `{skill-name}` was real but you chose not to file. Nothing was submitted to lrem/agy-sdd.

If you change your mind later, you can re-run `sdd-report-friction` (the threshold check will re-evaluate; you may need to re-supply context if a fresh session has lost it).
```

## Rules

- MUST always target `lrem/agy-sdd` regardless of the cwd's git remote — this skill files against the SDD plugin's own repo, NOT against the user's project. Use `--repo lrem/agy-sdd` on every `gh` invocation.
- MUST put the **complete** proposed body in front of the user and get an explicit yes before submitting — via `ask_question` or by printing the body and asking in plain text. Where no answer can be obtained (batch, CI, unattended run) do not submit: leave the drafted body for the user to approve. The user is the final approver; no silent submissions ever.
- MUST run the qualification threshold check (Step 2) before drafting. The threshold is intentionally high; over-filing dilutes signal.
- MUST run the sanitization scan (Step 5) before showing the draft. Replace each match with a clear placeholder (`[REDACTED-PATH]`, `[REDACTED-URL]`, `[REDACTED-CREDENTIAL]`, `[REDACTED-EMAIL]`, `[REDACTED-IP]`) AND surface a "what was redacted" log above the body so the user knows both what is leaving the machine and what was changed. The displayed body is the submitted body — no surprise content gets added or subtracted between display and submission.
- MUST run the duplicate search (Step 6) every time. Cite duplicates in the prompt; offer "comment on existing" as an option when a near-match is found.
- MUST auto-apply the `skill-friction` label to every issue, plus exactly one of {`bug`, `documentation`, `enhancement`, `usability`}.
- MUST capture and surface the issue/comment URL after submission so the user can navigate to it.
- MUST verify `gh` is installed and authenticated before drafting (Step 1) — silent failures during submission are confusing.
- MUST NOT file an issue if the friction was caused by the user's environment, the user's code, the user's misuse of a skill, or a third-party tool. The threshold is "is this a plugin defect?".
- MUST NOT include sensitive content (credentials, internal URLs, full file paths beyond what's necessary) without surfacing it as a sanitization warning first.
- SHOULD respect the per-session throttle (Step 9) — warn before filing a second issue in the same session, but proceed if the user confirms.
- The skill is FOR agents to use against themselves (the SDD plugin), not a general "file a bug" tool — keep the surface narrow.
