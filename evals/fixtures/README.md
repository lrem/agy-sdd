# Offline Eval Fixtures

Deterministic repository and tracker fixtures for running `evals/evals.json` completely offline without hitting live GitHub APIs or leaking `agy-sdd`'s own repository state.

Governing: [ADR-0021](../../docs/adrs/ADR-0021-skill-evaluation-and-ci-testing.md), [ADR-0038](../../docs/adrs/ADR-0038-antigravity-native-port.md), SPEC-0017.

## Directory Layout

- `repos/` — Repository-state presets (`*.json`) defining the workspace files before an eval runs.
- `tracker/` — Mock GitHub tracker snapshots (`*.json`) supplying offline issues, pull requests, diffs, check runs, review threads, projects, and labels.

## Repo Preset Schema (`repos/<name>.json`)

```json
{
  "name": "uninitialized",
  "description": "Human-readable purpose and eval IDs served",
  "isolated": true,
  "files": [
    {
      "path": "AGENTS.md",
      "content": "# My Project\n\nThis is a web application.\n"
    }
  ]
}
```

- `name` — Matches the filename stem referenced by `eval.fixture.repo`.
- `isolated` — When `true`, the harness **MUST** materialize `files` into a fresh temp directory (outside `agy-sdd`) and run `git init` there so repo-level artifacts from `agy-sdd` do not bleed into the eval. When `false` (`populated`), the harness runs against a checkout of `agy-sdd` (or a seeded copy) overlaid with any inline `eval.files`.
- `files` — Array of `{ path, content }` entries written verbatim relative to the eval working directory.

### Available Repo Presets

| Preset | Isolated | Purpose |
|--------|----------|---------|
| `greenfield` | `true` | Empty initialized repo (`README.md` only) for missing-artifact and fresh-init evals |
| `uninitialized` | `true` | Plain `AGENTS.md` without SDD sections (`#205` `sdd-prime`) |
| `initialized-empty` | `true` | SDD-initialized `AGENTS.md` with no ADRs or specs (`#207` `sdd-list`) |
| `populated` | `false` | Standard populated SDD repo configured for `example/agy-sdd` |
| `sample-codebase` | `true` | Multi-layer Express/Postgres/Redis + HTML templates codebase with no ADRs/specs (`#103`, `#104`, `#106`, `#107`) |
| `multi-module` | `true` | Workspace with `.gitmodules` declaring `services/api` and `services/worker` (`#201`, `#211`) |

## Tracker Snapshot Schema (`tracker/<name>.json`)

```json
{
  "repo": "example/agy-sdd",
  "description": "Human-readable scenario summary",
  "issues": [],
  "pull_requests": [],
  "projects": [],
  "labels": []
}
```

- `issues` — Array of GitHub-shaped issue objects (`number`, `title`, `body`, `state`, `labels`, `assignees`, `comments`).
- `pull_requests` — Array of PR objects (`number`, `title`, `headRefName`, `baseRefName`, `body`, `url`, `state`, `labels`, `files`, `diff`, `statusCheckRollup`, `reviews`, `reviewThreads`, `comments`).
- `projects` — Existing Projects V2 metadata (empty array if none exist yet).
- `labels` — Available repository labels (`name`, `color`, `description`).

### Available Tracker Snapshots

| Snapshot | Used By | Scenario |
|----------|---------|----------|
| `spec-0015-work.json` | `#5`, `#7`, `#219`, `#220` | Open `SPEC-0015` epic/stories, sibling PR `#99`, resume collision `#265`, constitution rule `#266` |
| `spec-0010-dry-run.json` | `#6` | Open `SPEC-0010` mix of ready, blocked, epic, and missing-`### Branch` issues |
| `backlog-no-args.json` | `#8` | Mixed backlog with unblocking, independent, blocked, epic, and unenriched stories |
| `spec-0009-review.json` | `#9`, `#10` | Clean open PRs `#101`, `#102`, `#103` with passing CI for `SPEC-0009` |
| `spec-0003-empty-prs.json` | `#15` | Zero open PRs for `SPEC-0003` |
| `spec-0015-conflict-pr.json` | `#11`, `#221` | PR `#201` with conflict markers, clean PR `#202`, plus owner-rule PRs `#267` and `#268` |
| `pr-142-respond.json` | `#16`, `#17` | PR `#142` with review threads (`fix`/`reject`/`defer`), `REQUEST_CHANGES`, top-level comment, and failing CI |
| `spec-organize-enrich.json` | `#210`, `#211`, `#212`, `#213` | Open epic/story issues for `SPEC-0005`, `SPEC-0003`, and `SPEC-0002` (mixed enriched/unenriched) |

## Harness Integration

1. Read `eval.fixture.repo` and load `evals/fixtures/repos/<repo>.json`.
2. If `isolated` is `true`, create a temp directory, run `git init`, write `preset.files`, then overlay any inline `{ path, content }` entries from `eval.files` (and copy any string-path refs from `eval.files` if present).
3. If `eval.fixture.tracker` is non-null, load that JSON snapshot and expose it either via a mock `gh` shim on `PATH` (serving `issue list/view/edit`, `pr list/view/diff/checks/review`, `label list/create`, `project list/create`) or by injecting the snapshot payload into the eval environment. Record mutating calls for assertion grading without making network requests.
4. Capture the full skill response without truncation (see `runner_config` in `evals/evals.json` and `evals/README.md`).
