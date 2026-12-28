---
status: approved
date: 2026-12-28
implements: [ADR-0010, ADR-0037, ADR-0038, ADR-0039]
requires: [SPEC-0007, SPEC-0014, SPEC-0015, SPEC-0019]
---

# SPEC-0009: Parallel PR Review and Response

## Graph Edges

- **Implements:** ADR-0010 — Parallel PR review and response pair orchestration, worktree reuse, and epic closure
- **Implements:** ADR-0037 — Constitution rule-citation verification during PR review
- **Implements:** ADR-0038 — Antigravity-native tool, subagent, and project memory conventions
- **Implements:** ADR-0039 — Two-stage PR review separating a cheap SDD ritual gate from an iterative cold-context adversarial bug catcher
- **Requires:** [SPEC-0007](../sprint-planning/spec.md) — Tracker detection flow and epic/story structure
- **Requires:** [SPEC-0014](../markdown-native-config-and-workspace/spec.md) — Markdown-native configuration and workspace artifact path resolution
- **Requires:** [SPEC-0015](../parallel-agent-coordination/spec.md) — Zero-tolerance conflict-marker CI gate
- **Requires:** [SPEC-0019](../qmd-native-skills/spec.md) — Tier 4 issues sync, `qmd` missing-reference retrieval, and Tier 1 merge updates

## Overview

`sdd-review` automates the PR review-and-merge cycle for PRs produced by `sdd-work` (or targeted explicitly by PR number) using adaptive reviewer-responder pairs. Building on ADR-0010 and updated by ADR-0039, each PR passes through two separate cold-context reviewer roles:

1. **Stage 1 — SDD Ritual Reviewer** (cheap model tier, default `flash`): handles CI verification, spec acceptance criteria, governing ADR compliance, `qmd` missing-reference checks, constitution citation verification (ADR-0037), and cross-artifact ripple analysis, gating Stage 2 until `CLEAN` (up to `Max Rounds`, default `10`).
2. **Stage 2 — Adversarial Bug Catcher** (SDD-free frontier tier — Claude Code Opus with High effort by default, with policy-gated `Gemini Carbon (High)` fallback): inspects the PR branch checked out on disk for logic, contract, boundary, portability, and test-gap defects, iterating with the Responder until zero defects remain (up to `Max Rounds`, default `10`), followed by a conditional cheap Stage 1 ripple check when Stage 2 pushed fix commits.

All tracker review submissions, Responder dispatches, merges, Tier 1 index updates, and parent epic closures are owned by the `sdd-review` lead. See ADR-0010, ADR-0037, ADR-0038, and ADR-0039.

## Requirements

### Requirement: PR Discovery and CLI Flags

`sdd-review` SHALL accept a `SPEC-XXXX` identifier, explicit PR numbers, or no target argument to select open PRs for review. Artifact paths SHALL be resolved using the Artifact Path Resolution pattern from SPEC-0014 (honoring `--module <name>`).

When invoked with the following flags, `sdd-review` SHALL override project memory file configuration for that run:

| Flag | Default / Source | Purpose |
|------|------------------|---------|
| `--pairs N` | `Review > Max Pairs` (default `2`) | Maximum concurrent reviewer-responder pairs |
| `--backend {claude-code\|carbon\|inherit}` | `Review > Bug Catcher Backend` (default `claude-code`) | Stage 2 Adversarial Bug Catcher backend |
| `--max-rounds N` | `Review > Max Rounds` (default `10`) | Per-stage round cap before prompting the user |
| `--no-merge` | off | Approve PRs without merging |
| `--dry-run` | off | Preview target PRs and pair assignments with zero side effects |
| `--module <name>` | none | Resolve artifact paths relative to the named workspace module |

Autonomous `--loop` flags (`--loop`, `--pr`, `--max-iterations`, `--max-prs`, `--max-minutes`, `--max-dollars`, `--lock`, `--resume`, `--budget-file`) are governed by [SPEC-0020](../loop-autonomous-mode/spec.md).

#### Scenario: Discovery by spec number

- **WHEN** a user runs `sdd-review SPEC-0003`
- **THEN** the skill SHALL search for open PRs whose branch names match the spec's issue branch patterns (e.g., `feature/{N}-{slug}`) or whose bodies reference `SPEC-0003`, and SHALL include all matching PRs in the review queue

#### Scenario: Discovery by explicit PR numbers and CLI overrides

- **WHEN** a user runs `sdd-review 101 102 --backend carbon --max-rounds 6 --no-merge`
- **THEN** the skill SHALL fetch exactly PRs `#101` and `#102`, override the Stage 2 backend to `carbon`, cap each review stage at `6` rounds, and refrain from merging approved PRs

#### Scenario: No target argument provided

- **WHEN** a user runs `sdd-review` with no target argument (ignoring flags)
- **THEN** the skill SHALL enumerate available specs under `{spec-dir}/*/spec.md`, read each title, and use `ask_question` to let the user pick which spec's PRs to review

#### Scenario: No open PRs found

- **WHEN** no open PRs match the target
- **THEN** the skill SHALL inform the user and suggest running `sdd-work` to create PRs from planned issues

### Requirement: Tracker Detection

`sdd-review` SHALL detect the tracker using the Tracker Detection flow from SPEC-0007 and SPEC-0014, reading configuration from the active project memory file (`AGENTS.md`, then `GEMINI.md`, then `CLAUDE.md`) and MUST NOT read `.claude-plugin-design.json`. Only GitHub, GitLab, and Gitea are supported because PR/MR review APIs are required. `sdd-review` SHOULD prefer connected Antigravity MCP tools for the tracker when available and MUST fall back to `gh`, `glab`, or `tea` via `run_command`.

#### Scenario: Saved tracker in project memory file

- **WHEN** the active project memory file defines `### SDD Configuration` → `#### Tracker` for GitHub, GitLab, or Gitea and the tracker is reachable
- **THEN** the skill SHALL use that tracker without prompting

#### Scenario: Tracker lacks PR/MR support or is unavailable

- **WHEN** the configured tracker is Beads, Jira, or Linear, or no tracker is detected
- **THEN** the skill SHALL report that `sdd-review` requires a tracker with PR/MR support and exit without taking action

### Requirement: Pre-Review Gates and Context Loading

Before any Stage 1 or Stage 2 review runs, `sdd-review` SHALL execute the following gates and context loads:

1. **Zero-tolerance conflict-marker gate (SPEC-0015)**: Fetch each target PR's full diff and run `python3 {plugin-root}/scripts/sdd-check-conflicts.py --diff -`. This gate MUST run first, before CI checks and before architecture context loading, across every file in the diff. Exit code `0` means clean; exit code `1` means conflict markers detected (flagging `<<<<<<<` and `>>>>>>>` unconditionally, and `=======` only when between a pair in the same file); exit code `2` MUST be treated as an input/diff error and MUST NOT be treated as clean.
2. **Tier 4 issues sync (SPEC-0019)**: Sync the `{repo}-issues` `qmd` collection subject to the 5-minute freshness window. On sync failure, the skill MUST emit a one-line warning and continue using live tracker queries rather than blocking review.
3. **Architecture context loading**: If a governing spec is specified or inferable from PR metadata, read `spec.md`, `design.md` (running Spec Pairing Validation per SPEC-0014), and referenced ADRs. If no spec can be inferred, proceed with general review and note in the report that spec compliance could not be verified.
4. **Constitution resolution (ADR-0037)**: Resolve `{constitution}` once per run per `shared-patterns.md` § "Constitution Resolution" and pass it only to Stage 1. If no constitution file exists, all constitution checks MUST be skipped silently with no prompt or mention in review output.

#### Scenario: Conflict markers detected in PR diff

- **WHEN** `sdd-check-conflicts.py --diff -` exits `1` for PR `#104`
- **THEN** the lead SHALL immediately submit a `REQUEST_CHANGES` review (or `event=COMMENT` with `## SDD Review Verdict: REQUEST_CHANGES` on same-author / bot PRs) listing every offending file path and line number, skip all further review for `#104` even if CI is green, and report it as `"Rejected: conflict markers"`

#### Scenario: Empty or malformed diff stream passed to conflict gate

- **WHEN** `sdd-check-conflicts.py --diff -` exits `2` because stdin was empty or lacked unified diff headers
- **THEN** the skill SHALL report a diff-fetch/input error for that PR and SHALL NOT treat the PR as passing the conflict-marker gate

#### Scenario: Tier 4 sync fails on entry

- **WHEN** syncing `{repo}-issues` fails due to a transient tracker API error
- **THEN** the skill SHALL emit a one-line warning and proceed with live tracker queries for the run

#### Scenario: Missing constitution is silent

- **WHEN** no file exists at the resolved constitution path
- **THEN** the skill SHALL skip constitution verification with no warning, prompt, or comment mentioning constitutions

### Requirement: Pair Orchestration, PR Distribution, and Cold-Context Isolation

`sdd-review` SHALL form adaptive reviewer-responder pairs with count `min(PR count, configured Max Pairs)` (default `Max Pairs` is `2`) and assign PRs round-robin (`PR 1 → Pair 1`, `PR 2 → Pair 2`, `PR 3 → Pair 1`, ...). Up to `Max Pairs` PR pipelines MAY execute concurrently across pairs, including concurrent Stage 2 `claude -p` (or fallback) runs isolated in their respective per-PR worktrees.

Both Stage 1 (SDD Ritual Reviewer) and Stage 2 (Adversarial Bug Catcher) SHALL ALWAYS execute as separate subagents or processes with fresh cold context — they MUST NOT run inline inside an `sdd-work` worker or lead turn (including `N == 1` single-issue runs) — and MUST receive only cold diff, worktree, and artifact pointers with zero author narrative or happy-path summaries.

When subagent spawning fails or is unavailable, `sdd-review` SHALL fall back to single-agent sequential mode obeying context-hygiene rules (`--name-only` plus targeted excerpts instead of full inline diffs) and leaving findings as review comments for human follow-up rather than auto-fixing.

#### Scenario: Adaptive pair count and round-robin assignment

- **WHEN** 5 open PRs are queued with default `Max Pairs = 2`
- **THEN** Pair 1 SHALL receive PRs 1, 3, and 5, and Pair 2 SHALL receive PRs 2 and 4

#### Scenario: Single PR uses one pair with cold reviewer isolation

- **WHEN** only 1 open PR is queued
- **THEN** `sdd-review` SHALL use 1 pair (avoiding idle second-pair agents) and SHALL still dispatch Stage 1 and Stage 2 in separate cold-context subagents/processes with no author summary

#### Scenario: Concurrent Stage 2 runs isolated per PR worktree

- **WHEN** 2 PRs pass Stage 1 simultaneously with `Max Pairs = 2`
- **THEN** `sdd-review` MAY run both Stage 2 Bug Catcher processes concurrently, each scoped to its own `.sdd/worktrees/{branch-name}` directory

#### Scenario: Subagent orchestration unavailable

- **WHEN** spawning reviewer or responder subagents fails
- **THEN** the skill SHALL fall back to single-agent sequential mode using `--name-only` plus targeted excerpts, post findings as tracker comments for human follow-up, and SHALL NOT error out

### Requirement: Stage 1 — SDD Ritual Reviewer Protocol

For each PR, the lead SHALL spawn a cold, read-only Stage 1 subagent via `invoke_subagent` (`Workspace: "inherit"`, cheap model tier `Model: "flash"` by default or configured `Review > Ritual Model`).

Stage 1 SHALL:

1. Verify all CI/CD status checks are green (`gh pr checks` / `statusCheckRollup`, Gitea commit status `success`, or GitLab `head_pipeline.status == "success"`). If any check is failing or pending, Stage 1 MUST stop without reviewing and report the PR as blocked until CI passes.
2. Check the PR diff against spec acceptance criteria (from the linked issue body's `## Requirements` / `## Acceptance Criteria`) and governing ADR decisions.
3. Run `qmd`-aware missing-reference retrieval (SPEC-0019) against `{repo}-adrs` and `{repo}-issues` (`limit: 8`, `minScore: 0.4`). Missing ADR references MUST be raised as findings citing the matched ADR ID and score; missing issue references MUST be surfaced as informational notes. If `qmd` is unreachable or times out per `qmd-helpers.md` § "Error Handling", the skill MUST surface the error and stop (no fallback per ADR-0024).
4. When `{constitution}` exists and the PR body includes `### Owner Rules Applied` (or touches an `## Always ask the owner` decision), verify citations per ADR-0037: misapplied, nonexistent, or retired citations and unasked `## Always ask the owner` decisions MUST be blocking findings; an absent citation alone MUST be a non-blocking note only.
5. Perform **cross-artifact ripple analysis**, verifying whether touched code, CLI flags, schemas, or skills contradict or require matching updates in governing specs, ADRs, `references/*`, `evals/*`, or `docs-site/*` pages.

The Stage 1 prompt MUST NOT instruct the reviewer to hunt for code regressions or general code quality, and Stage 1 MUST NOT raise stylistic concerns that are not spec-relevant. However, Stage 1 MUST NOT be forbidden from reporting real bugs or regressions noticed opportunistically — any real defect caught during Stage 1 SHALL be treated as a valid finding and fixed before Stage 2 runs.

**Gating and multi-round convergence**: Stage 2 MUST NOT start until Stage 1 reports `CLEAN` (zero blocking findings) with passing CI. When Stage 1 reports blocking findings, the lead posts them to the tracker, dispatches the Responder to fix them in the worktree, verifies CI is green, and launches a fresh cold Stage 1 subagent for Round `k + 1`. This loop repeats up to `Max Rounds` (default `10`). If Round `Max Rounds` still reports an unresolved blocking issue, the lead SHALL pause and prompt the user via `ask_question` (`continue +N rounds` [default `+5`] / `stop and mark needs-human-follow-up` / `override and proceed to Stage 2`); in unattended `--loop` runs, it SHALL default to `needs-human-follow-up` without running Stage 2.

#### Scenario: Failing CI blocks Stage 1 review

- **WHEN** PR `#101` has a pending or failing status check
- **THEN** Stage 1 SHALL NOT review the diff, SHALL report `#101` as skipped/blocked on CI, and Stage 2 SHALL NOT run

#### Scenario: Missing ADR reference and cross-artifact ripple detected

- **WHEN** PR `#102` changes a CLI flag in `scripts/sdd-cgg.py` without updating `SPEC-0003` or referencing `ADR-0033` (returned by `qmd` above `0.4`)
- **THEN** Stage 1 SHALL report both the missing `ADR-0033` reference and the cross-artifact ripple omission in `SPEC-0003`, gating Stage 2 until resolved

#### Scenario: Opportunistic bug caught in Stage 1

- **WHEN** Stage 1 notices an obvious logic bug while verifying acceptance criteria
- **THEN** Stage 1 MAY report the bug as a blocking finding, and the Responder SHALL fix it before Stage 2 runs

#### Scenario: Stage 1 reaches Max Rounds unresolved

- **WHEN** Stage 1 Round `10` (with default `Max Rounds = 10`) still finds an unresolved blocking ritual issue
- **THEN** in interactive mode the lead SHALL prompt via `ask_question` (`continue +5` / `needs-human-follow-up` / `override`), and in unattended `--loop` mode SHALL label/mark the PR `needs-human-follow-up` without launching Stage 2

### Requirement: Stage 2 — Cold-Context Adversarial Bug Catcher Protocol

Stage 2 SHALL execute only after Stage 1 reports `CLEAN` and CI is green. Its prompt and context MUST be stripped of all SDD rituals and form checks — NO governing-comment rules, NO frontmatter DAG rules, NO MADR/OpenSpec formatting rules, NO constitution citation tables, NO `qmd` reference-linking ceremony, and NO tracker API instructions.

Before launching Stage 2 for a PR, the lead SHALL ensure `.sdd/worktrees/{branch-name}` exists and is checked out cleanly at the PR's remote HEAD SHA so Stage 2 can read the full repository tree and surrounding callers/callees on disk. Stage 2 SHALL operate strictly as a read-and-probe analyzer: it MUST NOT edit tracked repository files, commit, push, or call GitHub, GitLab, or Gitea APIs. Immediately after each Stage 2 run finishes, the lead SHALL verify `git -C .sdd/worktrees/{branch-name} status --porcelain` is empty; if any tracked modification or untracked probe artifact remains, the lead SHALL revert tracked edits and remove untracked probe files (emitting a one-line warning) before continuing.

Stage 2 SHALL inspect the code and surrounding callers/callees first and foremost. Relevant ADRs, specs, and the linked issue body MAY be provided strictly as supporting background material on intended behavior; Stage 2 MAY flag substantive logic gaps, contradictions, or bugs inside those ADRs or specs while ignoring SDD form and rituals.

Stage 2 MUST perform **static analysis** and MAY perform **dynamic analysis where practical** (read-only or non-mutating local probes, `<cli> --help` checks, targeted boundary tests, or temporary reproductions in `/tmp` or stdin) covering:

1. Pure logic, control-flow, state-machine, data-handling, and concurrency bugs.
2. Empirical verification of external contracts (CLI flags via `--help`, runtime/tool schemas, API signatures, auth and HTTP status edge cases).
3. Failure, empty-input, malformed-pipe, placeholder-output, and numeric boundary (`0`, negative, `NaN`, `Inf`) behavior.
4. Shell, OS, and git-topology portability (macOS Bash 3.2 `set -u`, BSD vs. GNU coreutils, linked git worktrees, submodules, bare repos).
5. Test gaps where mocked tests hide broken real-world contracts.

Stage 2 MUST enforce a **defect-only threshold** — style nits, naming preferences, and speculative refactors MUST NOT be reported — and SHALL return structured JSON to the lead:

```json
{
  "verdict": "CLEAN",
  "findings": []
}
```

When `"verdict"` is `"BUGS_FOUND"`, each entry in `"findings"` MUST include `file`, `line`, `title`, `evidence`, and `fix_guidance`.

#### Scenario: Worktree checked out at PR HEAD and verified clean after probes

- **WHEN** Stage 2 runs against PR `#105` on branch `feature/105-foo`
- **THEN** the lead SHALL first ensure `.sdd/worktrees/feature/105-foo` is checked out at `#105`'s remote HEAD SHA, run Stage 2 with that worktree as its working directory, and verify `git status --porcelain` is empty immediately upon exit

#### Scenario: Accidental probe residue cleaned after Stage 2

- **WHEN** a dynamic probe leaves an untracked file or accidental edit inside `.sdd/worktrees/{branch-name}`
- **THEN** the lead SHALL detect it via `git status --porcelain`, revert tracked changes and delete untracked files, emit a one-line warning, and proceed safely

#### Scenario: Stage 2 reports defect with structured JSON and zero SDD nits

- **WHEN** Stage 2 finds that a Python script invokes an invalid CLI flag (`--format` instead of `-t`) confirmed via `<cli> --help`
- **THEN** Stage 2 SHALL return `"verdict": "BUGS_FOUND"` with `file`, `line`, `title`, `evidence` (quoting the `--help` output), and `fix_guidance`, without mentioning governing comments, frontmatter, or tracker formatting

### Requirement: Bug Catcher Backend Selection and Fallback Policy

`sdd-review` SHALL select the Stage 2 backend from `--backend` (highest precedence), then `Review > Bug Catcher Backend` in the active project memory file, defaulting to `claude-code`:

- **`claude-code` (default)**: Invokes Claude Code CLI headlessly via `run_command` (`BypassSandbox: true`, required for `~/.claude` auth and Anthropic API access) as a fresh cold process (`claude -p --model <Bug Catcher Model> --effort <Bug Catcher Effort> --no-session-persistence`, defaults `opus` and `high`) rooted in `.sdd/worktrees/{branch-name}`, restricted to read-only inspection and safe local verification commands.
- **`carbon`**: Invokes an Antigravity subagent via `invoke_subagent` with `Model: "Gemini Carbon (High)"` and `Workspace: "inherit"`, using the identical SDD-free prompt and structured JSON schema.
- **`inherit`**: Invokes an Antigravity subagent via `invoke_subagent` with `Model: "inherit"` and `Workspace: "inherit"`, using the identical SDD-free prompt and structured JSON schema.

When the selected backend is `claude-code`, fallback behavior SHALL follow `Review > Bug Catcher Fallback` (default `ask-on-error`):

| Condition | Policy | Required Behavior |
|-----------|--------|-------------------|
| `claude` CLI absent (`command -v claude` fails) | `ask-on-error` or `always` | Auto-fallback immediately to `Gemini Carbon (High)`, emit a visible warning, record `bug_catcher_backend: "gemini-carbon-high"` and `fallback_reason: "claude-cli-absent"` |
| `claude` CLI absent | `never` | Halt review on that PR as `errored` / `needs-human-follow-up` without falling back |
| `claude` CLI installed but fails at runtime (auth, quota, timeout, permission denial, non-zero exit) | `ask-on-error` (interactive) | Pause and prompt via `ask_question` showing the captured error: *(1) Fall back to `Gemini Carbon (High)` (this round or remainder of run)*, *(2) Retry Claude Code*, or *(3) Stop and mark `needs-human-follow-up`* |
| `claude` CLI installed but fails at runtime | `ask-on-error` (unattended `--loop`) | Hold the PR as `needs-human-follow-up` without silently falling back; record the event in `gates[]` |
| `claude` CLI installed but fails at runtime | `always` | Auto-fallback to `Gemini Carbon (High)` with warning and `fallback_reason` naming the failure |
| `claude` CLI installed but fails at runtime | `never` | Halt review on that PR as `errored` / `needs-human-follow-up` without falling back |

#### Scenario: claude CLI absent triggers automatic Carbon fallback

- **WHEN** `claude-code` is selected with default fallback `ask-on-error` and `command -v claude` fails
- **THEN** `sdd-review` SHALL automatically dispatch Stage 2 using `invoke_subagent` with `Model: "Gemini Carbon (High)"`, log a visible warning, and record `fallback_reason: "claude-cli-absent"`

#### Scenario: Installed claude CLI fails in interactive mode

- **WHEN** `claude` is on `PATH` but exits non-zero due to auth failure or quota exhaustion in an interactive session with `Bug Catcher Fallback = ask-on-error`
- **THEN** `sdd-review` SHALL pause and prompt via `ask_question` with options to fall back to `Gemini Carbon (High)`, retry Claude Code, or stop and mark `needs-human-follow-up`

#### Scenario: Installed claude CLI fails in unattended loop mode

- **WHEN** `claude` is on `PATH` but fails at runtime during an unattended `--loop` tick with `Bug Catcher Fallback = ask-on-error`
- **THEN** `sdd-review` SHALL NOT silently fall back; it SHALL hold the PR as `needs-human-follow-up` and record the failure in `gates[]`

### Requirement: Stage 2 Iterative Convergence, Declined-Item Digest, and Post-Stage-2 Ripple Check

Once Stage 1 is `CLEAN` and CI is green, `sdd-review` SHALL run Stage 2 for rounds `1..Max Rounds` (default `10`, overridable via `--max-rounds N`):

1. When Stage 2 returns `"verdict": "BUGS_FOUND"`, the lead SHALL post the findings to the tracker, dispatch the Responder to fix them in `.sdd/worktrees/{branch-name}`, run tests, commit, push, and reply per thread, verify CI is green, and then launch Round `k + 1` as a **fresh cold Stage 2 instance** against the updated full PR diff (`base...HEAD`).
2. **Declined-item digest**: Every round MUST start with zero prior reviewer chat history. When `k > 1` and the Responder explicitly declined or rebutted any prior finding (e.g., an intentional spec-backed trade-off or verified false positive), the lead SHALL include a concise declined-item digest (`file:line` plus a 1–2 sentence factual rebuttal) in Round `k`'s prompt so fresh instances do not loop on intentional decisions while still auditing all code from scratch.
3. **Round-`Max Rounds` escalation valve**: If Round `Max Rounds` (default `10`) still returns `"verdict": "BUGS_FOUND"`, automatic iteration MUST halt. In interactive sessions, the lead SHALL prompt via `ask_question`: *(a) Continue for another `N` rounds (default `+5`)*, *(b) Stop and mark the PR `needs-human-follow-up` with remaining findings*, or *(c) Approve and merge anyway*. In unattended `--loop` runs, the lead SHALL take `(b)` (`needs-human-follow-up`, no merge) and record the gate in `history.jsonl`.
4. **Conditional post-Stage-2 ripple check**:
   - If Stage 2 returns `"CLEAN"` on Round 1 with **zero Responder commits** (PR HEAD SHA unchanged since Stage 1 passed), `sdd-review` MUST skip re-running Stage 1 and proceed directly to merge checks.
   - If Stage 2 pushed **one or more Responder fix commits**, `sdd-review` SHALL run one cheap cold Stage 1 (`Model: "flash"` / configured `Ritual Model`) ritual and cross-artifact ripple check on the final HEAD SHA before merge. If that check is `CLEAN` (or after doc/comment-only fixes pass Stage 1), proceed to merge checks. If a ripple fix modifies executable code or scripts, `sdd-review` SHALL re-run Stage 2 once so no executable change bypasses the Bug Catcher.

#### Scenario: Fix commit triggers fresh cold Round 2 with declined-item digest

- **WHEN** Stage 2 Round 1 returns two bugs, the Responder fixes bug 1, declines bug 2 with a factual spec-backed rebuttal, pushes, and CI passes
- **THEN** the lead SHALL spawn a fresh cold Stage 2 Round 2 against the updated `base...HEAD` diff passing only the concise declined-item digest for bug 2

#### Scenario: Round 10 still finds bugs

- **WHEN** Stage 2 Round `10` (with default `Max Rounds = 10`) returns `"verdict": "BUGS_FOUND"`
- **THEN** the lead SHALL stop iterating and ask the user via `ask_question` (`continue +5` / `needs-human-follow-up` / `approve and merge anyway`), or hold as `needs-human-follow-up` in unattended `--loop`

#### Scenario: Clean Round 1 skips post-Stage-2 ripple check

- **WHEN** Stage 2 Round 1 returns `"CLEAN"` and HEAD SHA matches the SHA approved by Stage 1
- **THEN** the lead SHALL skip the post-Stage-2 Stage 1 re-check, record `post_stage2_ripple_checked: false`, and proceed directly to approval/merge checks

#### Scenario: Stage 2 fix commits trigger final ripple check (and re-run on code edit)

- **WHEN** Stage 2 pushes fix commits and later converges to `"CLEAN"`
- **THEN** the lead SHALL run a cold Stage 1 `flash` ripple check on the final HEAD SHA and record `post_stage2_ripple_checked: true`; if resolving a ripple finding edits executable code or scripts, the lead SHALL re-run Stage 2 once before approval/merge

### Requirement: Tracker Review Submission, Responder Protocol, and Merge

The `sdd-review` lead SHALL own all tracker review submissions; Stage 2 MUST NOT submit reviews directly.

- **GitHub**: Cache viewer identity once per run via `gh api user --jq .login` (`HTTP 403` indicates a GitHub App installation token) and fetch `pr.author` (`{is_bot, login}`). When `viewer == pr.author.login` OR (`gh api user` returned `HTTP 403` AND (`pr.author.is_bot == true` or `pr.author.login` matches `app/*` / `*[bot]`)), the lead SHALL submit `event=COMMENT` **directly** with first-line header `## SDD Review Verdict: APPROVE` or `## SDD Review Verdict: REQUEST_CHANGES` (never attempting native `APPROVE` or `REQUEST_CHANGES` first). Otherwise submit native `APPROVE`, `COMMENT`, or `REQUEST_CHANGES` via `gh api repos/{owner}/{repo}/pulls/{number}/reviews`, using line-level comments where applicable.
- **Gitea**: Submit via `tea api --login {login} -X POST repos/{owner}/{repo}/pulls/{number}/reviews -d @-` and re-read `.../reviews` to confirm.
- **GitLab**: Post line and summary threads with `glab mr note create`, use `glab mr approve` for `APPROVE`, or leave unresolved threads (and `glab mr revoke` any prior approval) for `REQUEST_CHANGES`, then confirm via `glab mr note list`.

**Responder protocol**: For blocking Stage 1 or Stage 2 findings, the Responder SHALL reuse `.sdd/worktrees/{branch-name}` (`git pull`) or create it from `{branch-name}`, apply fixes, run relevant tests, commit and push to the PR branch, and reply to each review comment indicating how it was addressed (e.g., `"Fixed in abc1234"`). When declining a finding (conflicting requirements, intentional trade-off, or verified false positive), the Responder SHALL reply with a factual reason and report the concise rebuttal to the lead for the declined-item digest.

**Re-evaluation and merge**: After convergence with passing CI, if `--no-merge` is NOT set:

- On GitHub, inspect `gh pr view {number} --json mergeStateStatus,mergeable`. If `mergeStateStatus == "BLOCKED"`, the lead MUST skip `gh pr merge` cleanly and report `"Approved — ready for human merge (branch protection: BLOCKED)"`.
- Otherwise merge using `Review > Merge Strategy` (default `squash`).
- On split-host setups (tracker host differs from code host), verify the PR body carries no close keyword matching an issue/PR on the code host (rewriting to `Tracker: {tracker-owner}/{tracker-repo}#{issue-number}`) and explicitly close the linked tracker issue after merge.
- After every successful merge, trigger best-effort Tier 1 `qmd` updates of both `{repo}-code` and `{repo}-issues` (SPEC-0019), emitting one-line warnings on failure without failing the merge.

#### Scenario: Same-author or GitHub App bot PR avoids HTTP 422

- **WHEN** `gh api user` matches `pr.author.login` (or returns `HTTP 403` for a bot/`app/*` PR author)
- **THEN** the lead SHALL submit `event=COMMENT` directly with `## SDD Review Verdict: APPROVE` or `## SDD Review Verdict: REQUEST_CHANGES` without first calling `APPROVE` or `REQUEST_CHANGES`

#### Scenario: Branch protection blocks merge

- **WHEN** a PR converges to `APPROVE` with green CI, `--no-merge` is off, and GitHub reports `mergeStateStatus: "BLOCKED"`
- **THEN** the lead SHALL skip `gh pr merge` cleanly and report `"Approved — ready for human merge (branch protection: BLOCKED)"`

#### Scenario: No-merge mode

- **WHEN** a PR converges to `APPROVE` and `--no-merge` IS set
- **THEN** the lead SHALL submit the approval verdict without merging and report `"approved, pending manual merge"`

#### Scenario: Tier 1 index refresh after merge

- **WHEN** a PR is merged successfully
- **THEN** the lead SHALL trigger best-effort Tier 1 `qmd` updates of `{repo}-code` and `{repo}-issues` (emitting a one-line warning if either fails)

### Requirement: Epic Closure on Story Completion

After a successful merge, `sdd-review` SHALL check whether the closed story's parent epic (parsed via `PR Conventions > Ref Keyword`, default `Part of`) should also be closed. If zero open child stories remain under that epic, the skill SHALL close the epic automatically with a comment noting all child stories have merged.

#### Scenario: All stories merged — epic closed

- **WHEN** a PR is merged, the linked story issue is closed, and no other open child stories reference the parent epic
- **THEN** the skill SHALL close the parent epic issue and post `"All child stories have been merged. Closing epic automatically."`

#### Scenario: Some stories still open — epic remains open

- **WHEN** at least one sibling child story under the parent epic remains open
- **THEN** the skill SHALL leave the parent epic open

#### Scenario: No epic reference or closure API error

- **WHEN** the PR body has no epic reference, OR the epic closure API call fails
- **THEN** the skill SHALL skip silently when no epic reference exists, or log a warning in the final report when closure fails, without failing the merge

### Requirement: Dry Run Mode

`sdd-review` SHALL support `--dry-run` to preview which PRs would be reviewed, their CI status, and their round-robin pair assignment without creating worktrees, spawning subagents or `claude -p` processes, submitting reviews, pushing commits, or merging PRs.

#### Scenario: Dry run output

- **WHEN** a user runs `sdd-review 101 102 103 --dry-run`
- **THEN** the output SHALL include the `## Dry Run` heading, a preview table with columns `#, PR, Title, Branch, CI, Pair` assigned round-robin, and end with `"No reviews submitted. No merges performed."` with zero side effects

### Requirement: Configuration Resolution

`sdd-review` SHALL read `### SDD Configuration` → `#### Review` from the active project memory file (`AGENTS.md`, then `GEMINI.md`, then `CLAUDE.md`) per SPEC-0014. `sdd-review` MUST NOT write to the project memory file (consumer only) and MUST NOT read `.claude-plugin-design.json`.

| Key | Default | Values / Purpose |
|-----|---------|------------------|
| `Max Pairs` | `2` | Maximum concurrent reviewer-responder pairs |
| `Merge Strategy` | `squash` | `squash`, `merge`, or `rebase` |
| `Auto Cleanup` | `false` | Auto-remove merged worktrees and branch refs when `true` |
| `Ritual Model` | `flash` | Antigravity subagent tier for Stage 1 SDD Ritual Reviewer |
| `Bug Catcher Backend` | `claude-code` | `claude-code`, `carbon`, or `inherit` |
| `Bug Catcher Model` | `opus` | Model passed to `claude -p --model` |
| `Bug Catcher Effort` | `high` | Effort passed to `claude -p --effort` |
| `Bug Catcher Fallback` | `ask-on-error` | `ask-on-error`, `always`, or `never` |
| `Max Rounds` | `10` | Per-stage round cap before prompting the user |

CLI flags (`--pairs`, `--backend`, `--max-rounds`, `--no-merge`) SHALL override project memory file values for the current run.

#### Scenario: Defaults applied when Review subsection is absent

- **WHEN** the active project memory file omits `#### Review`
- **THEN** `sdd-review` SHALL apply `Max Pairs = 2`, `Merge Strategy = squash`, `Auto Cleanup = false`, `Ritual Model = flash`, `Bug Catcher Backend = claude-code`, `Bug Catcher Model = opus`, `Bug Catcher Effort = high`, `Bug Catcher Fallback = ask-on-error`, and `Max Rounds = 10`

#### Scenario: Project memory file is never modified

- **WHEN** `sdd-review` completes any run (normal, `--dry-run`, or errored)
- **THEN** the active project memory file SHALL remain unmodified

### Requirement: Reporting

`sdd-review` SHALL emit a structured summary report after all PRs complete, preserving the `Results` table (`PR, Title, CI, Review, Merge, Status`) and `Worktrees` counts (`Reused`, `Created`, `Cleaned up`), plus per-PR Stage 1/Stage 2 round counts, Stage 2 backend/fallback reason, post-Stage-2 ripple check status, skipped CI PRs, `Needs Human Follow-up` details, and epic closure status.

#### Scenario: Report contents after mixed batch

- **WHEN** a review run finishes with one merged PR (clean on Stage 2 Round 1), one merged PR using Carbon fallback after 2 Stage 2 rounds plus a final ripple pass, and one PR held at Round 10
- **THEN** the final report SHALL display the `Results` table, `Worktrees` section, `Needs Human Follow-up` section, and Stage 1/Stage 2 round counts, backend/fallback details, and post-Stage-2 ripple status for each PR

### Requirement: Error Handling

`sdd-review` SHALL isolate per-PR errors so a failure on one PR does not abort the rest of the batch (except `qmd` unreachability, which hard-stops per ADR-0024).

#### Scenario: Single PR API or merge conflict failure

- **WHEN** fetching, reviewing, pushing, or merging PR `#102` fails due to a tracker error or merge conflict
- **THEN** the skill SHALL log the PR number and actionable error details, leave `#102` unmerged for human follow-up, and continue processing remaining PRs

#### Scenario: Worktree preservation on failure

- **WHEN** a Responder fails to push or a PR remains unresolved (`needs-human-follow-up`)
- **THEN** the skill SHALL preserve `.sdd/worktrees/{branch-name}` even when `Auto Cleanup = true`

## Implementation

> Call graphs generated from current codebase. Re-run `sdd-spec --update SPEC-0009` after implementation to refresh.

### Requirement-to-Function Mapping

**REQ "Pre-Review Gates and Context Loading"**: functions `sdd-check-conflicts.main()` → `sdd-check-conflicts.scan_diff_text()` (`sdd-check-conflicts._scan_indexed_lines()`)

**REQ "Reporting"** (paired with SPEC-0020 telemetry): functions `sdd-telemetry.cmd_append()` → `sdd-telemetry._build_record_from_args()`, `sdd-telemetry.validate_record()`, `sdd-telemetry.cmd_validate()` → `sdd-telemetry.validate_record()`

### Call Graph

<!-- Call graph: review|responder|conflict|telemetry|worktree|loop|bug, generated 2026-12-28 -->
```mermaid
graph TD
    N0["sdd-check-conflicts._scan_indexed_lines"]
    N16["sdd-telemetry.validate_record"]
    N17["sdd-telemetry._build_record_from_args"]
    N18["sdd-telemetry.cmd_append"]
    N19["sdd-telemetry.cmd_validate"]
    N2["sdd-check-conflicts.scan_diff_text"]
    N21["test_sdd_helpers.run_script"]
    N22["test_sdd_helpers._git"]
    N23["test_sdd_helpers._init_repo"]
    N24["test_sdd_helpers.TestCheckConflicts.test_detects_paired_conflict_markers_in_diff"]
    N25["test_sdd_helpers.TestTrackerSync.test_submodule_resolves_to_submodule_worktree_not_git_modules"]
    N26["test_sdd_helpers.TestStashGuard.test_catches_git_dash_c_worktree_from_main_checkout"]
    N29["build_preview.build_preview_data"]
    N30["build_preview.render_html"]
    N32["build_preview.main"]
    N35["test_build_preview.BuildPreviewTests.test_html_csp_theming_escaping_and_compact"]
    N41["graph.build_graph"]
    N52["test_graph.PrdNodeTests.test_client_review_prd_governing_nothing_is_not_an_orphan"]
    N55["&lt;framework-entry&gt;::test::py-unittest ⟨framework entry callback⟩"]
    N6["sdd-check-conflicts.main"]
    N18 --> N16
    N18 --> N17
    N19 --> N16
    N23 -->|5x| N22
    N24 --> N21
    N25 --> N21
    N25 --> N22
    N25 -->|2x| N23
    N26 --> N22
    N26 --> N23
    N26 -->|3x| N21
    N29 -->|3x| N41
    N32 --> N29
    N32 --> N30
    N35 --> N30
    N35 -->|2x| N29
    N55 -->|entry| N24
    N55 -->|entry| N25
    N55 -->|entry| N26
    N55 -->|entry| N35
    N55 -->|entry| N52
    N6 -->|2x| N2
%% Showing top 20 nodes by connectivity; 36 nodes omitted. Use cgg with --filter to refine.
%% Showing entry points + main flow; internal helpers omitted
```
