---
status: accepted
date: 2026-12-28
decision-makers: Remigiusz Modrzejewski (lrem)
extends: [ADR-0010, ADR-0028, ADR-0030, ADR-0038]
governs: [SPEC-0009, SPEC-0020]
related: [ADR-0034, ADR-0037]
---

# ADR-0039: Two-Stage PR Review — Cheap SDD Ritual Gate Followed by Iterative Cold-Context Adversarial Bug Catcher

## Context and Problem Statement

While developing the `agy-sdd` plugin itself, four recurring classes of substantive bugs slipped past the existing `sdd-work` and `sdd-review` workflow and were caught only during external Claude Code reviews: (1) unverified external CLI flags and runtime/tool API contracts, (2) shell, OS, and git-topology portability traps (such as macOS Bash 3.2 `set -u`, BSD vs. GNU utilities, and linked worktrees/submodules), (3) silent false negatives on empty/malformed inputs and parser/numeric boundary edge cases, and (4) auth/API status edge cases alongside cross-artifact spec/ADR/docs-site ripple omissions.

Four compounding root causes explain why `sdd-review` missed these defects:

1. **Ceremony dilution and spec-checklist bias**: Almost all of `skills/sdd-review/SKILL.md` is dedicated to SDD rituals (conflict markers, Tier 4 sync, `qmd` missing-reference retrieval, constitution citation verification, bot/same-author `HTTP 422` handling, Tier 1 index updates, and epic closure). Actual code quality was reduced to a single line and constrained by the rule that reviews *"MUST reference specific spec acceptance criteria"*.
2. **Model down-tiering and Orchestrator executor inheritance**: `sdd-review` routed Stage 1 and `size/S`–`size/M` reviews to `Model: "flash"`, while `Model: "inherit"` during an Orchestrator execution turn inherits the cheaper executor model rather than the frontier planner. Explicit `Model: "flash"` even downgraded manual Claude Opus review sessions.
3. **Correlated same-family blind spots**: Reviewing Gemini-authored code exclusively with a Gemini model shares the priors behind plausible-looking CLI flag and API hallucinations (especially when mocked unit tests pass).
4. **Context anchoring**: Inline `N == 1` execution inside `sdd-work` and author-framed prompts anchor the reviewer on the implementation's happy path rather than trying to break it from a cold start.

How should `sdd-review` separate mechanical SDD compliance from deep, SDD-free adversarial bug-finding across cold-context subagents, integrate Claude Code (Opus, High effort) with an Antigravity fallback (`Gemini Carbon (High)`), and iterate to defect convergence while controlling cost?

## Decision Drivers

* **Bug-detection depth over artificial round caps**: Fixes pushed to address review findings risk leaving defects only partially resolved or introducing new bugs, so each fix commit must be re-reviewed (and followed by further fixes if needed) until zero defects remain rather than stopping prematurely at ADR-0010's single round.
* **Cognitive separation**: Keep SDD governance rituals, formatting checks, and cross-artifact ripple scanning completely separate from SDD-free defect hunting so neither dilutes the other.
* **Cold-context isolation and cross-model diversity**: Both reviewer roles must start without author narrative; running the bug catcher in Claude Code (Opus, High effort) breaks correlated blind spots, while `Gemini Carbon (High)` provides a capable Antigravity fallback.
* **Cost control via staged gating**: Run the cheap mechanical SDD ritual gate first so expensive frontier analysis is spent only on PRs that already pass CI, conflict markers, spec checks, and cross-artifact ripple checks.
* **Bounded convergence with human escalation**: Iterative bug-catching loops must converge on defect-only findings and pause for the user if Round 10 still uncovers a new bug.
* **Tracker-agnostic boundary and existing workflow compatibility**: Analyzers must remain free of tracker API ceremonies and compose cleanly with `sdd-work`'s Post-PR Chain (ADR-0030) and `--loop` autonomous mode (ADR-0028).

## Considered Options

* **Option 1 — Single combined reviewer with upgraded model tier**: Keep ADR-0010's single reviewer role and 1-round limit, escalate its model to frontier tier, and expand its prompt with bug-hunting guidance.
* **Option 2 — Parallel two-reviewer fan-out (single round)**: Run a cheap SDD Ritual Reviewer and an Adversarial Bug Catcher concurrently in one bounded round.
* **Option 3 — Staged two-reviewer pipeline with cold-context subagents and iterative convergence**: Run a cheap Stage 1 SDD Ritual Reviewer (rounds `1..10`) to gate an expensive Stage 2 SDD-free Adversarial Bug Catcher in Claude Code (Opus, High effort) with a `Gemini Carbon (High)` fallback (rounds `1..10`), followed by a conditional cheap Stage 1 ripple check when Stage 2 pushed fixes.
* **Option 4 — Ritual-only `sdd-review` with manual external review**: Narrow `sdd-review` strictly to SDD rituals and `--no-merge` handoff, leaving all bug hunting to manual human or out-of-band Claude Code runs.

## Decision Outcome

Chosen option: **"Option 3 — Staged two-reviewer pipeline with cold-context subagents and iterative convergence"**, because it isolates SDD bureaucracy from deep bug hunting, gates expensive Opus compute behind a cheap mechanical pass, adds cross-harness and cross-model diversity, and replaces the brittle 1-round cap with convergence-driven iteration bounded by a Round-10 user escalation valve.

### Sub-decision 1: Two Separate Cold-Context Reviewer Roles

Both reviewers SHALL ALWAYS execute as separate subagents or processes with fresh cold context — never inline inside an `sdd-work` worker or lead turn (including `N == 1` single-issue runs) — and MUST receive zero author narrative or happy-path summaries. They receive only diff/repository/artifact pointers.

* **Stage 1 — SDD Ritual Reviewer** (cheap tier, default `Model: "flash"` via `invoke_subagent` with `Workspace: "inherit"`):
  * Executes the conflict-marker gate (`scripts/sdd-check-conflicts.py`), CI green check, spec acceptance-criteria check, governing ADR compliance, `qmd` missing-reference retrieval (`{repo}-adrs`, `{repo}-issues`), constitution rule-citation verification (ADR-0037), and **cross-artifact ripple analysis** (checking whether touched code, CLI flags, schemas, or skills contradict or require matching updates in governing specs, ADRs, references, evals, or `docs-site` pages).
  * Removes the explicit instruction to hunt for regressions or general code quality, **without forbidding** it from reporting bugs or regressions noticed opportunistically — any real defect caught on the cheap pass is accepted and fixed before Stage 2 spends frontier quota.
* **Stage 2 — Adversarial Bug Catcher** (frontier tier, fresh cold context, SDD-free prompt):
  * Prompt and context MUST be stripped of all SDD rituals, form checks, governing-comment checks, frontmatter DAG rules, constitution citation tables, and tracker API ceremonies.
  * Inspects **the code and surrounding callers/callees first and foremost**. Relevant ADRs, specs, and the linked issue body are supplied strictly as **supporting background material** describing intended behavior; the Bug Catcher MAY flag substantive logic gaps, contradictions, or bugs inside those ADRs or specs while ignoring SDD form and rituals.
  * MUST perform **static analysis** and MAY perform **dynamic analysis where practical** (read-only or non-mutating local probes, `<cli> --help` checks, targeted boundary tests, or temporary reproductions using `/tmp` or stdin) covering:
    1. Pure logic, control-flow, state-machine, data-handling, and concurrency bugs.
    2. Empirical verification of external contracts (CLI flags via `--help`, runtime/tool schemas, API signatures, auth and HTTP status edge cases).
    3. Failure, empty-input, malformed-pipe, placeholder-output, and numeric boundary (`0`, negative, `NaN`, `Inf`) behavior.
    4. Shell, OS, and git-topology portability (macOS Bash 3.2 `set -u`, BSD vs. GNU coreutils, linked git worktrees, submodules, bare repos).
    5. Test gaps where mocked tests hide broken real-world contracts.
  * Enforces a **defect-only threshold** — style nits, naming preferences, and speculative refactors are forbidden so iterations converge cleanly to zero bugs.

### Sub-decision 2: Tracker-Agnostic Read/Test-Only Bug Catcher Boundary

The Stage 2 Bug Catcher MUST NOT edit tracked repository files, commit, push, or call GitHub, GitLab, or Gitea review APIs directly. Both the Claude Code primary backend and the `Gemini Carbon (High)` fallback emit the same structured payload back to the `sdd-review` lead:

* `verdict`: `"CLEAN"` or `"BUGS_FOUND"`
* `findings[]`: list of objects containing `file`, `line`, `title`, `evidence`, and `fix_guidance`

The `sdd-review` lead owns all tracker interactions — posting reviews/comments (including same-author and GitHub App `HTTP 403` `## SDD Review Verdict:` header handling) and dispatching the Responder subagent inside `.sdd/worktrees/{branch-name}` to implement fixes, run tests, commit, push, and reply to threads. This keeps the Bug Catcher prompt completely identical across backends and free of tracker rituals.

### Sub-decision 3: Claude Code (Opus, High Effort) Primary Backend with Policy-Gated `Gemini Carbon (High)` Fallback

Antigravity's `invoke_subagent.Model` enum (`inherit`, `flash_lite`, `flash`, `pro`, `Gemini Neon/Carbon/Helium/Hydrogen`, `Orchestrator`) does not currently expose Claude models, so a Gemini or Orchestrator parent session cannot cross-spawn an in-harness Claude Opus subagent directly. Therefore:

* **Primary backend**: `sdd-review` invokes Claude Code headlessly via `run_command` (with `BypassSandbox: true`, required for `~/.claude` auth and Anthropic API access) as a fresh cold process running **Claude Opus** with **High effort** (e.g., `claude -p --model opus --effort high --no-session-persistence`), restricted to read-only inspection and safe local verification commands.
* **Fallback backend**: `invoke_subagent` with `Model: "Gemini Carbon (High)"` (`Workspace: "inherit"`), receiving the identical SDD-free Bug Catcher prompt and structured output schema.
* **Differentiated fallback policy**:
  * When `claude` CLI is **absent** (`command -v claude` fails): **auto-fallback** immediately to `Gemini Carbon (High)`, emitting a visible warning in the report and recording `fallback_reason: "claude-cli-absent"` in telemetry.
  * When `claude` CLI **is installed** but fails at runtime (auth error, quota exhaustion, timeout, sandbox/permission denial, or non-zero exit):
    * **Interactive sessions**: **pause and ask the user** via `ask_question` with the captured error, offering: *(1) Fall back to `Gemini Carbon (High)` (this round or remainder of run)*, *(2) Retry Claude Code after resolving the issue*, or *(3) Stop and leave the PR for human follow-up*.
    * **Unattended `--loop` sessions**: follow ADR-0028's conservative gate posture — do not silently mask a broken installed `claude` setup; mark the PR `needs-human-follow-up` unless overridden by `Review > Bug Catcher Fallback: always`.

### Sub-decision 4: Staged Gating, Multi-Round Convergence (10-Round Cap), Cold Context, and Conditional Ripple Check

This decision explicitly amends ADR-0010's 1-round review-response limit:

1. **Stage 1 multi-round gate (rounds `1..10`)**: Run cold `flash` SDD Ritual Reviewer → Responder fixes → CI green check → fresh cold Stage 1 re-check, repeating until Stage 1 reports `CLEAN`. Stage 2 MUST NOT run until Stage 1 is satisfied and CI is green. If Round 10 of Stage 1 still reports an unresolved issue, pause and ask the user via `ask_question` (continue `+N` rounds, leave `needs-human-follow-up`, or override), defaulting to `needs-human-follow-up` in unattended `--loop`.
2. **Stage 2 multi-round bug-catching loop (rounds `1..10`)**: Once Stage 1 is `CLEAN`, launch Round 1 of the cold Adversarial Bug Catcher. Whenever `BUGS_FOUND`, the lead posts findings to the tracker, the Responder fixes inside the worktree, runs tests, pushes, verifies CI is green, and the lead launches Round `k + 1` as a **fresh cold Bug Catcher instance** against the updated full PR diff (`base...HEAD`), repeating until `CLEAN` (zero bugs found).
3. **Per-round cold context + concise declined-item digest**: Every round `k` starts with zero prior reviewer chat history. When `k > 1` and the Responder explicitly declined or rebutted a prior finding (for example, an intentional spec-backed trade-off or verified false positive), the lead injects a concise **declined-item digest** (`file:line` plus a 1–2 sentence factual rebuttal) so fresh rounds do not loop forever on intentional decisions while still auditing all code from scratch.
4. **Round-10 convergence safety valve**: If Round 10 of Stage 2 still finds a new or unresolved bug, halt automatic iteration and prompt the user via `ask_question`: *(a) Continue for another `N` rounds (default `+5`)*, *(b) Stop and mark the PR `needs-human-follow-up` with a summary of remaining findings*, or *(c) Approve and merge anyway*. In unattended `--loop` runs, take `(b)` (`needs-human-follow-up`, no merge) and record the gate in `history.jsonl`.
5. **Conditional post-Stage-2 ripple check**:
   * If Stage 2 converges in Round 1 with **zero responder commits** (HEAD SHA unchanged since Stage 1 passed), proceed directly to merge checks (`--no-merge`, `mergeStateStatus`).
   * If Stage 2 pushed **one or more responder fix commits**, run one cheap (`Model: "flash"`) post-Stage-2 Stage 1 ritual and ripple check on the final HEAD SHA before merge. If clean (or after doc/comment-only fixes pass Stage 1), proceed to merge. If that ripple fix modifies executable code or scripts, re-verify once with Stage 2 so no executable change bypasses the Bug Catcher.

### Sub-decision 5: Configuration and Loop / Post-PR Chain Telemetry

Extend `### SDD Configuration` → `#### Review` (ADR-0015) with optional keys and defaults:

| Key | Default | Values / Purpose |
|-----|---------|------------------|
| `Ritual Model` | `flash` | Antigravity subagent tier for Stage 1 SDD Ritual Reviewer |
| `Bug Catcher Backend` | `claude-code` | `claude-code`, `carbon`, or `inherit` |
| `Bug Catcher Model` | `opus` | Model passed to `claude -p --model` |
| `Bug Catcher Effort` | `high` | Effort passed to `claude -p --effort` |
| `Bug Catcher Fallback` | `ask-on-error` | `ask-on-error` (auto-fallback when absent, prompt on error), `always`, or `never` |
| `Max Rounds` | `10` | Per-stage round cap before prompting the user |

In `sdd-work`'s Post-PR Chain (ADR-0030) and `sdd-review --loop` (ADR-0028), each PR review invocation (one chain pass or one `--loop` tick on a new HEAD SHA) executes this two-stage pipeline bounded by `Max Rounds` (`10`) and active `--loop` wall-clock and dollar ceilings. Telemetry (`history.jsonl`) records `ritual_rounds`, `bug_catcher_rounds`, `bug_catcher_backend`, `fallback_reason`, and `post_stage2_ripple_checked`.

### Consequences

* Good, because SDD compliance rituals and adversarial bug hunting no longer compete for attention inside a single prompt, letting Stage 2 focus purely on code defects and empirical verification.
* Good, because gating Stage 2 behind the cheap Stage 1 ritual pass avoids spending Opus quota on PRs with conflict markers, failing CI, missing specs, or unapplied cross-artifact updates.
* Good, because cross-harness and cross-model diversity (Claude Code Opus High reviewing Gemini-authored code) catches plausible flag, API, and platform hallucinations that same-family reviewers share.
* Good, because cold-context multi-round iteration catches regressions introduced by fix commits and converges to zero bugs, while the Round-10 gate prevents runaway loops.
* Good, because the tracker-agnostic read/test-only Bug Catcher contract keeps both backends identical and cleanly decoupled from GitHub/GitLab/Gitea API quirks.
* Bad, because end-to-end review latency and token cost rise on PRs that require multiple Stage 2 rounds, and Claude Code runs consume separate Claude Code quota outside Antigravity's bundled model quota.
* Bad, because invoking `claude -p` headlessly requires `BypassSandbox: true` (for `~/.claude` auth and network access) and adds a runtime failure mode when `claude` is installed but unauthenticated or out of quota.
* Neutral, because existing ADR-0010 mechanics — adaptive pairs, worktree reuse, tracker support, parent epic auto-closure, `--dry-run`, and `--no-merge` — remain unchanged.
* Neutral, because PRs whose Stage 2 Round 1 finds zero bugs skip the post-Stage-2 ripple re-check, keeping the clean-PR fast path cheap.

### Confirmation

Implementation will be confirmed by:

1. `SPEC-0009` (`docs/openspec/specs/parallel-pr-review/`) and `SPEC-0020` (`docs/openspec/specs/loop-autonomous-mode/`) are updated with RFC 2119 requirements covering the two reviewer roles, backend/fallback policy, 10-round cap, declined-item digest, conditional post-Stage-2 ripple check, and new telemetry fields.
2. `skills/sdd-review/SKILL.md` dispatches Stage 1 (cheap `flash` SDD Ritual Reviewer, including cross-artifact ripple checks and with explicit regression-hunting removed without forbidding opportunistic catches) and Stage 2 (SDD-free, read/test-only Adversarial Bug Catcher) as separate cold-context subagents/processes, with the lead owning all tracker posts and Responder dispatches.
3. `skills/sdd-work/SKILL.md` removes inline `N == 1` self-review in the Post-PR Chain so every opened PR enters the cold two-stage review pipeline unless `--no-chain` or `--dry-run` is set.
4. `references/antigravity-runtime.md` and `references/shared-patterns.md` document the `#### Review` configuration keys, `claude -p --model opus --effort high` invocation pattern, and `Gemini Carbon (High)` fallback.
5. `references/loop-telemetry.md` and `scripts/sdd-telemetry.py` accept `ritual_rounds`, `bug_catcher_rounds`, `bug_catcher_backend`, `fallback_reason`, and `post_stage2_ripple_checked`.
6. Tests or evals verify: (a) absent `claude` auto-falls back to `Gemini Carbon (High)` with `fallback_reason: "claude-cli-absent"`; (b) installed-but-failing `claude` prompts in interactive mode and holds as `needs-human-follow-up` in unattended `--loop`; (c) Round 10 triggers the user escalation valve.
7. Tests or evals verify that Stage 2 Round 1 with zero edits skips the post-Stage-2 Stage 1 ripple pass, whereas Stage 2 fix commits trigger the final `flash` ripple pass (and a Stage 2 re-check if that ripple fix alters executable code).
8. `evals/` includes at least one seeded defect case (unverified CLI flag, empty-stdin false negative, or Bash 3.2 `set -u` failure) asserting Stage 2 catches it statically or dynamically without SDD-ritual distraction.

## Pros and Cons of the Options

### Option 1 — Single Combined Reviewer with Upgraded Model Tier

Keep ADR-0010's single reviewer role and 1-round cap, bump the model to a frontier tier, and append bug-hunting bullets to `skills/sdd-review/SKILL.md`.

* Good, because implementation effort is minimal and requires no changes to orchestration or telemetry schemas.
* Bad, because ceremony dilution remains: SDD rituals still dominate the prompt and bias the reviewer toward checking forms rather than breaking code.
* Bad, because a single round cannot catch bugs introduced by the Responder's own fix commits.
* Bad, because frontier tokens are wasted on conflict checks, `qmd` sync, and citation verification.

### Option 2 — Parallel Two-Reviewer Fan-Out (Single Round)

Spawn the cheap SDD Ritual Reviewer and the expensive Adversarial Bug Catcher in parallel for one round, merge their comments, and hand off to the Responder once.

* Good, because wall-clock time on the first pass is lower than running Stage 1 before Stage 2.
* Good, because the two prompts stay cleanly separated and cold.
* Bad, because Claude Code Opus quota is burned on PRs that fail CI, carry conflict markers, miss spec acceptance criteria, or lack required cross-artifact updates.
* Bad, because a single round still leaves fix-commit regressions and multi-round discoveries uncaught.

### Option 3 — Staged Two-Reviewer Pipeline with Iterative Convergence

Run Stage 1 (cheap cold SDD Ritual Reviewer, rounds `1..10`) to gate Stage 2 (cold SDD-free Adversarial Bug Catcher on Claude Code Opus High / `Gemini Carbon (High)` fallback, rounds `1..10`), followed by a conditional cheap Stage 1 ripple check if Stage 2 pushed commits.

* Good, because SDD compliance and bug hunting each get a focused, unpolluted prompt in a cold context.
* Good, because cheap Stage 1 passes absorb mechanical failures and opportunistic bug catches before expensive Stage 2 compute runs.
* Good, because cross-model diversity and dynamic probing catch the exact defect classes that slipped past single-pass ritual review.
* Good, because iterating until zero bugs (with a Round-10 escalation valve) catches regressions introduced during fixing.
* Bad, because worst-case latency and cost grow proportionally with the number of rounds needed to converge.
* Bad, because orchestrating two loops, a declined-item digest, external `claude` CLI failure handling, and conditional ripple checks makes `sdd-review` more complex than ADR-0010.

### Option 4 — Ritual-Only `sdd-review` with Manual External Review

Limit `sdd-review` to SDD compliance and always exit with `--no-merge`, delegating bug review entirely to manual human or Claude Code sessions.

* Good, because zero external CLI orchestration or fallback logic is needed inside the plugin.
* Good, because users keep total manual control over when and how Claude Code quota is spent.
* Bad, because it restores the exact manual review bottleneck ADR-0010 and ADR-0030 were created to eliminate.
* Bad, because it prevents `sdd-work` and `--loop` from reaching converged, high-confidence PRs autonomously.

## Architecture Diagram

```mermaid
flowchart TD
    Start["PR Ready (base...HEAD)"] --> S1["Stage 1: Cold SDD Ritual Reviewer (flash)"]
    S1 --> S1Check{"Stage 1 CLEAN?"}
    S1Check -->|"No, round &lt; 10"| S1Fix["Responder Fixes + CI Green"]
    S1Fix --> S1
    S1Check -->|"No, round == 10"| S1Gate["Ask User (continue / needs-human / override)"]
    S1Gate -->|"Needs human"| Human["Label needs-human-follow-up"]
    S1Gate -->|"Continue"| S1Fix
    S1Check -->|"Yes (CI green)"| Backend{"Claude Code CLI Ready?"}

    Backend -->|"Yes"| Opus["Stage 2: claude -p (Opus, High effort)"]
    Backend -->|"Absent"| WarnFall["Warn + fallback_reason: claude-cli-absent"]
    Backend -->|"Installed, error"| ErrGate{"Interactive?"}
    ErrGate -->|"No (--loop)"| Human
    ErrGate -->|"Yes"| AskFall["Ask User (Carbon fallback / retry / stop)"]
    AskFall -->|"Retry"| Opus
    AskFall -->|"Stop"| Human
    AskFall -->|"Fallback"| Carbon["Stage 2: Gemini Carbon (High)"]
    WarnFall --> Carbon

    Opus --> S2Check{"Stage 2 CLEAN?"}
    Carbon --> S2Check
    S2Check -->|"Bugs found, round &lt; 10"| S2Post["Lead Posts Findings + Responder Fixes + CI Green"]
    S2Post --> Digest["Update Declined-Item Digest"]
    Digest --> Backend
    S2Check -->|"Bugs found, round == 10"| S2Gate["Ask User (continue +5 / needs-human / merge)"]
    S2Gate -->|"Continue"| S2Post
    S2Gate -->|"Needs human"| Human
    S2Gate -->|"Merge anyway"| MergeCheck

    S2Check -->|"Yes (0 bugs)"| Pushed{"Did Stage 2 Push Commits?"}
    Pushed -->|"No"| MergeCheck{"--no-merge or BLOCKED?"}
    Pushed -->|"Yes"| Ripple["Final Cold Stage 1 Ripple Check (flash)"]
    Ripple --> RippleOk{"Ripple Clean?"}
    RippleOk -->|"Yes"| MergeCheck
    RippleOk -->|"Doc/comment fix"| Ripple
    RippleOk -->|"Code/script fix"| Backend

    MergeCheck -->|"Yes"| Pending["Approved, Pending Manual Merge"]
    MergeCheck -->|"No"| Merge["Merge PR + Tier 1 Index Update + Epic Close"]
```

```mermaid
sequenceDiagram
    participant Lead as sdd-review Lead
    participant Ritual as Stage 1 Ritual (flash)
    participant Catcher as Stage 2 Bug Catcher (Opus High / Carbon High)
    participant Responder as Responder (Worktree)
    participant Tracker as Tracker (GH / GL / Gitea)

    Lead->>Ritual: Cold PR diff, specs, ADRs, constitution, qmd refs
    Ritual-->>Lead: Ritual findings or CLEAN (rounds 1..10)
    Lead->>Tracker: Post Stage 1 review
    Lead->>Responder: Fix Stage 1 findings in worktree
    Responder-->>Lead: Pushed fix + CI green

    loop Stage 2 rounds 1..10 (until CLEAN or Round-10 user gate)
        Lead->>Catcher: Fresh cold code + diff + supporting specs/ADRs + declined digest
        Catcher-->>Lead: Structured JSON (CLEAN or BUGS_FOUND + evidence)
        Lead->>Tracker: Post Bug Catcher findings
        Lead->>Responder: Fix defects, test, push, reply
        Responder-->>Lead: Pushed fix + declined-item notes + CI green
    end

    opt Stage 2 pushed 1+ fix commits
        Lead->>Ritual: Final cold ripple check on final HEAD SHA
        Ritual-->>Lead: CLEAN (or fix; code edits re-run Stage 2 once)
    end

    Lead->>Tracker: Submit APPROVE verdict and merge (if permitted)
```

## More Information

* **Extends ADR-0010** (Parallel PR Review and Response Skill): Keeps adaptive pairs, worktree reuse, tracker support, parent epic auto-closure, `--dry-run`, and `--no-merge`, while replacing the single-reviewer 1-round protocol with the two-stage 10-round-capped pipeline.
* **Extends ADR-0028** (`/loop` Autonomous Mode) and **governs SPEC-0020**: Unattended `--loop` runs take conservative `needs-human-follow-up` defaults at Round-10 gates and on installed-but-failing `claude` CLI errors, and record the new review telemetry fields in `history.jsonl`.
* **Extends ADR-0030** (Post-PR Chain in `sdd-work`): Removes inline `N == 1` self-review so every PR produced by `sdd-work` passes through the cold two-stage review pipeline (unless `--no-chain` or `--dry-run`).
* **Extends ADR-0038** (Antigravity-Native Port): Records the current `invoke_subagent.Model` enum constraint (no Claude models exposed) and defines the headless `claude -p` bridge with `Gemini Carbon (High)` fallback.
* **Related to ADR-0034** (`sdd-respond`) and **ADR-0037** (SDD Constitution): `sdd-respond` remains the author-side counterpart for external feedback, and constitution rule-citation verification stays strictly inside Stage 1 so Stage 2 remains SDD-free.
* **Note on `cgg` call graph**: `scripts/sdd-cgg.py` reported `status: "unavailable"` in this environment (`cgg` is not installed locally), so the `## Architecture Diagram` section uses hand-authored Mermaid diagrams.

### Clarification Log

| Round | Q# | Question | Decision |
|-------|----|----------|----------|
| 1 | Q1 | Where should tracker review submission live for the Stage 2 Bug Catcher? | Read/test-only analyzer; `sdd-review` lead posts to tracker so the Bug Catcher stays identical across Claude Code and Carbon fallback and free of tracker/bot rituals. |
| 1 | Q2 | How should fallback from Claude Code (Opus, High effort) to `Gemini Carbon (High)` behave? | Auto-fallback when `claude` CLI is absent; pause and ask the user when `claude` is installed but fails due to auth, quota, or timeout. |
| 1 | Q3 | How should Stage 1 bound its own fix rounds? | Multi-round for both stages — allow Stage 1 to loop up to the same 10-round cap as Stage 2 before Stage 2 starts. |
| 1 | Q4 | How should per-round context and the Round-10 valve work in Stage 2? | Fresh cold subagent/process each round plus a concise declined-item digest; at Round 10 ask the user (continue / leave `needs-human-follow-up` / merge), defaulting to `needs-human-follow-up` in unattended `--loop`. |
| 1 | Q5 | Which frontmatter graph edges should `ADR-0039` declare? | `extends: [ADR-0010, ADR-0028, ADR-0030, ADR-0038]`, `governs: [SPEC-0009, SPEC-0020]`, `related: [ADR-0034, ADR-0037]`. |
| 2 | Q6 | Should a cheap Stage 1 ripple check re-run after Stage 2 pushes fix commits? | Yes — only when Stage 2 pushed commits; if Stage 2 passes in Round 1 with zero edits, proceed directly to merge checks. |
| 2 | Q7 | Include a `cgg`-generated call graph in `## Architecture Diagram`? | Yes — attempt `scripts/sdd-cgg.py` first and fall back to hand-authored Mermaid diagrams (`cgg` was unavailable locally, so hand-authored diagrams were used). |
