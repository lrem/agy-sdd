# Design: Parallel PR Review and Response

## Context

`sdd-review` closes the SDD spec-to-merge pipeline by reviewing, fixing, and merging PRs produced by `sdd-work` (or targeted explicitly by PR number). ADR-0010 introduced adaptive reviewer-responder pairs, worktree reuse, round-robin distribution, and automatic epic closure, capped at a single review-response round. Later ADRs layered Antigravity-native runtime conventions (ADR-0038), conflict-marker gating (ADR-0017 / SPEC-0015), `qmd` missing-reference checks and Tier 1/4 sync (ADR-0024 / ADR-0026 / SPEC-0019), and constitution citation verification (ADR-0037).

ADR-0039 reshapes the reviewer half of `sdd-review` after four recurring classes of substantive bugs slipped past single-pass review: (1) unverified CLI flags and runtime/tool contracts, (2) shell, OS, and git-topology traps, (3) silent false negatives and parser/boundary edge cases, and (4) auth/API edge cases plus cross-artifact ripple omissions. This design aligns SPEC-0009 with Antigravity-native runtime conventions, v5 `qmd` requirements, and ADR-0039's two-stage cold-context review pipeline. See ADR-0010, ADR-0037, ADR-0038, ADR-0039, and SPEC-0009.

## Goals / Non-Goals

### Goals
- Separate mechanical SDD governance rituals (Stage 1, cheap `flash` tier) from SDD-free adversarial bug catching (Stage 2, frontier tier) so neither dilutes the other
- Guarantee fresh cold context for both reviewer roles across every PR and every round — including single-issue (`N == 1`) `sdd-work` Post-PR Chains
- Provide cross-model and cross-harness diversity via headless `claude -p --model opus --effort high`, with policy-gated fallback to `Gemini Carbon (High)`
- Iterate both stages to convergence up to `Max Rounds` (default `10`), passing only a concise declined-item digest across Stage 2 rounds, and pause for human input at the round cap
- Avoid paying for redundant Stage 1 re-runs on clean Round-1 Stage 2 passes, while verifying cross-artifact ripples whenever Stage 2 pushed fix commits
- Process up to `Max Pairs` PR pipelines concurrently using isolated per-PR `.sdd/worktrees/{branch-name}` checkouts with post-probe cleanliness checks
- Preserve ADR-0010 mechanics: adaptive pairs, round-robin distribution, worktree reuse, squash merge default, `--dry-run`, `--no-merge`, GitHub same-author/bot `COMMENT` verdict headers, `BLOCKED` handoff, and automatic parent epic closure

### Non-Goals
- Replacing human review for Round-10 deadlocks or branch-protected PRs (`mergeStateStatus: BLOCKED`)
- Allowing the Stage 2 Bug Catcher to edit tracked repository files, commit, push, or call tracker APIs
- Writing to the project memory file (`AGENTS.md` / `GEMINI.md` / `CLAUDE.md`) — `sdd-review` is a configuration consumer only
- Supporting trackers without PR/MR review APIs (Beads, Jira, Linear)

## Decisions

### 1. Two separate cold-context reviewer roles (Stage 1 Ritual Gate vs. Stage 2 Bug Catcher)

**Choice**: Replace the single combined reviewer with two sequential, cold-context roles: a cheap Stage 1 SDD Ritual Reviewer (`Model: "flash"`) that gates an SDD-free Stage 2 Adversarial Bug Catcher.
**Rationale**: Putting SDD rituals, constitution tables, `qmd` citation checks, and tracker API formatting in the same prompt as bug hunting biases the reviewer toward checking a compliance rubric instead of trying to break code. Splitting the roles also keeps frontier quota out of PRs that fail CI, carry conflict markers, miss acceptance criteria, or omit cross-artifact updates. Removing explicit regression-hunting instructions from Stage 1 (without forbidding opportunistic catches) keeps Stage 1 fast and cheap while accepting any real bug it spots early.
**Alternatives considered**:
- Single combined frontier reviewer: Retains ceremony dilution and burns frontier tokens on mechanical checks
- Parallel two-reviewer fan-out: Wastes Opus quota on PRs that fail Stage 1 gates

### 2. Tracker-agnostic read/test-only Bug Catcher boundary and per-PR worktree checkout

**Choice**: Check out `.sdd/worktrees/{branch-name}` cleanly at the PR's remote HEAD SHA before Stage 2 runs, run Stage 2 strictly as a read-and-probe analyzer emitting structured JSON (`verdict`, `findings[]`), verify `git status --porcelain` is empty immediately afterward, and allow up to `Max Pairs` concurrent Stage 2 runs isolated by worktree.
**Rationale**: Empirical verification (reading surrounding callers/callees, running `<cli> --help`, probing boundary inputs) requires the real branch checkout on disk, not just a unified diff string. Isolating each PR in its own `.sdd/worktrees/{branch-name}` allows parallel pairs to run concurrently without interfering with one another or the lead's main checkout. Keeping tracker submission in the `sdd-review` lead ensures identical Bug Catcher prompts across Claude Code and Carbon fallback and zero tracker/bot-header clutter inside Stage 2.
**Alternatives considered**:
- Bug Catcher posts directly to GitHub/GitLab/Gitea: Leaks tracker API quirks and bot `HTTP 422` rules into the SDD-free analyzer prompt
- Serializing Stage 2 across pairs: Sacrifices pair parallelism when each PR already has its own isolated worktree
- Inspecting only the diff without a worktree checkout: Blocks reading callers/callees and dynamic local probing

### 3. Headless Claude Code (Opus, High effort) primary with policy-gated `Gemini Carbon (High)` fallback

**Choice**: Default Stage 2 to `claude -p --model opus --effort high --no-session-persistence` via `run_command` (`BypassSandbox: true`, rooted in the PR worktree). Under default `Bug Catcher Fallback = ask-on-error`, auto-fall back to `invoke_subagent` with `Model: "Gemini Carbon (High)"` when `claude` is absent from `PATH`, but pause and ask the user (interactive) or hold as `needs-human-follow-up` (unattended `--loop`) when `claude` is installed and fails at runtime.
**Rationale**: Antigravity's `invoke_subagent.Model` enum does not currently expose Claude models, so a Gemini or Orchestrator parent cannot cross-spawn an in-harness Claude Opus subagent. Invoking `claude -p` headlessly delivers cross-model and cross-harness diversity. Differentiating "not installed" (smooth auto-fallback) from "installed but broken" (explicit visibility) prevents silently masking auth expiry, quota exhaustion, or misconfiguration while keeping zero-config installs functional.
**Alternatives considered**:
- Always auto-fallback on any failure: Silently masks expired auth or exhausted Claude Code quota
- Hard-fail when `claude` is absent: Breaks users running purely inside Antigravity without Claude Code CLI

### 4. Multi-round convergence (`1..10`), declined-item digest, and conditional post-Stage-2 ripple check

**Choice**: Allow both Stage 1 and Stage 2 to iterate up to `Max Rounds` (default `10`, overridable via `--max-rounds N`) using a fresh cold reviewer instance each round. Pass a concise declined-item digest (`file:line` + 1–2 sentence factual rebuttal) on Stage 2 Round `k > 1`. Pause for the user at Round `Max Rounds` (defaulting to `needs-human-follow-up` in unattended `--loop`). Run one final cold `flash` Stage 1 ripple check after Stage 2 converges **only** when Stage 2 pushed commits (re-running Stage 2 once if resolving a ripple finding edits executable code or scripts).
**Rationale**: Fix commits pushed after a review frequently leave defects partially resolved or introduce new bugs; ADR-0010's 1-round cap stopped right when fresh verification mattered most. Starting each round cold avoids confirmation bias on the reviewer's prior narrative, while the declined-item digest prevents infinite loops over intentional spec-backed trade-offs. Skipping the post-Stage-2 ripple check when Stage 2 Round 1 made zero edits keeps the clean-PR fast path inexpensive.
**Alternatives considered**:
- Single round per ADR-0010: Leaves fix-commit regressions and secondary bugs uncaught
- Unbounded rounds: Risks runaway spend and oscillation on disputed findings
- Always re-run Stage 1 after Stage 2: Wastes a pass when HEAD SHA did not change
- Reuse one warm Stage 2 conversation across rounds: Risks anchoring the reviewer on its own Round 1 framing

### 5. Pair distribution, tracker identity handling, squash merge, and epic closure

**Choice**: Retain ADR-0010's adaptive pair count (`min(PR count, Max Pairs)`), round-robin distribution, Responder worktree reuse, squash merge default, and automatic parent epic closure; add GitHub same-author / App-bot `event=COMMENT` verdict-header pre-checks and `mergeStateStatus == "BLOCKED"` human-merge handoff.
**Rationale**: Round-robin fits independent issue-scoped PRs with minimal scheduling complexity. Detecting `viewer == pr.author.login` or GitHub App `HTTP 403` before submitting avoids guaranteed `HTTP 422` retries. Checking `mergeStateStatus` avoids noisy merge failures on branch-protected repos.

## Architecture

### Multi-pair pipeline flowchart

```mermaid
flowchart TD
    A["sdd-review (SPEC-XXXX or PR numbers)"] --> B["Resolve config (AGENTS.md -> GEMINI.md -> CLAUDE.md) + CLI flags"]
    B --> C["Conflict-marker gate (sdd-check-conflicts.py) + Tier 4 issues sync"]
    C --> D["Load specs, ADRs, constitution + adaptive pairs (round-robin)"]

    D --> S1["Stage 1: Cold SDD Ritual Reviewer (flash, rounds 1..Max Rounds)"]
    S1 --> S1Ok{"Stage 1 CLEAN + CI green?"}
    S1Ok -->|"No, round < Max Rounds"| S1Fix["Lead posts findings -> Responder fixes in worktree -> CI green"]
    S1Fix --> S1
    S1Ok -->|"No, round == Max Rounds"| S1Gate["Ask User (continue / needs-human / override)"]
    S1Gate -->|"Needs human"| Human["Label needs-human-follow-up (preserve worktree)"]
    S1Gate -->|"Continue"| S1Fix

    S1Ok -->|"Yes"| WT["Ensure .sdd/worktrees/{branch} cleanly at PR HEAD SHA"]
    WT --> BE{"Stage 2 Backend?"}
    BE -->|"claude-code & ready"| Opus["claude -p --model opus --effort high"]
    BE -->|"claude-code absent"| FallWarn["Warn + fallback_reason: claude-cli-absent"]
    BE -->|"claude-code error"| ErrMode{"ask-on-error?"}
    ErrMode -->|"Interactive"| AskErr["Ask User (Carbon / retry / stop)"]
    ErrMode -->|"Unattended --loop"| Human
    AskErr -->|"Retry"| Opus
    AskErr -->|"Stop"| Human
    AskErr -->|"Carbon"| Carbon["invoke_subagent: Gemini Carbon (High)"]
    BE -->|"carbon"| Carbon
    FallWarn --> Carbon
    BE -->|"inherit"| Inherit["invoke_subagent: inherit"]

    Opus --> CleanWT["Verify git status --porcelain clean"]
    Carbon --> CleanWT
    Inherit --> CleanWT
    CleanWT --> S2Ok{"Stage 2 CLEAN?"}
    S2Ok -->|"BUGS_FOUND, round < Max Rounds"| S2Fix["Lead posts findings -> Responder fixes -> Digest updated -> CI green"]
    S2Fix --> WT
    S2Ok -->|"BUGS_FOUND, round == Max Rounds"| S2Gate["Ask User (continue +5 / needs-human / merge)"]
    S2Gate -->|"Continue"| S2Fix
    S2Gate -->|"Needs human"| Human
    S2Gate -->|"Merge anyway"| MergeGate

    S2Ok -->|"Yes (0 bugs)"| Pushed{"Stage 2 pushed commits?"}
    Pushed -->|"No"| MergeGate{"--no-merge or BLOCKED?"}
    Pushed -->|"Yes"| Ripple["Final cold Stage 1 ripple check (flash)"]
    Ripple --> RipOk{"Ripple clean?"}
    RipOk -->|"Yes"| MergeGate
    RipOk -->|"Doc/comment fix"| Ripple
    RipOk -->|"Executable code/script fix"| WT

    MergeGate -->|"Yes"| Manual["Approved, pending manual merge / BLOCKED handoff"]
    MergeGate -->|"No"| Merge["Merge (squash default) + Tier 1 qmd update + epic close check"]
    Merge --> Report["Final Report"]
    Manual --> Report
    Human --> Report
```

### Per-PR sequence

```mermaid
sequenceDiagram
    participant Lead as sdd-review Lead
    participant Ritual as Stage 1 Ritual (flash)
    participant Catcher as Stage 2 Bug Catcher (Opus High / Carbon High)
    participant Responder as Responder (.sdd/worktrees/{branch})
    participant Tracker as Tracker API (GH / GL / Gitea)

    Lead->>Tracker: Fetch diff (conflict-marker gate + Tier 4 sync)
    loop Stage 1 rounds 1..Max Rounds
        Lead->>Ritual: Cold diff, specs, ADRs, constitution, qmd refs
        Ritual-->>Lead: Ritual/ripple findings or CLEAN
        opt Blocking findings
            Lead->>Tracker: Post Stage 1 review (COMMENT header if same-author/bot)
            Lead->>Responder: Fix findings in worktree, push, reply
            Responder-->>Lead: Updated HEAD SHA + CI green
        end
    end

    Lead->>Lead: Ensure PR worktree checked out cleanly at HEAD SHA
    loop Stage 2 rounds 1..Max Rounds
        Lead->>Catcher: Fresh cold SDD-free prompt + worktree + supporting specs/ADRs + declined digest
        Catcher-->>Lead: JSON verdict (CLEAN or BUGS_FOUND + findings[])
        Lead->>Lead: Verify git status --porcelain clean (revert/remove residue)
        opt BUGS_FOUND
            Lead->>Tracker: Post Bug Catcher findings
            Lead->>Responder: Fix defects, test, push, reply (or record rebuttal)
            Responder-->>Lead: Updated HEAD SHA + declined-item notes + CI green
        end
    end

    opt Stage 2 pushed 1+ fix commits
        Lead->>Ritual: Final cold ripple check on final HEAD SHA
        Ritual-->>Lead: CLEAN (or fix; executable edits re-run Stage 2 once)
    end

    Lead->>Tracker: Submit APPROVE verdict, check mergeStateStatus, merge if allowed
    Lead->>Lead: Tier 1 qmd update ({repo}-code, {repo}-issues) + parent epic closure check
```

### Project memory file configuration (`AGENTS.md` / `GEMINI.md` / `CLAUDE.md`)

```markdown
### SDD Configuration

#### Review
- **Max Pairs**: 2
- **Merge Strategy**: squash
- **Auto Cleanup**: false
- **Ritual Model**: flash
- **Bug Catcher Backend**: claude-code
- **Bug Catcher Model**: opus
- **Bug Catcher Effort**: high
- **Bug Catcher Fallback**: ask-on-error
- **Max Rounds**: 10
```

## Risks / Trade-offs

- **Higher latency and separate Claude Code quota** → Staged gating ensures Stage 2 runs only after Stage 1 and CI pass; clean Round-1 Stage 2 runs skip the final ripple pass; `--backend carbon` or `Bug Catcher Fallback = always` remain available when Claude Code quota is tight.
- **Headless `claude -p` requires `BypassSandbox: true` and auth/network health** → Differentiated `ask-on-error` policy auto-falls back when absent while surfacing installed-but-broken errors immediately (holding conservatively in unattended `--loop`).
- **Concurrent `claude -p` runs may trigger provider rate limits** → Users encountering throttling can reduce `Max Pairs` (or pass `--pairs 1`); errors follow the documented fallback policy cleanly rather than hanging or corrupting worktrees.
- **Dynamic probes could accidentally leave files in the worktree** → Mandatory post-probe `git status --porcelain` check reverts tracked modifications and removes untracked probe files with a warning.
- **Looping forever on disputed findings** → Defect-only threshold, declined-item digest on Round `k > 1`, and the Round-`Max Rounds` (`10`) user escalation valve bound every PR.
- **Worktree drift or uncommitted state** → Responders `git pull` and verify branch identity; failed/unresolved PR worktrees are always preserved even when `Auto Cleanup = true`.
- **Tracker API rate limits and merge conflicts** → Per-pair sequential handling naturally paces API calls; single-PR failures and merge conflicts are isolated and reported without halting the batch.

## Migration Plan

All new `#### Review` keys are optional and default to conservative values matching ADR-0039. Existing repositories without the new keys continue working immediately: environments without `claude` CLI auto-fall back to `Gemini Carbon (High)` with a visible warning, and `sdd-review --no-merge` / `--dry-run` retain their existing safety semantics. Implementation updates `skills/sdd-review/SKILL.md`, `skills/sdd-work/SKILL.md`, `references/antigravity-runtime.md`, `references/shared-patterns.md`, `references/loop-telemetry.md`, `scripts/sdd-telemetry.py`, and `evals/`.

## Open Questions

- Should `sdd-review` expose a `--no-ripple-recheck` escape hatch for pure-formatting Stage 2 fixes, or is keeping the conditional check automatic preferable?
- Should Stage 2 pass a configurable wall-clock timeout per `claude -p` invocation (e.g., `Bug Catcher Timeout Minutes`) to prevent rare stalled headless calls?
- Should a future ADR explore Antigravity's local `ConversationService` (`CreateConversation`) to draw on Antigravity-bundled Claude Opus quota once its programmatic model-slug contract is verified stable?

## Clarification Log

| Round | Q# | Question | Decision |
|-------|----|----------|----------|
| 1 | Q1 | Update only `SPEC-0009` or also align `SPEC-0020`? | Update both `SPEC-0009` (`parallel-pr-review`) and `SPEC-0020` (`loop-autonomous-mode`) together so both specs governed by ADR-0039 stay consistent. |
| 1 | Q2 | How broadly should existing `SPEC-0009` prose be modernized? | Full Antigravity-native + v5 baseline alignment alongside ADR-0039 (replace legacy `.claude-plugin-design.json`, `TeamCreate`, and `.claude/worktrees/` references; include conflict-marker, CI, `qmd`, constitution, and bot/`BLOCKED` rules). |
| 1 | Q3 | Where should Stage 2 inspect/probe on disk, and how should multi-PR concurrency work? | Check out `.sdd/worktrees/{branch-name}` at PR HEAD with post-probe `git status --porcelain` cleanliness check, and run up to `Max Pairs` Stage 2 `claude -p` processes concurrently. |
| 1 | Q4 | Add CLI overrides and where should the 5 new review telemetry fields live? | Expose `--backend` and `--max-rounds` on `sdd-review`, and store `ritual_rounds`, `bug_catcher_rounds`, `bug_catcher_backend`, `fallback_reason`, and `post_stage2_ripple_checked` per-PR inside `tracked_prs[]` entries. |
| 1 | Q5 | Which frontmatter graph edges and Step 4b call-graph option should be used? | Full edges (`implements: [ADR-0010, ADR-0037, ADR-0038, ADR-0039]`, `requires: [SPEC-0007, SPEC-0014, SPEC-0015, SPEC-0019]`; plus `ADR-0030` and `ADR-0039` on `SPEC-0020`), and probe `scripts/sdd-cgg.py` first (`cgg` returned `status: "ok"` with 20 nodes and 36 omitted, embedded in `SPEC-0009` `## Implementation`). |
