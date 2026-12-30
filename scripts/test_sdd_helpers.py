#!/usr/bin/env python3
# Governing: ADR-0010, ADR-0017, ADR-0025, ADR-0026, ADR-0028, ADR-0030, ADR-0038, ADR-0039, SPEC-0015, SPEC-0019, SPEC-0020
"""Unit tests for bundled stdlib helper scripts under scripts/."""

from __future__ import annotations

import datetime
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent
CONFLICTS = SCRIPTS_DIR / "sdd-check-conflicts.py"
SYNC = SCRIPTS_DIR / "sdd-tracker-sync.py"
TELEMETRY = SCRIPTS_DIR / "sdd-telemetry.py"
STASH_GUARD = SCRIPTS_DIR / "sdd-stash-guard.py"
BUG_CATCHER = SCRIPTS_DIR / "sdd-bug-catcher.py"


def run_script(
    script: Path,
    *args: str,
    stdin_text: str | None = None,
    cwd: str | Path | None = None,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(script), *args],
        input=stdin_text,
        capture_output=True,
        text=True,
        check=False,
        cwd=str(cwd) if cwd is not None else None,
    )


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        check=True,
    )


def _init_repo(repo_dir: Path) -> None:
    repo_dir.mkdir(parents=True, exist_ok=True)
    _git(repo_dir, "init", "-b", "main")
    _git(repo_dir, "config", "user.email", "test@example.com")
    _git(repo_dir, "config", "user.name", "Test User")
    _git(repo_dir, "config", "commit.gpgsign", "false")
    (repo_dir / "README.md").write_text("hello\n", encoding="utf-8")
    _git(repo_dir, "add", "README.md")
    _git(repo_dir, "commit", "-m", "initial")


class TestCheckConflicts(unittest.TestCase):
    def test_clean_diff_and_standalone_setext_equals(self) -> None:
        diff = (
            "diff --git a/README.md b/README.md\n"
            "--- a/README.md\n"
            "+++ b/README.md\n"
            "@@ -1,2 +1,4 @@\n"
            "+Summary\n"
            "+=======\n"
            "+All good.\n"
        )
        res = run_script(CONFLICTS, "--diff", "-", stdin_text=diff)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("No conflict markers detected", res.stdout)

    def test_empty_and_non_diff_input_exit_2(self) -> None:
        empty = run_script(CONFLICTS, "--diff", "-", stdin_text="")
        self.assertEqual(empty.returncode, 2)
        self.assertIn("does not contain a unified diff", empty.stderr)

        not_diff = run_script(CONFLICTS, "--diff", "-", stdin_text="gh: HTTP 404 Not Found\n")
        self.assertEqual(not_diff.returncode, 2)
        self.assertIn("does not contain a unified diff", not_diff.stderr)

    def test_binary_rename_only_diff_exits_0(self) -> None:
        diff = (
            "diff --git a/old.png b/new.png\n"
            "similarity index 100%\n"
            "rename from old.png\n"
            "rename to new.png\n"
        )
        res = run_script(CONFLICTS, "--diff", "-", stdin_text=diff)
        self.assertEqual(res.returncode, 0, res.stderr)

    def test_detects_paired_conflict_markers_in_diff(self) -> None:
        diff = (
            "diff --git a/app.py b/app.py\n"
            "--- a/app.py\n"
            "+++ b/app.py\n"
            "@@ -10,1 +10,5 @@\n"
            " x = 1\n"
            "+<<<<<<< HEAD\n"
            "+y = 2\n"
            "+=======\n"
            "+y = 3\n"
            "+>>>>>>> feature\n"
        )
        res = run_script(CONFLICTS, "--diff", "-", "--json", stdin_text=diff)
        self.assertEqual(res.returncode, 1)
        payload = json.loads(res.stdout)
        self.assertFalse(payload["clean"])
        markers = [(f["file"], f["line"], f["marker"]) for f in payload["findings"]]
        self.assertEqual(
            markers,
            [
                ("app.py", 11, "<<<<<<<"),
                ("app.py", 13, "======="),
                ("app.py", 15, ">>>>>>>"),
            ],
        )

    def test_file_scan_flags_dangling_markers_and_ignores_lone_equals(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            clean = Path(tmp) / "clean.md"
            clean.write_text("Title\n=======\nBody\n", encoding="utf-8")
            self.assertEqual(run_script(CONFLICTS, str(clean)).returncode, 0)

            dirty = Path(tmp) / "dirty.txt"
            dirty.write_text("ok\n<<<<<<< ours\nleft\n", encoding="utf-8")
            res = run_script(CONFLICTS, str(dirty))
            self.assertEqual(res.returncode, 1)
            self.assertIn("| ", res.stdout)
            self.assertIn("2", res.stdout)


class TestTrackerSync(unittest.TestCase):
    def test_sync_normalizes_issues_and_checks_freshness(self) -> None:
        issues = [
            {
                "number": 42,
                "title": "Add JWT validation",
                "state": "OPEN",
                "labels": [{"name": "story"}, {"name": "size/M"}],
                "assignees": [{"login": "alice"}],
                "author": {"login": "bob"},
                "createdAt": "2026-12-01T10:00:00Z",
                "updatedAt": "2026-12-02T12:00:00Z",
                "closedAt": None,
                "url": "https://github.com/org/repo/issues/42",
                "body": "Implements SPEC-0010 and ADR-0011.\n\nBlocked by: #41\nBlocks: #43, #44\n",
                "associated_pr": {
                    "number": 99,
                    "branch": "feature/42-jwt",
                    "status": "open",
                    "files": ["auth.py", "test_auth.py"],
                },
            }
        ]
        with tempfile.TemporaryDirectory() as tmp:
            # Missing meta is stale
            stale = run_script(SYNC, "--root", tmp, "--check-freshness")
            self.assertEqual(stale.returncode, 1)

            res = run_script(
                SYNC, "--root", tmp, "--tracker", "github", "--input", "-",
                stdin_text=json.dumps(issues),
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            out = json.loads(res.stdout)
            self.assertEqual(out["issue_count"], 1)
            self.assertEqual(out["synced_count"], 1)

            issue_md = (Path(tmp) / ".sdd" / "issues" / "42.md").read_text(encoding="utf-8")
            self.assertIn("id: 42", issue_md)
            self.assertIn("status: open", issue_md)
            self.assertIn("specs: [SPEC-0010]", issue_md)
            self.assertIn("adrs: [ADR-0011]", issue_md)
            self.assertIn("blocked_by: [#41]", issue_md)
            self.assertIn("blocks: [#43, #44]", issue_md)
            self.assertIn("## Associated PR", issue_md)
            self.assertIn("`auth.py`", issue_md)

            # Immediately fresh
            fresh = run_script(SYNC, "--root", tmp, "--check-freshness", "--ttl-seconds", "300")
            self.assertEqual(fresh.returncode, 0, fresh.stdout)

            # Backdate meta to verify stale detection
            meta_path = Path(tmp) / ".sdd" / "issues" / "_meta.json"
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            old = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(minutes=10)).strftime(
                "%Y-%m-%dT%H:%M:%SZ"
            )
            meta["last_sync"] = old
            meta_path.write_text(json.dumps(meta), encoding="utf-8")
            stale_again = run_script(SYNC, "--root", tmp, "--check-freshness", "--ttl-seconds", "300")
            self.assertEqual(stale_again.returncode, 1)

    def test_incremental_sync_issue_count_and_empty_cursor_preservation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            batch1 = [
                {
                    "number": 42,
                    "title": "First",
                    "state": "OPEN",
                    "updatedAt": "2026-12-02T12:00:00Z",
                }
            ]
            r1 = run_script(
                SYNC, "--root", tmp, "--tracker", "github", "--input", "-",
                stdin_text=json.dumps(batch1),
            )
            self.assertEqual(r1.returncode, 0, r1.stderr)
            self.assertEqual(json.loads(r1.stdout)["issue_count"], 1)

            batch2 = [
                {
                    "number": 43,
                    "title": "Second",
                    "state": "OPEN",
                    "updatedAt": "2026-12-03T12:00:00Z",
                }
            ]
            r2 = run_script(
                SYNC, "--root", tmp, "--tracker", "github", "--input", "-",
                stdin_text=json.dumps(batch2),
            )
            self.assertEqual(r2.returncode, 0, r2.stderr)
            out2 = json.loads(r2.stdout)
            self.assertEqual(out2["issue_count"], 2)
            self.assertEqual(out2["synced_count"], 1)

            # Empty sync must preserve cursor and total issue_count
            r3 = run_script(
                SYNC, "--root", tmp, "--tracker", "github", "--input", "-",
                stdin_text="[]",
            )
            self.assertEqual(r3.returncode, 0, r3.stderr)
            meta = json.loads((Path(tmp) / ".sdd" / "issues" / "_meta.json").read_text(encoding="utf-8"))
            self.assertEqual(meta["issue_count"], 2)
            self.assertEqual(meta["cursor"]["github"], "2026-12-03T12:00:00Z")

    def test_jira_key_and_linear_identifier_normalization(self) -> None:
        jira_issue = [
            {
                "id": "10042",
                "key": "PROJ-123",
                "self": "https://jira.example.com/rest/api/3/issue/10042",
                "fields": {
                    "summary": "Implement SSO",
                    "description": {
                        "type": "doc",
                        "content": [
                            {"type": "paragraph", "content": [{"type": "text", "text": "Follows SPEC-0010"}]}
                        ],
                    },
                    "status": {"name": "In Progress", "statusCategory": {"key": "indeterminate"}},
                    "labels": ["auth"],
                    "assignee": {"displayName": "Alice Smith"},
                    "reporter": {"displayName": "Bob Jones"},
                    "created": "2026-12-01T08:00:00Z",
                    "updated": "2026-12-02T09:00:00Z",
                },
            }
        ]
        linear_issue = [
            {
                "id": "c7f1b8e2-0000-4000-8000-000000000001",
                "identifier": "TEAM-45",
                "number": 45,
                "title": "Fix webhook retry",
                "description": "See ADR-0011.",
                "state": {"type": "completed", "name": "Done"},
                "labels": {"nodes": [{"name": "bug"}]},
                "assignee": {"name": "Carol"},
                "creator": {"name": "Dan"},
                "createdAt": "2026-12-01T10:00:00Z",
                "updatedAt": "2026-12-02T11:00:00Z",
                "completedAt": "2026-12-02T11:00:00Z",
                "url": "https://linear.app/team/issue/TEAM-45",
            }
        ]
        with tempfile.TemporaryDirectory() as tmp:
            rj = run_script(
                SYNC, "--root", tmp, "--tracker", "jira", "--input", "-",
                stdin_text=json.dumps(jira_issue),
            )
            self.assertEqual(rj.returncode, 0, rj.stderr)
            jira_md = (Path(tmp) / ".sdd" / "issues" / "PROJ-123.md").read_text(encoding="utf-8")
            self.assertIn("id: PROJ-123", jira_md)
            self.assertIn("status: open", jira_md)
            self.assertIn("specs: [SPEC-0010]", jira_md)
            self.assertIn("https://jira.example.com/browse/PROJ-123", jira_md)
            self.assertIn("Follows SPEC-0010", jira_md)

            rl = run_script(
                SYNC, "--root", tmp, "--tracker", "linear", "--input", "-",
                stdin_text=json.dumps(linear_issue),
            )
            self.assertEqual(rl.returncode, 0, rl.stderr)
            linear_md = (Path(tmp) / ".sdd" / "issues" / "TEAM-45.md").read_text(encoding="utf-8")
            self.assertIn("id: TEAM-45", linear_md)
            self.assertIn("status: closed", linear_md)
            self.assertIn("adrs: [ADR-0011]", linear_md)
            self.assertIn("labels: [bug]", linear_md)

    def test_submodule_resolves_to_submodule_worktree_not_git_modules(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            sub_origin = base / "sub_origin"
            parent = base / "parent"
            _init_repo(sub_origin)
            _init_repo(parent)
            _git(
                parent,
                "-c", "protocol.file.allow=always",
                "submodule", "add", str(sub_origin), "deps/sub",
            )
            sub_dir = parent / "deps" / "sub"
            res = run_script(
                SYNC, "--tracker", "github", "--input", "-",
                stdin_text=json.dumps([{"number": 7, "title": "Sub issue", "state": "OPEN"}]),
                cwd=sub_dir,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            out = json.loads(res.stdout)
            resolved_dir = Path(out["issues_dir"]).resolve()
            self.assertEqual(resolved_dir, (sub_dir / ".sdd" / "issues").resolve())
            self.assertNotIn(".git/modules", str(resolved_dir))
            self.assertTrue((sub_dir / ".sdd" / "issues" / "7.md").is_file())


class TestTelemetry(unittest.TestCase):
    def test_append_defaults_unavailable_tokens_to_null_and_validates(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            res = run_script(
                TELEMETRY,
                "append",
                "--skill", "work",
                "--root", tmp,
                "--issue", "18",
                "--pr", "32",
                "--branch", "feature/18-helpers",
                "--head-sha", "abc1234",
                "--chain-invoked", "true",
                "--review-outcome", "approve",
                "--respond-invoked", "false",
                "--respond-invocation-status", "skipped",
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            rec = json.loads(res.stdout)
            self.assertIsNone(rec["tokens_in_this_iter"])
            self.assertIsNone(rec["tokens_out_this_iter"])
            self.assertIsNone(rec["dollars_this_iter"])
            self.assertEqual(rec["respond_invocation_status"], "skipped")
            self.assertIn("started_at", rec)
            self.assertIn("ended_at", rec)

            history = Path(tmp) / ".sdd" / "loop" / "work.history.jsonl"
            val = run_script(TELEMETRY, "validate", str(history))
            self.assertEqual(val.returncode, 0, val.stderr)

    def test_rejects_invalid_outcome_skill_mismatch_and_missing_fields(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bad_outcome = run_script(
                TELEMETRY, "append", "--skill", "work", "--root", tmp, "--outcome", "banana",
            )
            self.assertNotEqual(bad_outcome.returncode, 0)

            mismatch = {
                "started_at": "2026-12-26T20:00:00Z",
                "ended_at": "2026-12-26T20:05:00Z",
                "skill": "review",
                "mode": "single-shot",
                "outcome": "ok",
            }
            res_mismatch = run_script(
                TELEMETRY, "append", "--skill", "work", "--root", tmp,
                "--record-json", json.dumps(mismatch),
            )
            self.assertEqual(res_mismatch.returncode, 1)
            self.assertIn("skill mismatch", res_mismatch.stderr)

            # validate infers expected skill from work.history.jsonl filename
            work_hist = Path(tmp) / "work.history.jsonl"
            work_hist.write_text(json.dumps(mismatch) + "\n", encoding="utf-8")
            val_mismatch = run_script(TELEMETRY, "validate", str(work_hist))
            self.assertEqual(val_mismatch.returncode, 1)
            self.assertIn("skill mismatch", val_mismatch.stderr)

            missing_started = {
                "ended_at": "2026-12-26T20:05:00Z",
                "skill": "work",
                "mode": "single-shot",
                "outcome": "ok",
            }
            res_missing = run_script(
                TELEMETRY, "append", "--skill", "work", "--root", tmp,
                "--record-json", json.dumps(missing_started),
            )
            self.assertEqual(res_missing.returncode, 1)
            self.assertIn("started_at", res_missing.stderr)

            loop_missing_iter = {
                "started_at": "2026-12-26T20:00:00Z",
                "ended_at": "2026-12-26T20:05:00Z",
                "skill": "work",
                "outcome": "ok",
                "gates": [],
                "stop_conditions_fired": [],
                "tracked_prs": [],
                "active_worktrees": [],
            }
            res_no_iter = run_script(
                TELEMETRY, "append", "--skill", "work", "--root", tmp,
                "--record-json", json.dumps(loop_missing_iter),
            )
            self.assertEqual(res_no_iter.returncode, 1)
            self.assertIn("iteration", res_no_iter.stderr)

            valid_loop = dict(loop_missing_iter, iteration=1)
            res_loop_ok = run_script(
                TELEMETRY, "append", "--skill", "work", "--root", tmp,
                "--record-json", json.dumps(valid_loop),
            )
            self.assertEqual(res_loop_ok.returncode, 0, res_loop_ok.stderr)

    def test_rejects_stale_autofix_keys_and_bad_chain_combinations(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = {
                "started_at": "2026-12-26T20:00:00Z",
                "ended_at": "2026-12-26T20:05:00Z",
                "skill": "work",
                "mode": "single-shot",
                "outcome": "ok",
            }
            stale = dict(base, chain_invoked=True, review_outcome="approve", autofix_pr_invoked=True)
            res1 = run_script(
                TELEMETRY, "append", "--skill", "work", "--root", tmp,
                "--record-json", json.dumps(stale),
            )
            self.assertEqual(res1.returncode, 1)
            self.assertIn("autofix_pr_invoked", res1.stderr)

            errored_with_status = dict(
                base,
                chain_invoked=True,
                review_outcome="errored",
                respond_invoked=False,
                respond_invocation_status="skipped",
            )
            res2 = run_script(
                TELEMETRY, "append", "--skill", "work", "--root", tmp,
                "--record-json", json.dumps(errored_with_status),
            )
            self.assertEqual(res2.returncode, 1)
            self.assertIn("respond_invocation_status", res2.stderr)

            no_chain_with_outcome = dict(base, chain_invoked=False, review_outcome="approve")
            res3 = run_script(
                TELEMETRY, "append", "--skill", "work", "--root", tmp,
                "--record-json", json.dumps(no_chain_with_outcome),
            )
            self.assertEqual(res3.returncode, 1)
            self.assertIn("review_outcome", res3.stderr)

    def _valid_adr0039_pr(self, **overrides: object) -> dict[str, object]:
        entry: dict[str, object] = {
            "number": 142,
            "branch": "feature/123-foo",
            "head_sha_at_iteration_start": "abc1234",
            "head_sha_at_iteration_end": "def5678",
            "state_at_end": "open",
            "review_outcome": "approve",
            "ritual_rounds": 1,
            "bug_catcher_rounds": 1,
            "bug_catcher_backend": "claude-code-opus-high",
            "fallback_reason": None,
            "post_stage2_ripple_checked": False,
        }
        entry.update(overrides)
        return entry

    def _valid_loop_record(self, **overrides: object) -> dict[str, object]:
        rec: dict[str, object] = {
            "started_at": "2026-12-28T20:00:00Z",
            "ended_at": "2026-12-28T20:05:00Z",
            "skill": "work",
            "mode": "loop",
            "iteration": 1,
            "outcome": "ok",
            "gates": [],
            "stop_conditions_fired": [],
            "tracked_prs": [self._valid_adr0039_pr()],
            "active_worktrees": [
                {
                    "path": ".sdd/worktrees/feature/123-foo",
                    "branch": "feature/123-foo",
                    "head_sha": "def5678",
                }
            ],
            "chain_invoked": True,
            "review_outcome": "approve",
            "respond_invoked": False,
            "respond_invocation_status": "skipped",
        }
        rec.update(overrides)
        return rec

    def test_valid_adr0039_tracked_prs_primary_and_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            primary = self._valid_loop_record()
            res_primary = run_script(
                TELEMETRY, "append", "--skill", "work", "--root", tmp,
                "--record-json", json.dumps(primary),
            )
            self.assertEqual(res_primary.returncode, 0, res_primary.stderr)

            fallback = self._valid_loop_record(
                iteration=2,
                tracked_prs=[
                    self._valid_adr0039_pr(
                        bug_catcher_backend="gemini-carbon-high",
                        fallback_reason="claude-cli-absent",
                        post_stage2_ripple_checked=True,
                        ritual_rounds=2,
                        bug_catcher_rounds=3,
                    )
                ],
            )
            res_fallback = run_script(
                TELEMETRY, "append", "--skill", "work", "--root", tmp,
                "--record-json", json.dumps(fallback),
            )
            self.assertEqual(res_fallback.returncode, 0, res_fallback.stderr)

            review_loop = {
                "started_at": "2026-12-28T20:10:00Z",
                "ended_at": "2026-12-28T20:15:00Z",
                "skill": "review",
                "mode": "loop",
                "iteration": 1,
                "outcome": "ok",
                "gates": [],
                "stop_conditions_fired": [],
                "tracked_prs": [self._valid_adr0039_pr()],
                "active_worktrees": [],
            }
            res_review = run_script(
                TELEMETRY, "append", "--skill", "review", "--root", tmp,
                "--record-json", json.dumps(review_loop),
            )
            self.assertEqual(res_review.returncode, 0, res_review.stderr)

            carbon_first = self._valid_loop_record(
                iteration=3,
                tracked_prs=[
                    self._valid_adr0039_pr(
                        bug_catcher_backend="carbon-then-claude-code",
                        fallback_reason=None,
                        post_stage2_ripple_checked=True,
                        ritual_rounds=1,
                        bug_catcher_rounds=2,
                    )
                ],
            )
            res_carbon_first = run_script(
                TELEMETRY, "append", "--skill", "work", "--root", tmp,
                "--record-json", json.dumps(carbon_first),
            )
            self.assertEqual(res_carbon_first.returncode, 0, res_carbon_first.stderr)

    def test_rejects_invalid_adr0039_tracked_prs_entries(self) -> None:
        cases: list[tuple[str, dict[str, object], str]] = [
            (
                "missing_field",
                {
                    k: v
                    for k, v in self._valid_adr0039_pr().items()
                    if k != "post_stage2_ripple_checked"
                },
                "post_stage2_ripple_checked",
            ),
            ("negative_ritual_rounds", self._valid_adr0039_pr(ritual_rounds=-1), "ritual_rounds"),
            ("bool_ritual_rounds", self._valid_adr0039_pr(ritual_rounds=True), "ritual_rounds"),
            (
                "negative_bug_catcher_rounds",
                self._valid_adr0039_pr(bug_catcher_rounds=-2),
                "bug_catcher_rounds",
            ),
            (
                "bool_bug_catcher_rounds",
                self._valid_adr0039_pr(bug_catcher_rounds=False),
                "bug_catcher_rounds",
            ),
            (
                "invalid_backend",
                self._valid_adr0039_pr(bug_catcher_backend="gpt-unknown"),
                "bug_catcher_backend",
            ),
            ("invalid_state_at_end", self._valid_adr0039_pr(state_at_end="draft"), "state_at_end"),
            ("empty_branch", self._valid_adr0039_pr(branch="  "), "branch"),
            (
                "empty_head_sha_start",
                self._valid_adr0039_pr(head_sha_at_iteration_start=""),
                "head_sha_at_iteration_start",
            ),
            (
                "empty_head_sha_end",
                self._valid_adr0039_pr(head_sha_at_iteration_end=""),
                "head_sha_at_iteration_end",
            ),
            ("bool_number", self._valid_adr0039_pr(number=True), "number"),
            ("zero_number", self._valid_adr0039_pr(number=0), "number"),
            (
                "empty_fallback_reason",
                self._valid_adr0039_pr(fallback_reason="   "),
                "fallback_reason",
            ),
            (
                "non_bool_ripple",
                self._valid_adr0039_pr(post_stage2_ripple_checked="false"),
                "post_stage2_ripple_checked",
            ),
            (
                "invalid_pr_review_outcome",
                self._valid_adr0039_pr(review_outcome="merged"),
                "review_outcome",
            ),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            for label, bad_pr, expected in cases:
                with self.subTest(label=label):
                    rec = self._valid_loop_record(tracked_prs=[bad_pr])
                    res = run_script(
                        TELEMETRY, "append", "--skill", "work", "--root", tmp,
                        "--record-json", json.dumps(rec),
                    )
                    self.assertEqual(res.returncode, 1, f"{label}: {res.stdout} {res.stderr}")
                    self.assertIn(expected, res.stderr)

            # review loop / legacy deferred PR with 0 of 6 ADR-0039 fields passes (all-or-none)
            bare_pr = {
                "number": 142,
                "branch": "feature/123-foo",
                "head_sha_at_iteration_start": "abc1234",
                "head_sha_at_iteration_end": "def5678",
                "state_at_end": "open",
            }
            review_legacy = {
                "started_at": "2026-12-28T20:10:00Z",
                "ended_at": "2026-12-28T20:15:00Z",
                "skill": "review",
                "mode": "loop",
                "iteration": 1,
                "outcome": "ok",
                "gates": [],
                "stop_conditions_fired": [],
                "tracked_prs": [bare_pr],
                "active_worktrees": [],
            }
            res_legacy = run_script(
                TELEMETRY, "append", "--skill", "review", "--root", tmp,
                "--record-json", json.dumps(review_legacy),
            )
            self.assertEqual(res_legacy.returncode, 0, res_legacy.stderr)

            # Partial ADR-0039 fields (1..5 of 6) on review loop are rejected
            partial_pr = dict(bare_pr, review_outcome="approve")
            review_partial = dict(review_legacy, tracked_prs=[partial_pr])
            res_partial = run_script(
                TELEMETRY, "append", "--skill", "review", "--root", tmp,
                "--record-json", json.dumps(review_partial),
            )
            self.assertEqual(res_partial.returncode, 1)
            self.assertIn("missing required ADR-0039 review field", res_partial.stderr)

            # Non-dict tracked_prs entry
            res_non_dict = run_script(
                TELEMETRY, "append", "--skill", "work", "--root", tmp,
                "--record-json", json.dumps(self._valid_loop_record(tracked_prs=["#142"])),
            )
            self.assertEqual(res_non_dict.returncode, 1)
            self.assertIn("tracked_prs[0] must be an object", res_non_dict.stderr)

    def test_blocked_ci_interrupted_and_needs_human_outcomes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            # blocked-ci allowed top-level and per-PR
            blocked = self._valid_loop_record(
                review_outcome="blocked-ci",
                respond_invoked=True,
                respond_invocation_status="completed",
                tracked_prs=[self._valid_adr0039_pr(review_outcome="blocked-ci")],
            )
            res_blocked = run_script(
                TELEMETRY, "append", "--skill", "work", "--root", tmp,
                "--record-json", json.dumps(blocked),
            )
            self.assertEqual(res_blocked.returncode, 0, res_blocked.stderr)

            # CLI defaults for needs-human and interrupted set respond_invoked=false, status=skipped
            for ro in ("needs-human", "interrupted"):
                with self.subTest(cli_outcome=ro):
                    res_cli = run_script(
                        TELEMETRY, "append", "--skill", "work", "--root", tmp,
                        "--chain-invoked", "true",
                        "--review-outcome", ro,
                    )
                    self.assertEqual(res_cli.returncode, 0, res_cli.stderr)
                    rec = json.loads(res_cli.stdout)
                    self.assertIs(rec["respond_invoked"], False)
                    self.assertEqual(rec["respond_invocation_status"], "skipped")

                    # Explicit override to true must be rejected
                    res_bad_inv = run_script(
                        TELEMETRY, "append", "--skill", "work", "--root", tmp,
                        "--chain-invoked", "true",
                        "--review-outcome", ro,
                        "--respond-invoked", "true",
                    )
                    self.assertEqual(res_bad_inv.returncode, 1)
                    self.assertIn("respond_invoked MUST be false", res_bad_inv.stderr)

                    # Explicit override status != skipped must be rejected
                    res_bad_status = run_script(
                        TELEMETRY, "append", "--skill", "work", "--root", tmp,
                        "--chain-invoked", "true",
                        "--review-outcome", ro,
                        "--respond-invoked", "false",
                        "--respond-invocation-status", "accepted",
                    )
                    self.assertEqual(res_bad_status.returncode, 1)
                    self.assertIn("respond_invocation_status MUST be 'skipped'", res_bad_status.stderr)

            # Missing respond_invocation_status when chain_invoked=true and ro != errored is rejected
            interrupted = self._valid_loop_record(
                review_outcome="interrupted",
                respond_invoked=False,
                tracked_prs=[self._valid_adr0039_pr(review_outcome="interrupted")],
            )
            del interrupted["respond_invocation_status"]
            res_int = run_script(
                TELEMETRY, "append", "--skill", "work", "--root", tmp,
                "--record-json", json.dumps(interrupted),
            )
            self.assertEqual(res_int.returncode, 1, res_int.stdout)
            self.assertIn("respond_invocation_status", res_int.stderr)

            # CLI defaults respond_invocation_status=skipped when respond_invoked=false and ro != errored
            res_approve_false = run_script(
                TELEMETRY, "append", "--skill", "work", "--root", tmp,
                "--chain-invoked", "true",
                "--review-outcome", "approve",
                "--respond-invoked", "false",
            )
            self.assertEqual(res_approve_false.returncode, 0, res_approve_false.stderr)
            self.assertEqual(json.loads(res_approve_false.stdout)["respond_invocation_status"], "skipped")

            # CLI does NOT default status when respond_invoked=true — fails validation
            res_approve_true_missing = run_script(
                TELEMETRY, "append", "--skill", "work", "--root", tmp,
                "--chain-invoked", "true",
                "--review-outcome", "approve",
                "--respond-invoked", "true",
            )
            self.assertEqual(res_approve_true_missing.returncode, 1, res_approve_true_missing.stdout)
            self.assertIn("respond_invocation_status is required", res_approve_true_missing.stderr)

    def test_gates_hold_vs_stop_and_validation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            for gate_name in ("max-rounds-reached", "bug-catcher-runtime-error"):
                with self.subTest(gate_name=gate_name):
                    ok_rec = self._valid_loop_record(
                        gates=[
                            {
                                "name": gate_name,
                                "question": f"PR #142 hit {gate_name}.",
                                "answer": "hold",
                                "at": "2026-12-28T20:04:00Z",
                            }
                        ]
                    )
                    res_ok = run_script(
                        TELEMETRY, "append", "--skill", "work", "--root", tmp,
                        "--record-json", json.dumps(ok_rec),
                    )
                    self.assertEqual(res_ok.returncode, 0, res_ok.stderr)

                    bad_rec = self._valid_loop_record(
                        gates=[
                            {
                                "name": gate_name,
                                "question": f"PR #142 hit {gate_name}.",
                                "answer": "stop",
                                "at": "2026-12-28T20:04:00Z",
                            }
                        ]
                    )
                    res_bad = run_script(
                        TELEMETRY, "append", "--skill", "work", "--root", tmp,
                        "--record-json", json.dumps(bad_rec),
                    )
                    self.assertEqual(res_bad.returncode, 1)
                    self.assertIn("MUST NOT be 'stop'", res_bad.stderr)

            # Non-hold-only gate may still use 'stop'
            stop_ok = self._valid_loop_record(
                gates=[
                    {
                        "name": "budget-escalation",
                        "question": "Approaching iterations (4/5). Continue, raise, or stop?",
                        "answer": "stop",
                        "at": "2026-12-28T20:04:00Z",
                    }
                ]
            )
            res_stop_ok = run_script(
                TELEMETRY, "append", "--skill", "work", "--root", tmp,
                "--record-json", json.dumps(stop_ok),
            )
            self.assertEqual(res_stop_ok.returncode, 0, res_stop_ok.stderr)

            # Invalid gate name and timestamp rejected
            bad_gate = self._valid_loop_record(
                gates=[
                    {
                        "name": "made-up-gate",
                        "question": "?",
                        "answer": "hold",
                        "at": "not-a-timestamp",
                    }
                ]
            )
            res_bad_gate = run_script(
                TELEMETRY, "append", "--skill", "work", "--root", tmp,
                "--record-json", json.dumps(bad_gate),
            )
            self.assertEqual(res_bad_gate.returncode, 1)
            self.assertIn("gates[0].name", res_bad_gate.stderr)
            self.assertIn("gates[0].at", res_bad_gate.stderr)

    def test_budget_snapshot_rate_table_source_validation(self) -> None:
        valid_sources = [
            "none",
            "claude-cli-json",
            "AGENTS.md SDD config",
            "AGENTS.md SDD config + claude-cli-json",
            "GEMINI.md SDD config",
        ]
        invalid_sources = [
            "",
            "unknown",
            " SDD config",
            " SDD config + claude-cli-json",
            "hardcoded-vendor-table",
            123,
        ]
        with tempfile.TemporaryDirectory() as tmp:
            for src in valid_sources:
                with self.subTest(valid_source=src):
                    rec = self._valid_loop_record(budget_snapshot={"rate_table_source": src})
                    res = run_script(
                        TELEMETRY, "append", "--skill", "work", "--root", tmp,
                        "--record-json", json.dumps(rec),
                    )
                    self.assertEqual(res.returncode, 0, res.stderr)

            for src in invalid_sources:
                with self.subTest(invalid_source=src):
                    rec = self._valid_loop_record(budget_snapshot={"rate_table_source": src})
                    res = run_script(
                        TELEMETRY, "append", "--skill", "work", "--root", tmp,
                        "--record-json", json.dumps(rec),
                    )
                    self.assertEqual(res.returncode, 1)
                    self.assertIn("rate_table_source", res.stderr)

            res_non_dict = run_script(
                TELEMETRY, "append", "--skill", "work", "--root", tmp,
                "--record-json", json.dumps(self._valid_loop_record(budget_snapshot="bad")),
            )
            self.assertEqual(res_non_dict.returncode, 1)
            self.assertIn("budget_snapshot must be an object", res_non_dict.stderr)

    def test_no_chain_allows_carried_forward_adr0039_per_pr_fields(self) -> None:
        bare_pr = {
            "number": 142,
            "branch": "feature/123-foo",
            "head_sha_at_iteration_start": "abc1234",
            "head_sha_at_iteration_end": "def5678",
            "state_at_end": "open",
        }
        with tempfile.TemporaryDirectory() as tmp:
            ok_no_chain = self._valid_loop_record(chain_invoked=False, tracked_prs=[bare_pr])
            for key in ("review_outcome", "respond_invoked", "respond_invocation_status"):
                ok_no_chain.pop(key, None)
            res_ok = run_script(
                TELEMETRY, "append", "--skill", "work", "--root", tmp,
                "--record-json", json.dumps(ok_no_chain),
            )
            self.assertEqual(res_ok.returncode, 0, res_ok.stderr)

            # All 6 ADR-0039 fields allowed on carried-forward PRs under chain_invoked=false
            carried_no_chain = dict(
                ok_no_chain,
                tracked_prs=[self._valid_adr0039_pr(review_outcome="blocked-ci")],
            )
            res_carried = run_script(
                TELEMETRY, "append", "--skill", "work", "--root", tmp,
                "--record-json", json.dumps(carried_no_chain),
            )
            self.assertEqual(res_carried.returncode, 0, res_carried.stderr)

            # Partial ADR-0039 fields (1..5 of 6) still fail under chain_invoked=false
            partial_no_chain = dict(
                ok_no_chain,
                tracked_prs=[dict(bare_pr, review_outcome="blocked-ci")],
            )
            res_partial = run_script(
                TELEMETRY, "append", "--skill", "work", "--root", tmp,
                "--record-json", json.dumps(partial_no_chain),
            )
            self.assertEqual(res_partial.returncode, 1)
            self.assertIn("missing required ADR-0039 review field", res_partial.stderr)

    def test_multi_pr_rollup_and_per_pr_respond_fields(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            pr_errored = self._valid_adr0039_pr(
                number=141,
                branch="feature/141-a",
                review_outcome="errored",
                ritual_rounds=0,
                bug_catcher_rounds=0,
                bug_catcher_backend="skipped",
                respond_invoked=False,
            )
            pr_approve = self._valid_adr0039_pr(
                number=142,
                branch="feature/142-b",
                review_outcome="approve",
                respond_invoked=True,
                respond_invocation_status="accepted",
            )
            # Multi-PR: PR A errored + PR B approve with respond -> worst-case top-level 'errored'
            # with respond_invoked=true and status='accepted' is valid.
            multi_ok = self._valid_loop_record(
                review_outcome="errored",
                respond_invoked=True,
                respond_invocation_status="accepted",
                tracked_prs=[pr_errored, pr_approve],
            )
            res_ok = run_script(
                TELEMETRY, "append", "--skill", "work", "--root", tmp,
                "--record-json", json.dumps(multi_ok),
            )
            self.assertEqual(res_ok.returncode, 0, res_ok.stderr)

            # Table row 1: PR A errored + PR B approve, top-level says 'approve' -> rejected
            pr_approve_skipped = self._valid_adr0039_pr(
                number=142,
                branch="feature/142-b",
                review_outcome="approve",
                respond_invoked=False,
                respond_invocation_status="skipped",
            )
            multi_hide_err = self._valid_loop_record(
                review_outcome="approve",
                respond_invoked=False,
                respond_invocation_status="skipped",
                tracked_prs=[pr_errored, pr_approve_skipped],
            )
            res_hide_err = run_script(
                TELEMETRY, "append", "--skill", "work", "--root", tmp,
                "--record-json", json.dumps(multi_hide_err),
            )
            self.assertEqual(res_hide_err.returncode, 1)
            self.assertIn("worst outcome among processed tracked_prs ('errored')", res_hide_err.stderr)

            # Table row 2: PR B responded, top-level says respond_invoked=false -> rejected
            pr_a_skipped = self._valid_adr0039_pr(
                number=141,
                branch="feature/141-a",
                review_outcome="approve",
                respond_invoked=False,
                respond_invocation_status="skipped",
            )
            multi_hide_respond = self._valid_loop_record(
                review_outcome="approve",
                respond_invoked=False,
                respond_invocation_status="skipped",
                tracked_prs=[pr_a_skipped, pr_approve],
            )
            res_hide_resp = run_script(
                TELEMETRY, "append", "--skill", "work", "--root", tmp,
                "--record-json", json.dumps(multi_hide_respond),
            )
            self.assertEqual(res_hide_resp.returncode, 1)
            self.assertIn("respond_invoked MUST be true", res_hide_resp.stderr)

            # Table row 3: Only processed PR is needs-human + carried-forward older approve PR
            pr_needs_human_bad = self._valid_adr0039_pr(
                number=145,
                branch="feature/145-e",
                review_outcome="needs-human",
                respond_invoked=True,
                respond_invocation_status="accepted",
            )
            pr_needs_human_ok = self._valid_adr0039_pr(
                number=145,
                branch="feature/145-e",
                review_outcome="needs-human",
                respond_invoked=False,
                respond_invocation_status="skipped",
            )
            pr_carried_approve = self._valid_adr0039_pr(
                number=140,
                branch="feature/140-old",
                review_outcome="approve",
            )
            multi_nh_responded = self._valid_loop_record(
                review_outcome="needs-human",
                respond_invoked=True,
                respond_invocation_status="accepted",
                tracked_prs=[pr_needs_human_bad, pr_carried_approve],
            )
            res_nh_bad = run_script(
                TELEMETRY, "append", "--skill", "work", "--root", tmp,
                "--record-json", json.dumps(multi_nh_responded),
            )
            self.assertEqual(res_nh_bad.returncode, 1)
            self.assertIn("tracked_prs[0].respond_invoked MUST be false", res_nh_bad.stderr)

            multi_nh_top_true = self._valid_loop_record(
                review_outcome="needs-human",
                respond_invoked=True,
                respond_invocation_status="accepted",
                tracked_prs=[pr_needs_human_ok, pr_carried_approve],
            )
            res_nh_top_true = run_script(
                TELEMETRY, "append", "--skill", "work", "--root", tmp,
                "--record-json", json.dumps(multi_nh_top_true),
            )
            self.assertEqual(res_nh_top_true.returncode, 1)
            self.assertIn("respond_invoked MUST be false", res_nh_top_true.stderr)

            multi_nh_top_approve = self._valid_loop_record(
                review_outcome="approve",
                respond_invoked=False,
                respond_invocation_status="skipped",
                tracked_prs=[pr_needs_human_ok, pr_carried_approve],
            )
            res_nh_top_app = run_script(
                TELEMETRY, "append", "--skill", "work", "--root", tmp,
                "--record-json", json.dumps(multi_nh_top_approve),
            )
            self.assertEqual(res_nh_top_app.returncode, 1)
            self.assertIn("worst outcome among processed tracked_prs ('needs-human')", res_nh_top_app.stderr)

            # Valid processed + carried-forward mix: carried-forward older 'errored' does not override
            pr_carried_errored = self._valid_adr0039_pr(
                number=139,
                branch="feature/139-old-err",
                review_outcome="errored",
                ritual_rounds=0,
                bug_catcher_rounds=0,
                bug_catcher_backend="skipped",
            )
            multi_carried_mix = self._valid_loop_record(
                review_outcome="approve",
                respond_invoked=False,
                respond_invocation_status="skipped",
                tracked_prs=[pr_carried_errored, pr_approve_skipped],
            )
            res_carried_mix = run_script(
                TELEMETRY, "append", "--skill", "work", "--root", tmp,
                "--record-json", json.dumps(multi_carried_mix),
            )
            self.assertEqual(res_carried_mix.returncode, 0, res_carried_mix.stderr)

            # Multi-PR with ADR-0039 fields where ALL entries omit respond_invoked -> rejected
            multi_no_processed = self._valid_loop_record(
                review_outcome="approve",
                respond_invoked=False,
                respond_invocation_status="skipped",
                tracked_prs=[pr_carried_approve, dict(pr_carried_approve, number=146, branch="feature/146-f")],
            )
            res_no_proc = run_script(
                TELEMETRY, "append", "--skill", "work", "--root", tmp,
                "--record-json", json.dumps(multi_no_processed),
            )
            self.assertEqual(res_no_proc.returncode, 1)
            self.assertIn("at least one processed tracked_prs entry", res_no_proc.stderr)

            # Pre-ADR-0039 legacy-bare multi-PR record (0 ADR-0039 / respond fields) still validates
            bare_a = {
                "number": 141,
                "branch": "feature/141-a",
                "head_sha_at_iteration_start": "abc1234",
                "head_sha_at_iteration_end": "def5678",
                "state_at_end": "open",
            }
            bare_b = dict(bare_a, number=142, branch="feature/142-b")
            multi_legacy_bare = self._valid_loop_record(
                review_outcome="approve",
                respond_invoked=False,
                respond_invocation_status="skipped",
                tracked_prs=[bare_a, bare_b],
            )
            res_legacy_multi = run_script(
                TELEMETRY, "append", "--skill", "work", "--root", tmp,
                "--record-json", json.dumps(multi_legacy_bare),
            )
            self.assertEqual(res_legacy_multi.returncode, 0, res_legacy_multi.stderr)

            # Two responded PRs: worst non-skipped status wins ('errored' > 'unavailable' > 'accepted' > 'completed')
            pr_resp_completed = self._valid_adr0039_pr(
                number=147,
                branch="feature/147-g",
                review_outcome="approve",
                respond_invoked=True,
                respond_invocation_status="completed",
            )
            pr_resp_errored = self._valid_adr0039_pr(
                number=148,
                branch="feature/148-h",
                review_outcome="approve",
                respond_invoked=True,
                respond_invocation_status="errored",
            )
            multi_rs_bad = self._valid_loop_record(
                review_outcome="approve",
                respond_invoked=True,
                respond_invocation_status="completed",
                tracked_prs=[pr_resp_completed, pr_resp_errored],
            )
            res_rs_bad = run_script(
                TELEMETRY, "append", "--skill", "work", "--root", tmp,
                "--record-json", json.dumps(multi_rs_bad),
            )
            self.assertEqual(res_rs_bad.returncode, 1)
            self.assertIn("worst status among responded tracked_prs ('errored')", res_rs_bad.stderr)

            multi_rs_ok = dict(multi_rs_bad, respond_invocation_status="errored")
            res_rs_ok = run_script(
                TELEMETRY, "append", "--skill", "work", "--root", tmp,
                "--record-json", json.dumps(multi_rs_ok),
            )
            self.assertEqual(res_rs_ok.returncode, 0, res_rs_ok.stderr)

            # Multi-PR top-level respond_invocation_status matrix
            pr_a_err = self._valid_adr0039_pr(
                number=141,
                branch="feature/141-a",
                review_outcome="errored",
                ritual_rounds=0,
                bug_catcher_rounds=0,
                bug_catcher_backend="skipped",
                respond_invoked=False,
            )
            pr_b_err = dict(pr_a_err, number=142, branch="feature/142-b")
            pr_b_app_skip = self._valid_adr0039_pr(
                number=142,
                branch="feature/142-b",
                review_outcome="approve",
                respond_invoked=False,
                respond_invocation_status="skipped",
            )
            pr_a_app_skip = dict(pr_b_app_skip, number=141, branch="feature/141-a")
            pr_b_app_acc = self._valid_adr0039_pr(
                number=142,
                branch="feature/142-b",
                review_outcome="approve",
                respond_invoked=True,
                respond_invocation_status="accepted",
            )
            multi_status_cases: list[tuple[str, dict[str, object], str]] = [
                (
                    "multi_errored_false_with_status",
                    self._valid_loop_record(
                        review_outcome="errored",
                        respond_invoked=False,
                        respond_invocation_status="skipped",
                        tracked_prs=[pr_a_err, pr_b_err],
                    ),
                    "MUST be omitted when review_outcome is 'errored' and respond_invoked is false",
                ),
                (
                    "multi_approve_false_missing_status",
                    {
                        k: v
                        for k, v in self._valid_loop_record(
                            review_outcome="approve",
                            respond_invoked=False,
                            tracked_prs=[pr_a_app_skip, pr_b_app_skip],
                        ).items()
                        if k != "respond_invocation_status"
                    },
                    "respond_invocation_status is required when chain_invoked is true",
                ),
                (
                    "multi_approve_false_accepted",
                    self._valid_loop_record(
                        review_outcome="approve",
                        respond_invoked=False,
                        respond_invocation_status="accepted",
                        tracked_prs=[pr_a_app_skip, pr_b_app_skip],
                    ),
                    "MUST be 'skipped' when respond_invoked is false",
                ),
                (
                    "multi_approve_true_missing_status",
                    {
                        k: v
                        for k, v in self._valid_loop_record(
                            review_outcome="approve",
                            respond_invoked=True,
                            tracked_prs=[pr_a_app_skip, pr_b_app_acc],
                        ).items()
                        if k != "respond_invocation_status"
                    },
                    "respond_invocation_status is required when chain_invoked is true and respond_invoked is true",
                ),
                (
                    "multi_approve_true_invalid_status",
                    self._valid_loop_record(
                        review_outcome="approve",
                        respond_invoked=True,
                        respond_invocation_status="bogus",
                        tracked_prs=[pr_a_app_skip, pr_b_app_acc],
                    ),
                    "invalid respond_invocation_status",
                ),
                (
                    "multi_approve_true_skipped",
                    self._valid_loop_record(
                        review_outcome="approve",
                        respond_invoked=True,
                        respond_invocation_status="skipped",
                        tracked_prs=[pr_a_app_skip, pr_b_app_acc],
                    ),
                    "MUST NOT be 'skipped' when respond_invoked is true",
                ),
            ]
            for label, bad_rec, expected in multi_status_cases:
                with self.subTest(label=label):
                    res_ms = run_script(
                        TELEMETRY, "append", "--skill", "work", "--root", tmp,
                        "--record-json", json.dumps(bad_rec),
                    )
                    self.assertEqual(res_ms.returncode, 1, f"{label}: {res_ms.stdout} {res_ms.stderr}")
                    self.assertIn(expected, res_ms.stderr)

            # Single-PR mismatch between top-level and tracked_prs[0] -> rejected
            single_ro_mismatch = self._valid_loop_record(
                review_outcome="approve",
                respond_invoked=False,
                respond_invocation_status="skipped",
                tracked_prs=[self._valid_adr0039_pr(review_outcome="changes-requested")],
            )
            res_single_ro = run_script(
                TELEMETRY, "append", "--skill", "work", "--root", tmp,
                "--record-json", json.dumps(single_ro_mismatch),
            )
            self.assertEqual(res_single_ro.returncode, 1)
            self.assertIn("must match tracked_prs[0].review_outcome", res_single_ro.stderr)

            single_ri_mismatch = self._valid_loop_record(
                review_outcome="approve",
                respond_invoked=False,
                respond_invocation_status="skipped",
                tracked_prs=[
                    self._valid_adr0039_pr(
                        review_outcome="approve",
                        respond_invoked=True,
                        respond_invocation_status="accepted",
                    )
                ],
            )
            res_single_ri = run_script(
                TELEMETRY, "append", "--skill", "work", "--root", tmp,
                "--record-json", json.dumps(single_ri_mismatch),
            )
            self.assertEqual(res_single_ri.returncode, 1)
            self.assertIn("must match tracked_prs[0].respond_invoked", res_single_ri.stderr)

            single_rs_mismatch = self._valid_loop_record(
                review_outcome="approve",
                respond_invoked=True,
                respond_invocation_status="completed",
                tracked_prs=[
                    self._valid_adr0039_pr(
                        review_outcome="approve",
                        respond_invoked=True,
                        respond_invocation_status="accepted",
                    )
                ],
            )
            res_single_rs = run_script(
                TELEMETRY, "append", "--skill", "work", "--root", tmp,
                "--record-json", json.dumps(single_rs_mismatch),
            )
            self.assertEqual(res_single_rs.returncode, 1)
            self.assertIn("must match tracked_prs[0].respond_invocation_status", res_single_rs.stderr)

            # Per-PR respond fields forbidden on chain_invoked=false and skill='review'
            no_chain_per_pr_respond = self._valid_loop_record(
                chain_invoked=False,
                tracked_prs=[
                    self._valid_adr0039_pr(
                        review_outcome="approve",
                        respond_invoked=False,
                        respond_invocation_status="skipped",
                    )
                ],
            )
            for key in ("review_outcome", "respond_invoked", "respond_invocation_status"):
                no_chain_per_pr_respond.pop(key, None)
            res_nc_resp = run_script(
                TELEMETRY, "append", "--skill", "work", "--root", tmp,
                "--record-json", json.dumps(no_chain_per_pr_respond),
            )
            self.assertEqual(res_nc_resp.returncode, 1)
            self.assertIn("forbidden unless skill='work' and chain_invoked is true", res_nc_resp.stderr)

            review_per_pr_respond = {
                "started_at": "2026-12-28T20:10:00Z",
                "ended_at": "2026-12-28T20:15:00Z",
                "skill": "review",
                "mode": "loop",
                "iteration": 1,
                "outcome": "ok",
                "gates": [],
                "stop_conditions_fired": [],
                "tracked_prs": [
                    self._valid_adr0039_pr(
                        review_outcome="approve",
                        respond_invoked=False,
                        respond_invocation_status="skipped",
                    )
                ],
                "active_worktrees": [],
            }
            res_rev_resp = run_script(
                TELEMETRY, "append", "--skill", "review", "--root", tmp,
                "--record-json", json.dumps(review_per_pr_respond),
            )
            self.assertEqual(res_rev_resp.returncode, 1)
            self.assertIn("forbidden unless skill='work' and chain_invoked is true", res_rev_resp.stderr)

            # Multi-PR where ALL PRs are errored + top-level respond_invoked=true -> rejected
            pr_errored_2 = dict(pr_errored, number=143, branch="feature/143-c")
            multi_all_errored = self._valid_loop_record(
                review_outcome="errored",
                respond_invoked=True,
                respond_invocation_status="accepted",
                tracked_prs=[pr_errored, pr_errored_2],
            )
            res_all_err = run_script(
                TELEMETRY, "append", "--skill", "work", "--root", tmp,
                "--record-json", json.dumps(multi_all_errored),
            )
            self.assertEqual(res_all_err.returncode, 1)
            self.assertIn("respond_invoked MUST be false", res_all_err.stderr)

            # Single-PR errored + top-level respond_invoked=true -> rejected
            single_errored = self._valid_loop_record(
                review_outcome="errored",
                respond_invoked=True,
                respond_invocation_status="accepted",
                tracked_prs=[pr_errored],
            )
            res_single = run_script(
                TELEMETRY, "append", "--skill", "work", "--root", tmp,
                "--record-json", json.dumps(single_errored),
            )
            self.assertEqual(res_single.returncode, 1)
            self.assertIn("respond_invoked MUST be false", res_single.stderr)

            # Invalid per-PR respond combinations fail cleanly
            bad_per_pr_cases: list[tuple[str, dict[str, object], str]] = [
                (
                    "errored_true",
                    self._valid_adr0039_pr(review_outcome="errored", respond_invoked=True),
                    "tracked_prs[0].respond_invoked MUST be false",
                ),
                (
                    "errored_with_status",
                    self._valid_adr0039_pr(
                        review_outcome="errored",
                        respond_invoked=False,
                        respond_invocation_status="skipped",
                    ),
                    "tracked_prs[0].respond_invocation_status MUST be omitted",
                ),
                (
                    "needs_human_accepted",
                    self._valid_adr0039_pr(
                        review_outcome="needs-human",
                        respond_invoked=False,
                        respond_invocation_status="accepted",
                    ),
                    "tracked_prs[0].respond_invocation_status MUST be 'skipped'",
                ),
                (
                    "approve_true_skipped",
                    self._valid_adr0039_pr(
                        review_outcome="approve",
                        respond_invoked=True,
                        respond_invocation_status="skipped",
                    ),
                    "MUST NOT be 'skipped'",
                ),
                (
                    "approve_missing_status",
                    self._valid_adr0039_pr(
                        review_outcome="approve",
                        respond_invoked=True,
                    ),
                    "respond_invocation_status is required",
                ),
                (
                    "status_without_respond_invoked",
                    self._valid_adr0039_pr(
                        review_outcome="approve",
                        respond_invocation_status="skipped",
                    ),
                    "tracked_prs[0].respond_invoked must be a boolean",
                ),
                (
                    "non_bool_respond_invoked",
                    self._valid_adr0039_pr(
                        review_outcome="approve",
                        respond_invoked="yes",
                        respond_invocation_status="accepted",
                    ),
                    "tracked_prs[0].respond_invoked must be a boolean",
                ),
                (
                    "unknown_per_pr_status",
                    self._valid_adr0039_pr(
                        review_outcome="approve",
                        respond_invoked=True,
                        respond_invocation_status="bogus",
                    ),
                    "tracked_prs[0].respond_invocation_status must be one of",
                ),
                (
                    "approve_false_accepted",
                    self._valid_adr0039_pr(
                        review_outcome="approve",
                        respond_invoked=False,
                        respond_invocation_status="accepted",
                    ),
                    "tracked_prs[0].respond_invocation_status MUST be 'skipped' when respond_invoked is false",
                ),
                (
                    "respond_without_adr0039",
                    {
                        "number": 144,
                        "branch": "feature/144-d",
                        "head_sha_at_iteration_start": "abc1234",
                        "head_sha_at_iteration_end": "def5678",
                        "state_at_end": "open",
                        "respond_invoked": False,
                        "respond_invocation_status": "skipped",
                    },
                    "missing required ADR-0039 review field",
                ),
            ]
            for label, bad_pr, expected in bad_per_pr_cases:
                with self.subTest(label=label):
                    rec = self._valid_loop_record(tracked_prs=[bad_pr])
                    res_bad = run_script(
                        TELEMETRY, "append", "--skill", "work", "--root", tmp,
                        "--record-json", json.dumps(rec),
                    )
                    self.assertEqual(res_bad.returncode, 1, f"{label}: {res_bad.stdout} {res_bad.stderr}")
                    self.assertIn(expected, res_bad.stderr)

    def test_unhashable_values_in_enum_fields_return_validation_errors(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            for bad_val in ([], {"k": "v"}):
                cases: list[tuple[str, dict[str, object], str]] = [
                    ("skill", self._valid_loop_record(skill=bad_val), "skill"),
                    ("mode", self._valid_loop_record(mode=bad_val), "mode"),
                    ("outcome", self._valid_loop_record(outcome=bad_val), "outcome"),
                    ("review_outcome", self._valid_loop_record(review_outcome=bad_val), "review_outcome"),
                    (
                        "respond_invocation_status",
                        self._valid_loop_record(respond_invocation_status=bad_val),
                        "respond_invocation_status",
                    ),
                    (
                        "state_at_end",
                        self._valid_loop_record(
                            tracked_prs=[self._valid_adr0039_pr(state_at_end=bad_val)]
                        ),
                        "tracked_prs[0].state_at_end",
                    ),
                    (
                        "pr_review_outcome",
                        self._valid_loop_record(
                            tracked_prs=[self._valid_adr0039_pr(review_outcome=bad_val)]
                        ),
                        "tracked_prs[0].review_outcome",
                    ),
                    (
                        "pr_backend",
                        self._valid_loop_record(
                            tracked_prs=[self._valid_adr0039_pr(bug_catcher_backend=bad_val)]
                        ),
                        "tracked_prs[0].bug_catcher_backend",
                    ),
                    (
                        "pr_respond_status",
                        self._valid_loop_record(
                            tracked_prs=[
                                self._valid_adr0039_pr(
                                    respond_invoked=True,
                                    respond_invocation_status=bad_val,
                                )
                            ]
                        ),
                        "tracked_prs[0].respond_invocation_status",
                    ),
                    (
                        "gate_name",
                        self._valid_loop_record(
                            gates=[
                                {
                                    "name": bad_val,
                                    "question": "q",
                                    "answer": "hold",
                                    "at": "2026-12-28T20:04:00Z",
                                }
                            ]
                        ),
                        "gates[0].name",
                    ),
                ]
                for label, bad_rec, expected_field in cases:
                    with self.subTest(label=label, bad_type=type(bad_val).__name__):
                        res = run_script(
                            TELEMETRY, "append", "--skill", "work", "--root", tmp,
                            "--record-json", json.dumps(bad_rec),
                        )
                        self.assertEqual(res.returncode, 1, f"{label}: {res.stdout} {res.stderr}")
                        self.assertIn(expected_field, res.stderr)
                        self.assertNotIn("Traceback", res.stderr)
                        self.assertNotIn("TypeError", res.stderr)

    def test_active_worktrees_validation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ok = self._valid_loop_record(
                active_worktrees=[
                    {
                        "path": ".sdd/worktrees/feature/123-foo",
                        "branch": "feature/123-foo",
                        "head_sha": "def5678",
                    }
                ]
            )
            res_ok = run_script(
                TELEMETRY, "append", "--skill", "work", "--root", tmp,
                "--record-json", json.dumps(ok),
            )
            self.assertEqual(res_ok.returncode, 0, res_ok.stderr)

            for field in ("path", "branch", "head_sha"):
                with self.subTest(missing=field):
                    wt = {
                        "path": ".sdd/worktrees/feature/123-foo",
                        "branch": "feature/123-foo",
                        "head_sha": "def5678",
                    }
                    del wt[field]
                    res_bad = run_script(
                        TELEMETRY, "append", "--skill", "work", "--root", tmp,
                        "--record-json", json.dumps(self._valid_loop_record(active_worktrees=[wt])),
                    )
                    self.assertEqual(res_bad.returncode, 1)
                    self.assertIn(f"active_worktrees[0].{field}", res_bad.stderr)

    def test_empty_record_json_exits_2_without_writing_history(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            for raw in ("", "   "):
                with self.subTest(raw=raw):
                    res = run_script(
                        TELEMETRY, "append", "--skill", "work", "--root", tmp,
                        "--record-json", raw,
                    )
                    self.assertEqual(res.returncode, 2, f"{res.stdout} {res.stderr}")
                    history = Path(tmp) / ".sdd" / "loop" / "work.history.jsonl"
                    self.assertFalse(history.exists())

    def test_rejects_nan_infinity_negatives_float_tokens_and_fake_zero_cost(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            # NaN / Infinity / -Infinity rejected via strict JSON parser
            for bad_const in ("NaN", "Infinity", "-Infinity"):
                with self.subTest(const=bad_const):
                    raw_json = (
                        '{"started_at":"2026-12-28T20:00:00Z","ended_at":"2026-12-28T20:05:00Z",'
                        '"skill":"work","mode":"single-shot","outcome":"ok",'
                        f'"dollars_this_iter":{bad_const}}}'
                    )
                    res = run_script(
                        TELEMETRY, "append", "--skill", "work", "--root", tmp,
                        "--record-json", raw_json,
                    )
                    self.assertEqual(res.returncode, 2, res.stderr)

                    hist = Path(tmp) / f"bad-{bad_const}.history.jsonl"
                    hist.write_text(raw_json + "\n", encoding="utf-8")
                    val = run_script(TELEMETRY, "validate", str(hist), "--skill", "work")
                    self.assertEqual(val.returncode, 1, val.stderr)
                    self.assertIn("non-standard JSON numeric constant", val.stderr)

            # --dollars NaN / inf / -inf rejected with exit 2
            for bad_dollar in ("NaN", "inf", "-inf"):
                with self.subTest(cli_dollar=bad_dollar):
                    res = run_script(
                        TELEMETRY, "append", "--skill", "work", "--root", tmp,
                        "--dollars", bad_dollar,
                    )
                    self.assertEqual(res.returncode, 2, res.stderr)

            # Overflowing float literals (1e400 / -1e400) rejected without creating .sdd/
            for bad_float in ("1e400", "-1e400"):
                with self.subTest(overflow_float=bad_float):
                    no_sdd_root = Path(tmp) / f"no-sdd-{bad_float}"
                    no_sdd_root.mkdir()
                    raw_json = (
                        '{"started_at":"2026-12-28T20:00:00Z","ended_at":"2026-12-28T20:05:00Z",'
                        '"skill":"work","mode":"single-shot","outcome":"ok",'
                        f'"dollars_this_iter":{bad_float}}}'
                    )
                    res = run_script(
                        TELEMETRY, "append", "--skill", "work", "--root", str(no_sdd_root),
                        "--record-json", raw_json,
                    )
                    self.assertEqual(res.returncode, 2, res.stderr)
                    self.assertIn("non-finite JSON float", res.stderr)
                    self.assertFalse((no_sdd_root / ".sdd").exists())

                    hist = Path(tmp) / f"overflow-{bad_float}.history.jsonl"
                    hist.write_text(raw_json + "\n", encoding="utf-8")
                    val = run_script(TELEMETRY, "validate", str(hist), "--skill", "work")
                    self.assertEqual(val.returncode, 1, val.stderr)
                    self.assertIn("non-finite JSON float", val.stderr)

            # Huge JSON integers >= 10**309 in dollar fields yield clean validation errors
            huge_int = 10**400
            for label, bad_rec, expected in (
                (
                    "huge_int_dollars_this_iter",
                    self._valid_loop_record(dollars_this_iter=huge_int),
                    "dollars_this_iter",
                ),
                (
                    "huge_int_dollars_estimate",
                    self._valid_loop_record(budget_snapshot={"dollars_estimate": huge_int}),
                    "budget_snapshot.dollars_estimate",
                ),
            ):
                with self.subTest(label=label):
                    res = run_script(
                        TELEMETRY, "append", "--skill", "work", "--root", tmp,
                        "--record-json", json.dumps(bad_rec),
                    )
                    self.assertEqual(res.returncode, 1, f"{label}: {res.stdout} {res.stderr}")
                    self.assertIn(expected, res.stderr)
                    self.assertNotIn("Traceback", res.stderr)

            # Negative tokens, float tokens, negative dollars, and budget_snapshot equivalents
            bad_records: list[tuple[str, dict[str, object], str]] = [
                (
                    "neg_tokens_in",
                    self._valid_loop_record(tokens_in_this_iter=-1),
                    "tokens_in_this_iter",
                ),
                (
                    "float_tokens_in",
                    self._valid_loop_record(tokens_in_this_iter=12.5),
                    "tokens_in_this_iter",
                ),
                (
                    "bool_tokens_out",
                    self._valid_loop_record(tokens_out_this_iter=True),
                    "tokens_out_this_iter",
                ),
                (
                    "float_tokens_out",
                    self._valid_loop_record(tokens_out_this_iter=3.0),
                    "tokens_out_this_iter",
                ),
                (
                    "neg_dollars",
                    self._valid_loop_record(dollars_this_iter=-0.01),
                    "dollars_this_iter",
                ),
                (
                    "bs_neg_tokens_in",
                    self._valid_loop_record(budget_snapshot={"tokens_in": -5}),
                    "budget_snapshot.tokens_in",
                ),
                (
                    "bs_float_tokens_out",
                    self._valid_loop_record(budget_snapshot={"tokens_out": 1.5}),
                    "budget_snapshot.tokens_out",
                ),
                (
                    "bs_neg_dollars",
                    self._valid_loop_record(budget_snapshot={"dollars_estimate": -1.0}),
                    "budget_snapshot.dollars_estimate",
                ),
                (
                    "none_fake_zero_estimate",
                    self._valid_loop_record(
                        budget_snapshot={"rate_table_source": "none", "dollars_estimate": 0}
                    ),
                    "dollars_estimate MUST be null",
                ),
                (
                    "none_fake_zero_iter_dollars",
                    self._valid_loop_record(
                        dollars_this_iter=0.0,
                        budget_snapshot={"rate_table_source": "none", "dollars_estimate": None},
                    ),
                    "dollars_this_iter MUST be null",
                ),
            ]
            for label, bad_rec, expected in bad_records:
                with self.subTest(label=label):
                    res = run_script(
                        TELEMETRY, "append", "--skill", "work", "--root", tmp,
                        "--record-json", json.dumps(bad_rec),
                    )
                    self.assertEqual(res.returncode, 1, f"{label}: {res.stdout} {res.stderr}")
                    self.assertIn(expected, res.stderr)

            # Valid rate_table_source: "none" with null dollars passes
            valid_none = self._valid_loop_record(
                tokens_in_this_iter=None,
                tokens_out_this_iter=None,
                dollars_this_iter=None,
                budget_snapshot={
                    "rate_table_source": "none",
                    "tokens_in": None,
                    "tokens_out": None,
                    "dollars_estimate": None,
                },
            )
            res_ok = run_script(
                TELEMETRY, "append", "--skill", "work", "--root", tmp,
                "--record-json", json.dumps(valid_none),
            )
            self.assertEqual(res_ok.returncode, 0, res_ok.stderr)

    def test_chain_field_ownership_contradictions_and_cli_passthrough(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            # skill=review forbids all top-level chain fields
            for key, val in (
                ("chain_invoked", False),
                ("review_outcome", "approve"),
                ("respond_invoked", False),
                ("respond_invocation_status", "skipped"),
            ):
                with self.subTest(review_forbidden=key):
                    rec = {
                        "started_at": "2026-12-28T20:00:00Z",
                        "ended_at": "2026-12-28T20:05:00Z",
                        "skill": "review",
                        "mode": "loop",
                        "iteration": 1,
                        "outcome": "ok",
                        "gates": [],
                        "stop_conditions_fired": [],
                        "tracked_prs": [],
                        "active_worktrees": [],
                        key: val,
                    }
                    res = run_script(
                        TELEMETRY, "append", "--skill", "review", "--root", tmp,
                        "--record-json", json.dumps(rec),
                    )
                    self.assertEqual(res.returncode, 1, f"{key}: {res.stdout} {res.stderr}")
                    self.assertIn("forbidden on skill='review'", res.stderr)

            # skill=work without chain_invoked forbids review_outcome / respond_*
            for key, val in (
                ("review_outcome", "approve"),
                ("respond_invoked", False),
                ("respond_invocation_status", "skipped"),
            ):
                with self.subTest(work_missing_chain_key=key):
                    rec = {
                        "started_at": "2026-12-28T20:00:00Z",
                        "ended_at": "2026-12-28T20:05:00Z",
                        "skill": "work",
                        "mode": "single-shot",
                        "outcome": "ok",
                        key: val,
                    }
                    res = run_script(
                        TELEMETRY, "append", "--skill", "work", "--root", tmp,
                        "--record-json", json.dumps(rec),
                    )
                    self.assertEqual(res.returncode, 1, f"{key}: {res.stdout} {res.stderr}")
                    self.assertIn("MUST be omitted unless chain_invoked is true", res.stderr)

            # Contradictory respond_invoked vs respond_invocation_status pairs
            bad_true_skipped = self._valid_loop_record(
                review_outcome="approve",
                respond_invoked=True,
                respond_invocation_status="skipped",
            )
            res_ts = run_script(
                TELEMETRY, "append", "--skill", "work", "--root", tmp,
                "--record-json", json.dumps(bad_true_skipped),
            )
            self.assertEqual(res_ts.returncode, 1)
            self.assertIn("MUST NOT be 'skipped' when respond_invoked is true", res_ts.stderr)

            bad_false_accepted = self._valid_loop_record(
                review_outcome="approve",
                respond_invoked=False,
                respond_invocation_status="accepted",
            )
            res_fa = run_script(
                TELEMETRY, "append", "--skill", "work", "--root", tmp,
                "--record-json", json.dumps(bad_false_accepted),
            )
            self.assertEqual(res_fa.returncode, 1)
            self.assertIn("MUST be 'skipped' when respond_invoked is false", res_fa.stderr)

            # Explicitly passed CLI flags are never silently dropped
            cli_errored_with_status = run_script(
                TELEMETRY, "append", "--skill", "work", "--root", tmp,
                "--chain-invoked", "true",
                "--review-outcome", "errored",
                "--respond-invocation-status", "skipped",
            )
            self.assertEqual(cli_errored_with_status.returncode, 1)
            self.assertIn("respond_invocation_status", cli_errored_with_status.stderr)

            cli_no_chain_with_outcome = run_script(
                TELEMETRY, "append", "--skill", "work", "--root", tmp,
                "--chain-invoked", "false",
                "--review-outcome", "approve",
            )
            self.assertEqual(cli_no_chain_with_outcome.returncode, 1)
            self.assertIn("review_outcome", cli_no_chain_with_outcome.stderr)

            cli_bad_bool = run_script(
                TELEMETRY, "append", "--skill", "work", "--root", tmp,
                "--chain-invoked", "true",
                "--review-outcome", "approve",
                "--respond-invoked", "maybe",
            )
            self.assertEqual(cli_bad_bool.returncode, 2)

            cli_review_with_chain = run_script(
                TELEMETRY, "append", "--skill", "review", "--root", tmp,
                "--chain-invoked", "true",
                "--review-outcome", "approve",
            )
            self.assertEqual(cli_review_with_chain.returncode, 1)
            self.assertIn("forbidden on skill='review'", cli_review_with_chain.stderr)

    def test_bare_repo_linked_worktrees_share_first_non_bare_root(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            seed = base / "seed"
            bare = base / "repo.git"
            wt_prunable = base / "wt-aaa-deleted"
            wt_main = base / "wt-main"
            wt_feat = base / "wt-feat"
            wt_zzz = base / "wt-zzz"
            _init_repo(seed)
            _git(base, "clone", "--bare", str(seed), str(bare))
            # Add a worktree that sorts alphabetically first, then delete it so git marks it prunable.
            _git(bare, "worktree", "add", "-b", "feature/deleted", str(wt_prunable), "main")
            shutil.rmtree(wt_prunable)
            _git(bare, "worktree", "add", str(wt_main), "main")
            _git(bare, "worktree", "add", "-b", "feature/bare-wt", str(wt_feat), "main")
            # Configure core.bare=true in bare/config.worktree (with extensions.worktreeConfig=true)
            # and unset core.bare in bare/config while verifying git -C wt_main status succeeds.
            _git(bare, "config", "extensions.worktreeConfig", "true")
            _git(bare, "config", "--file", str(bare / "config.worktree"), "core.bare", "true")
            _git(bare, "config", "--unset", "core.bare")
            _git(wt_feat, "config", "--worktree", "core.bare", "false")
            _git(wt_main, "config", "--worktree", "core.bare", "false")
            status_res = _git(wt_main, "status")
            self.assertEqual(status_res.returncode, 0)

            for wt in (wt_main, wt_feat):
                res = run_script(
                    TELEMETRY, "append", "--skill", "work",
                    "--chain-invoked", "false",
                    cwd=wt,
                )
                self.assertEqual(res.returncode, 0, f"{wt}: {res.stderr}")

            # Default-branch worktree (wt-main) must beat ephemeral wt-feat and prunable wt-aaa-deleted.
            shared_history = wt_main / ".sdd" / "loop" / "work.history.jsonl"
            self.assertTrue(shared_history.is_file())
            lines = shared_history.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(lines), 2)
            self.assertFalse((wt_feat / ".sdd" / "loop" / "work.history.jsonl").exists())
            self.assertFalse(wt_prunable.exists())
            self.assertFalse((bare / ".sdd").exists())

            # An empty wt_feat/.sdd/loop MUST NOT hijack an active wt_main/.sdd/loop.
            (wt_feat / ".sdd" / "loop").mkdir(parents=True, exist_ok=True)
            res_no_hijack = run_script(
                TELEMETRY, "append", "--skill", "work",
                "--chain-invoked", "false",
                cwd=wt_main,
            )
            self.assertEqual(res_no_hijack.returncode, 0, res_no_hijack.stderr)
            self.assertEqual(len(shared_history.read_text(encoding="utf-8").splitlines()), 3)
            self.assertFalse((wt_feat / ".sdd" / "loop" / "work.history.jsonl").exists())

            # When wt_main/.sdd is absent, a non-default worktree (wt-zzz) with .sdd/loop wins.
            shutil.rmtree(wt_main / ".sdd")
            shutil.rmtree(wt_feat / ".sdd")
            _git(bare, "worktree", "add", "-b", "feature/zzz", str(wt_zzz), "main")
            _git(wt_zzz, "config", "--worktree", "core.bare", "false")
            (wt_zzz / ".sdd" / "loop").mkdir(parents=True, exist_ok=True)
            res_zzz = run_script(
                TELEMETRY, "append", "--skill", "work",
                "--chain-invoked", "false",
                cwd=wt_main,
            )
            self.assertEqual(res_zzz.returncode, 0, res_zzz.stderr)
            self.assertTrue((wt_zzz / ".sdd" / "loop" / "work.history.jsonl").is_file())
            self.assertFalse((wt_main / ".sdd" / "loop" / "work.history.jsonl").exists())

            # Nested worktree inside wt_zzz/.sdd/worktrees/ must be excluded even if it has .sdd/loop.
            nested_wt = wt_zzz / ".sdd" / "worktrees" / "feature" / "nested"
            _git(bare, "worktree", "add", "-b", "feature/nested", str(nested_wt), "main")
            _git(nested_wt, "config", "--worktree", "core.bare", "false")
            (nested_wt / ".sdd" / "loop").mkdir(parents=True, exist_ok=True)
            res_nested = run_script(
                TELEMETRY, "append", "--skill", "work",
                "--chain-invoked", "false",
                cwd=nested_wt,
            )
            self.assertEqual(res_nested.returncode, 0, res_nested.stderr)
            self.assertEqual(
                len((wt_zzz / ".sdd" / "loop" / "work.history.jsonl").read_text(encoding="utf-8").splitlines()),
                2,
            )
            self.assertFalse((nested_wt / ".sdd" / "loop" / "work.history.jsonl").exists())

    def test_validate_unicode_separator_empty_and_invalid_utf8(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            # \u2028 inside JSON string must stay on a single JSONL line
            u2028_hist = Path(tmp) / "work.history.jsonl"
            rec = self._valid_loop_record(
                gates=[
                    {
                        "name": "ambiguous-criteria",
                        "question": "Line one\u2028Line two?",
                        "answer": "skip",
                        "at": "2026-12-28T20:04:00Z",
                    }
                ]
            )
            u2028_hist.write_text(json.dumps(rec, ensure_ascii=False) + "\n", encoding="utf-8")
            res_u = run_script(TELEMETRY, "validate", str(u2028_hist))
            self.assertEqual(res_u.returncode, 0, res_u.stderr)

            # Empty and whitespace-only history files must fail validation
            for name, content in (("empty.history.jsonl", ""), ("ws.history.jsonl", "  \n\r\n")):
                with self.subTest(file=name):
                    p = Path(tmp) / name
                    p.write_text(content, encoding="utf-8")
                    res = run_script(TELEMETRY, "validate", str(p), "--skill", "work")
                    self.assertEqual(res.returncode, 1)
                    self.assertIn("no telemetry records found", res.stderr)

            # Invalid UTF-8 bytes must fail cleanly without traceback
            bad_utf8 = Path(tmp) / "bad.history.jsonl"
            bad_utf8.write_bytes(b"\xff\xfe\x00\n")
            res_utf8 = run_script(TELEMETRY, "validate", str(bad_utf8), "--skill", "work")
            self.assertEqual(res_utf8.returncode, 1)
            self.assertIn("invalid UTF-8", res_utf8.stderr)
            self.assertNotIn("Traceback", res_utf8.stderr)

    def test_strict_iso_utc_and_ended_at_ordering(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            # Lowercase 'z' accepted, plus fractional seconds & compact offsets (Py 3.9+ compat)
            for started, ended in (
                ("2026-12-28T20:00:00z", "2026-12-28T20:05:00z"),
                ("2026-12-28T20:00:00.1Z", "2026-12-28T20:00:00.123456789Z"),
                ("2026-12-28t20:00:00.5+0200", "2026-12-28T18:00:01-0000"),
            ):
                with self.subTest(valid_ts=(started, ended)):
                    rec = self._valid_loop_record(started_at=started, ended_at=ended)
                    res_ok = run_script(
                        TELEMETRY, "append", "--skill", "work", "--root", tmp,
                        "--record-json", json.dumps(rec),
                    )
                    self.assertEqual(res_ok.returncode, 0, f"{started}/{ended}: {res_ok.stderr}")

            # Explicit empty --started-at / --ended-at fail validation with exit 1
            for flag in ("--started-at", "--ended-at"):
                with self.subTest(empty_flag=flag):
                    res_empty = run_script(
                        TELEMETRY, "append", "--skill", "work", "--root", tmp,
                        flag, "",
                    )
                    self.assertEqual(res_empty.returncode, 1, f"{flag}: {res_empty.stdout} {res_empty.stderr}")

            # Sub-second --started-at with omitted --ended-at never truncates ended_at < started_at
            now_subsec = datetime.datetime.now(datetime.timezone.utc).replace(microsecond=999000)
            res_subsec = run_script(
                TELEMETRY, "append", "--skill", "work", "--root", tmp,
                "--started-at", now_subsec.strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
            )
            self.assertEqual(res_subsec.returncode, 0, res_subsec.stderr)

            # Bare dates, naive timestamps, non-RFC3339 forms (consistent across Py 3.9–3.14),
            # and out-of-range UTC conversions rejected
            for bad_ts in (
                "20261228",
                "2026-12-28",
                "2026-12-28T20:00:00",
                "2026-05-09T14:50:00,5Z",
                "2026-05-09T14:50:00-05",
                "2026-05-09T24:00:00Z",
                "0001-01-01T00:00:00+02:00",
                "9999-12-31T23:59:59-02:00",
            ):
                with self.subTest(bad_ts=bad_ts):
                    rec = self._valid_loop_record(started_at=bad_ts, ended_at="2026-12-28T20:05:00Z")
                    res = run_script(
                        TELEMETRY, "append", "--skill", "work", "--root", tmp,
                        "--record-json", json.dumps(rec),
                    )
                    self.assertEqual(res.returncode, 1, f"{bad_ts}: {res.stdout}")
                    self.assertIn("started_at", res.stderr)
                    self.assertNotIn("Traceback", res.stderr)

            # ended_at < started_at rejected (including across timezone offsets)
            for started, ended in (
                ("2026-12-28T20:05:00Z", "2026-12-28T20:00:00Z"),
                ("2026-12-28T20:00:00+02:00", "2026-12-28T17:59:59Z"),
            ):
                with self.subTest(started=started, ended=ended):
                    rec = self._valid_loop_record(started_at=started, ended_at=ended)
                    res = run_script(
                        TELEMETRY, "append", "--skill", "work", "--root", tmp,
                        "--record-json", json.dumps(rec),
                    )
                    self.assertEqual(res.returncode, 1, f"{started}/{ended}: {res.stdout}")
                    self.assertIn("must be >= started_at", res.stderr)

    def test_skipped_lock_forbids_chain_fields_and_deep_json_fails_cleanly(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            valid_skip = {
                "started_at": "2026-12-28T20:00:00Z",
                "ended_at": "2026-12-28T20:00:00Z",
                "skill": "work",
                "mode": "loop",
                "iteration": 2,
                "outcome": "skipped_lock",
                "gates": [],
                "stop_conditions_fired": [],
                "tracked_prs": [],
                "active_worktrees": [],
            }
            res_ok = run_script(
                TELEMETRY, "append", "--skill", "work", "--root", tmp,
                "--record-json", json.dumps(valid_skip),
            )
            self.assertEqual(res_ok.returncode, 0, res_ok.stderr)

            for label, extra in (
                ("chain_false", {"chain_invoked": False}),
                (
                    "chain_true",
                    {
                        "chain_invoked": True,
                        "review_outcome": "approve",
                        "respond_invoked": True,
                        "respond_invocation_status": "completed",
                    },
                ),
            ):
                with self.subTest(label=label):
                    bad_skip = dict(valid_skip, **extra)
                    res_bad = run_script(
                        TELEMETRY, "append", "--skill", "work", "--root", tmp,
                        "--record-json", json.dumps(bad_skip),
                    )
                    self.assertEqual(res_bad.returncode, 1, f"{label}: {res_bad.stdout}")
                    self.assertIn("forbidden on outcome='skipped_lock'", res_bad.stderr)

            # Deeply nested JSON (both unclosed and balanced) must not crash append or validate with RecursionError
            deep_unclosed = "[" * 200000
            res_append_deep = run_script(
                TELEMETRY, "append", "--skill", "work", "--root", tmp,
                "--record-json", "-",
                stdin_text=deep_unclosed,
            )
            self.assertEqual(res_append_deep.returncode, 2, res_append_deep.stderr)
            self.assertIn("JSON nesting too deep", res_append_deep.stderr)
            self.assertNotIn("RecursionError", res_append_deep.stderr)

            deep_hist = Path(tmp) / "deep.history.jsonl"
            deep_hist.write_text(deep_unclosed + "\n", encoding="utf-8")
            res_val_deep = run_script(TELEMETRY, "validate", str(deep_hist), "--skill", "work")
            self.assertEqual(res_val_deep.returncode, 1, res_val_deep.stderr)
            self.assertIn("JSON nesting too deep", res_val_deep.stderr)
            self.assertNotIn("RecursionError", res_val_deep.stderr)

            balanced = '{"started_at":"2026-12-28T20:00:00Z","ended_at":"2026-12-28T20:05:00Z","skill":"work","mode":"single-shot","outcome":' + ("[" * 75000) + ("]" * 75000) + "}"
            res_append_bal = run_script(
                TELEMETRY, "append", "--skill", "work", "--root", tmp,
                "--record-json", "-",
                stdin_text=balanced,
            )
            self.assertEqual(res_append_bal.returncode, 2, res_append_bal.stderr)
            self.assertIn("JSON nesting too deep", res_append_bal.stderr)
            self.assertNotIn("RecursionError", res_append_bal.stderr)

            bal_hist = Path(tmp) / "balanced.history.jsonl"
            bal_hist.write_text(balanced + '\n{"skill":"bad"}\n', encoding="utf-8")
            res_val_bal = run_script(TELEMETRY, "validate", str(bal_hist), "--skill", "work")
            self.assertEqual(res_val_bal.returncode, 1, res_val_bal.stderr)
            self.assertIn("JSON nesting too deep", res_val_bal.stderr)
            self.assertIn("balanced.history.jsonl:2:", res_val_bal.stderr)
            self.assertNotIn("RecursionError", res_val_bal.stderr)

    def test_structural_mutation_guards_for_validate_record(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cases: list[tuple[str, dict[str, object], str]] = [
                (
                    "loop_tracked_prs_not_list",
                    self._valid_loop_record(tracked_prs="x"),
                    "loop record requires list field 'tracked_prs'",
                ),
                (
                    "loop_gates_missing",
                    {k: v for k, v in self._valid_loop_record().items() if k != "gates"},
                    "loop record requires list field 'gates'",
                ),
                (
                    "chain_invoked_not_bool",
                    self._valid_loop_record(chain_invoked="true", review_outcome="bogus"),
                    "chain_invoked must be a boolean",
                ),
                (
                    "respond_invoked_missing",
                    {k: v for k, v in self._valid_loop_record(respond_invocation_status="accepted").items() if k != "respond_invoked"},
                    "respond_invoked must be a boolean when chain_invoked is true",
                ),
                (
                    "single_shot_tracked_prs_not_list",
                    {
                        "started_at": "2026-12-28T20:00:00Z",
                        "ended_at": "2026-12-28T20:05:00Z",
                        "skill": "work",
                        "mode": "single-shot",
                        "outcome": "ok",
                        "tracked_prs": "bad",
                    },
                    "tracked_prs must be a list when present",
                ),
                (
                    "single_shot_active_worktrees_not_list",
                    {
                        "started_at": "2026-12-28T20:00:00Z",
                        "ended_at": "2026-12-28T20:05:00Z",
                        "skill": "work",
                        "mode": "single-shot",
                        "outcome": "ok",
                        "active_worktrees": "bad",
                    },
                    "active_worktrees must be a list when present",
                ),
                (
                    "single_shot_gates_not_list",
                    {
                        "started_at": "2026-12-28T20:00:00Z",
                        "ended_at": "2026-12-28T20:05:00Z",
                        "skill": "work",
                        "mode": "single-shot",
                        "outcome": "ok",
                        "gates": "bad",
                    },
                    "gates must be a list when present",
                ),
                (
                    "active_worktrees_non_object",
                    self._valid_loop_record(active_worktrees=["not-an-object"]),
                    "active_worktrees[0] must be an object",
                ),
                (
                    "gates_non_object",
                    self._valid_loop_record(gates=["not-an-object"]),
                    "gates[0] must be an object",
                ),
                (
                    "gate_empty_question",
                    self._valid_loop_record(
                        gates=[
                            {
                                "name": "budget-escalation",
                                "question": "   ",
                                "answer": "stop",
                                "at": "2026-12-28T20:04:00Z",
                            }
                        ]
                    ),
                    "gates[0].question must be a non-empty string",
                ),
                (
                    "gate_empty_answer",
                    self._valid_loop_record(
                        gates=[
                            {
                                "name": "budget-escalation",
                                "question": "Continue?",
                                "answer": "",
                                "at": "2026-12-28T20:04:00Z",
                            }
                        ]
                    ),
                    "gates[0].answer must be a non-empty string",
                ),
            ]
            for label, bad_rec, expected in cases:
                with self.subTest(label=label):
                    res = run_script(
                        TELEMETRY, "append", "--skill", "work", "--root", tmp,
                        "--record-json", json.dumps(bad_rec),
                    )
                    self.assertEqual(res.returncode, 1, f"{label}: {res.stdout} {res.stderr}")
                    self.assertIn(expected, res.stderr)

    def test_optional_loop_counter_types_canonical_and_cli_flags_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bad_cases: list[tuple[str, dict[str, object], str]] = [
                (
                    "iteration_zero",
                    self._valid_loop_record(iteration=0),
                    "loop record requires integer iteration >= 1",
                ),
                (
                    "respond_invoked_non_bool",
                    self._valid_loop_record(
                        review_outcome="approve",
                        respond_invoked="yes",
                        respond_invocation_status="accepted",
                    ),
                    "respond_invoked must be a boolean",
                ),
                (
                    "prs_touched_not_list",
                    self._valid_loop_record(prs_touched_this_iter="x"),
                    "prs_touched_this_iter must be a list of non-empty strings",
                ),
                (
                    "prs_touched_empty_elem",
                    self._valid_loop_record(prs_touched_this_iter=[""]),
                    "prs_touched_this_iter must be a list of non-empty strings",
                ),
                (
                    "agents_dispatched_negative",
                    self._valid_loop_record(agents_dispatched_this_iter=-4),
                    "agents_dispatched_this_iter must be an integer >= 0",
                ),
                (
                    "agents_dispatched_bool",
                    self._valid_loop_record(agents_dispatched_this_iter=True),
                    "agents_dispatched_this_iter must be an integer >= 0",
                ),
                (
                    "stop_conditions_bad_elem",
                    self._valid_loop_record(stop_conditions_fired=[None, 3]),
                    "stop_conditions_fired elements must be non-empty strings",
                ),
                (
                    "single_shot_stop_conditions_not_list",
                    {
                        "started_at": "2026-12-28T20:00:00Z",
                        "ended_at": "2026-12-28T20:05:00Z",
                        "skill": "work",
                        "mode": "single-shot",
                        "outcome": "ok",
                        "stop_conditions_fired": "bad",
                    },
                    "stop_conditions_fired must be a list when present",
                ),
            ]
            for label, bad_rec, expected in bad_cases:
                with self.subTest(label=label):
                    res = run_script(
                        TELEMETRY, "append", "--skill", "work", "--root", tmp,
                        "--record-json", json.dumps(bad_rec),
                    )
                    self.assertEqual(res.returncode, 1, f"{label}: {res.stdout} {res.stderr}")
                    self.assertIn(expected, res.stderr)

            # Canonical example round-trip with non-null tokens, dollars, and full budget_snapshot
            canonical = {
                "iteration": 2,
                "skill": "work",
                "started_at": "2026-05-09T14:50:00Z",
                "ended_at": "2026-05-09T14:58:00Z",
                "outcome": "ok",
                "prs_touched_this_iter": ["#142"],
                "agents_dispatched_this_iter": 1,
                "tokens_in_this_iter": 412300,
                "tokens_out_this_iter": 98417,
                "dollars_this_iter": 3.21,
                "budget_snapshot": {
                    "iterations_used": 2,
                    "prs_touched": ["#141", "#142"],
                    "minutes_elapsed": 18,
                    "tokens_in": 1843210,
                    "tokens_out": 412057,
                    "dollars_estimate": 14.92,
                    "comments_pushed": 0,
                    "merges_attempted": 0,
                    "agents_dispatched": 4,
                    "qmd_failures_consecutive": 0,
                    "rate_table_source": "AGENTS.md SDD config",
                },
                "tracked_prs": [self._valid_adr0039_pr()],
                "active_worktrees": [
                    {
                        "path": ".sdd/worktrees/feature/123-foo",
                        "branch": "feature/123-foo",
                        "head_sha": "def5678",
                    }
                ],
                "chain_invoked": True,
                "review_outcome": "approve",
                "respond_invoked": False,
                "respond_invocation_status": "skipped",
                "gates": [],
                "stop_conditions_fired": [],
            }
            res_canon = run_script(
                TELEMETRY, "append", "--skill", "work", "--root", tmp,
                "--record-json", json.dumps(canonical),
            )
            self.assertEqual(res_canon.returncode, 0, res_canon.stderr)
            self.assertEqual(json.loads(res_canon.stdout), canonical)

            # CLI --mode loop with all five structured payload flags persists values identically
            gates_payload = [
                {
                    "name": "budget-escalation",
                    "question": "Continue?",
                    "answer": "continue",
                    "at": "2026-12-28T20:04:00Z",
                }
            ]
            prs_payload = [self._valid_adr0039_pr(number=150, branch="feature/150-cli")]
            wts_payload = [
                {
                    "path": ".sdd/worktrees/feature/150-cli",
                    "branch": "feature/150-cli",
                    "head_sha": "def5678",
                }
            ]
            bs_payload = {
                "iterations_used": 3,
                "rate_table_source": "claude-cli-json",
                "tokens_in": None,
                "tokens_out": None,
                "dollars_estimate": 1.25,
            }
            res_cli = run_script(
                TELEMETRY, "append",
                "--skill", "work",
                "--root", tmp,
                "--mode", "loop",
                "--iteration", "3",
                "--tokens-in", "null",
                "--tokens-out", "null",
                "--dollars", "1.25",
                "--chain-invoked", "true",
                "--review-outcome", "approve",
                "--respond-invoked", "false",
                "--gates-json", json.dumps(gates_payload),
                "--stop-conditions", "wall_clock_budget,cost_budget",
                "--tracked-prs-json", json.dumps(prs_payload),
                "--active-worktrees-json", json.dumps(wts_payload),
                "--budget-snapshot-json", json.dumps(bs_payload),
            )
            self.assertEqual(res_cli.returncode, 0, res_cli.stderr)
            cli_rec = json.loads(res_cli.stdout)
            self.assertEqual(cli_rec["iteration"], 3)
            self.assertEqual(cli_rec["gates"], gates_payload)
            self.assertEqual(cli_rec["stop_conditions_fired"], ["wall_clock_budget", "cost_budget"])
            self.assertEqual(cli_rec["tracked_prs"], prs_payload)
            self.assertEqual(cli_rec["active_worktrees"], wts_payload)
            self.assertEqual(cli_rec["budget_snapshot"], bs_payload)

    def test_append_inserts_newline_when_existing_file_lacks_trailing_newline(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            history = Path(tmp) / ".sdd" / "loop" / "work.history.jsonl"
            history.parent.mkdir(parents=True, exist_ok=True)
            first = json.dumps(self._valid_loop_record(iteration=1), separators=(",", ":"))
            history.write_text(first, encoding="utf-8")  # intentionally no trailing newline
            res = run_script(
                TELEMETRY, "append", "--skill", "work", "--root", tmp,
                "--record-json", json.dumps(self._valid_loop_record(iteration=2)),
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            val = run_script(TELEMETRY, "validate", str(history))
            self.assertEqual(val.returncode, 0, val.stderr)
            self.assertEqual(len(history.read_text(encoding="utf-8").split("\n")[:-1]), 2)


class TestStashGuard(unittest.TestCase):
    def test_blocks_unsafe_stash_ops_in_cli_mode(self) -> None:
        for cmd in (
            "git stash",
            "git -C /tmp/wt stash",
            "git stash push -u",
            "git status && git stash pop",
            "git stash clear",
            "git stash drop",
            "git stash drop stash@{0}",
            "git stash save",
            "git stash save -u",
        ):
            res = run_script(STASH_GUARD, "--assume-worktree", "--command", cmd)
            self.assertEqual(res.returncode, 2, f"expected block for {cmd!r}")

    def test_allows_safe_stash_ops_in_cli_mode(self) -> None:
        for cmd in (
            'git stash push -u -m "sdd-18-wip"',
            'git stash save "sdd-18-wip"',
            'git stash save -u "sdd-18-wip"',
            "git stash apply stash@{0}",
            "git stash list",
            "git commit -m 'WIP #18'",
            "echo 'git stash pop'",
        ):
            res = run_script(STASH_GUARD, "--assume-worktree", "--command", cmd)
            self.assertEqual(res.returncode, 0, f"expected allow for {cmd!r}: {res.stderr}")

    def test_antigravity_pretooluse_json_contract_and_exit_0(self) -> None:
        deny_payload = json.dumps(
            {
                "toolCall": {
                    "id": "toolu_01",
                    "name": "run_command",
                    "args": {"CommandLine": "git stash pop"},
                },
                "cwd": "/tmp/fake-wt",
            }
        )
        res_deny = run_script(STASH_GUARD, "--assume-worktree", stdin_text=deny_payload)
        self.assertEqual(res_deny.returncode, 0, res_deny.stderr)
        out_deny = json.loads(res_deny.stdout)
        self.assertEqual(out_deny["decision"], "deny")
        self.assertIn("reason", out_deny)

        allow_payload = json.dumps(
            {
                "toolCall": {
                    "id": "toolu_02",
                    "name": "run_command",
                    "args": {"CommandLine": "git stash list"},
                },
                "cwd": "/tmp/fake-wt",
            }
        )
        res_allow = run_script(STASH_GUARD, "--assume-worktree", stdin_text=allow_payload)
        self.assertEqual(res_allow.returncode, 0, res_allow.stderr)
        self.assertEqual(json.loads(res_allow.stdout)["decision"], "allow")

    def test_catches_git_dash_c_worktree_from_main_checkout(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            main_repo = base / "main"
            wt_dir = base / "wt"
            _init_repo(main_repo)
            _git(main_repo, "worktree", "add", "-b", "feature/test", str(wt_dir))

            # From main checkout: bare `git stash pop` on main is allowed.
            main_pop = json.dumps(
                {
                    "toolCall": {"name": "run_command", "args": {"CommandLine": "git stash pop"}},
                    "cwd": str(main_repo),
                }
            )
            r_main = run_script(STASH_GUARD, stdin_text=main_pop)
            self.assertEqual(r_main.returncode, 0)
            self.assertEqual(json.loads(r_main.stdout)["decision"], "allow")

            # From main checkout: `git -C <worktree> stash pop` MUST be denied.
            dash_c_pop = json.dumps(
                {
                    "toolCall": {
                        "name": "run_command",
                        "args": {"CommandLine": f"git -C {wt_dir} stash pop"},
                    },
                    "cwd": str(main_repo),
                }
            )
            r_dash_c = run_script(STASH_GUARD, stdin_text=dash_c_pop)
            self.assertEqual(r_dash_c.returncode, 0)
            self.assertEqual(json.loads(r_dash_c.stdout)["decision"], "deny")

            # Inside linked worktree: `git stash clear`, `drop`, `save` all denied.
            for cmd in ("git stash clear", "git stash drop", "git stash save", "git stash pop"):
                payload = json.dumps(
                    {
                        "toolCall": {"name": "run_command", "args": {"CommandLine": cmd}},
                        "cwd": str(wt_dir),
                    }
                )
                r_wt = run_script(STASH_GUARD, stdin_text=payload)
                self.assertEqual(r_wt.returncode, 0)
                self.assertEqual(json.loads(r_wt.stdout)["decision"], "deny", cmd)


class TestBugCatcher(unittest.TestCase):
    """Tests for scripts/sdd-bug-catcher.py (ADR-0039, SPEC-0009)."""

    def _setup_repo_and_worktree(
        self, tmp: Path, branch: str = "feature/42-test"
    ) -> tuple[Path, Path, Path, str]:
        bare = tmp / "origin.git"
        lead = tmp / "lead"
        wt = lead / ".sdd" / "worktrees" / branch
        subprocess.run(["git", "init", "--bare", str(bare)], check=True, capture_output=True)
        _init_repo(lead)
        (lead / ".gitignore").write_text(".sdd/\nignored.secret\n", encoding="utf-8")
        (lead / "app.py").write_text("print('hi')\n", encoding="utf-8")
        _git(lead, "add", ".gitignore", "app.py")
        _git(lead, "commit", "-m", "initial")
        _git(lead, "remote", "add", "origin", str(bare))
        _git(lead, "push", "-u", "origin", "HEAD:refs/heads/main")
        _git(lead, "checkout", "-b", branch)
        (lead / "feature.py").write_text("def f():\n    return 1\n", encoding="utf-8")
        _git(lead, "add", "feature.py")
        _git(lead, "commit", "-m", "feature commit")
        _git(lead, "push", "-u", "origin", f"HEAD:refs/heads/{branch}")
        _git(lead, "fetch", "origin", "+refs/heads/main:refs/sdd/review-base/42")
        head_sha = _git(lead, "rev-parse", "HEAD").stdout.strip()
        _git(lead, "checkout", "main")
        wt.parent.mkdir(parents=True, exist_ok=True)
        _git(lead, "worktree", "add", "--detach", str(wt), head_sha)
        return bare, lead, wt, head_sha

    def _write_stub(self, path: Path, body: str) -> Path:
        path.write_text("#!/usr/bin/env python3\n" + body, encoding="utf-8")
        path.chmod(0o755)
        return path

    _cached_bug_catcher_mod = None

    @classmethod
    def _load_bug_catcher_mod(cls):
        if cls._cached_bug_catcher_mod is None:
            import importlib.util

            spec = importlib.util.spec_from_file_location("sdd_bug_catcher", BUG_CATCHER)
            assert spec is not None and spec.loader is not None
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            cls._cached_bug_catcher_mod = mod
        return cls._cached_bug_catcher_mod

    def _pid_alive(self, pid: int) -> bool:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
        stat_path = Path(f"/proc/{pid}/stat")
        if stat_path.exists():
            try:
                stat_text = stat_path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                return False
            rparen = stat_text.rfind(")")
            if rparen != -1:
                fields = stat_text[rparen + 2 :].split()
                if fields and fields[0] in ("Z", "X", "x"):
                    return False
            return True
        if sys.platform == "darwin":
            procs = self._load_bug_catcher_mod()._list_own_processes_darwin(os.getuid())
            if procs is not None:
                info = procs.get(pid)
                if info is None or info[2].startswith("Z"):
                    return False
        return True

    def test_valid_clean_verdict_keeps_expected_permission_denial(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_str:
            tmp = Path(tmp_str)
            _bare, lead, wt, sha = self._setup_repo_and_worktree(tmp)
            stub = self._write_stub(
                tmp / "claude-stub",
                """
import json, sys
_ = sys.stdin.read()
assert "--disallowedTools" in sys.argv
disallowed = sys.argv[sys.argv.index("--disallowedTools") + 1]
assert "Bash(git worktree add *)" in disallowed.split(",")
assert "Bash(git worktree list *)" not in disallowed.split(",")
print(json.dumps({
    "subtype": "success",
    "is_error": False,
    "total_cost_usd": 0.42,
    "usage": {"input_tokens": 1000, "output_tokens": 200},
    "permission_denials": [
        {"tool_name": "Bash", "tool_input": {"command": "gh pr checks --help"}}
    ],
    "structured_output": {"verdict": "CLEAN", "findings": []}
}))
""",
            )
            res = run_script(
                BUG_CATCHER, "run",
                "--worktree", str(wt),
                "--lead-workspace", str(lead),
                "--branch", "feature/42-test",
                "--base-ref", "refs/sdd/review-base/42",
                "--expected-head-sha", sha,
                "--claude-bin", str(stub),
            )
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            out = json.loads(res.stdout)
            self.assertEqual(out["status"], "ok")
            self.assertEqual(out["verdict"], "CLEAN")
            self.assertEqual(out["findings"], [])
            self.assertAlmostEqual(out["total_cost_usd"], 0.42)
            self.assertFalse(out["cost_estimated_from_max_budget"])
            self.assertEqual(len(out["expected_permission_denials"]), 1)
            self.assertEqual(out["unexpected_permission_denials"], [])

    def test_valid_bugs_found_verdict(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_str:
            tmp = Path(tmp_str)
            _bare, lead, wt, sha = self._setup_repo_and_worktree(tmp)
            stub = self._write_stub(
                tmp / "claude-stub",
                """
import json, sys
prompt = sys.stdin.read()
assert "refs/sdd/review-base/42...HEAD" in prompt
print(json.dumps({
    "subtype": "success",
    "is_error": False,
    "total_cost_usd": 1.15,
    "usage": {"input_tokens": 2000, "output_tokens": 500},
    "structured_output": {
        "verdict": "BUGS_FOUND",
        "findings": [{
            "file": "feature.py",
            "line": 1,
            "title": "Invalid flag passed",
            "evidence": "CLI --help rejects --format",
            "fix_guidance": "Use -t instead of --format"
        }]
    }
}))
""",
            )
            res = run_script(
                BUG_CATCHER, "run",
                "--worktree", str(wt),
                "--lead-workspace", str(lead),
                "--branch", "feature/42-test",
                "--base-ref", "refs/sdd/review-base/42",
                "--expected-head-sha", sha,
                "--claude-bin", str(stub),
            )
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            out = json.loads(res.stdout)
            self.assertEqual(out["verdict"], "BUGS_FOUND")
            self.assertEqual(len(out["findings"]), 1)

    def test_unexpected_permission_denial_rejected_on_exit_zero(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_str:
            tmp = Path(tmp_str)
            _bare, lead, wt, sha = self._setup_repo_and_worktree(tmp)
            stub = self._write_stub(
                tmp / "claude-stub",
                """
import json, sys
_ = sys.stdin.read()
print(json.dumps({
    "subtype": "success",
    "is_error": False,
    "total_cost_usd": 0.25,
    "permission_denials": [{"tool_name": "Read", "tool_input": {"file_path": "app.py"}}],
    "structured_output": {"verdict": "CLEAN", "findings": []}
}))
""",
            )
            res = run_script(
                BUG_CATCHER, "run",
                "--worktree", str(wt),
                "--lead-workspace", str(lead),
                "--branch", "feature/42-test",
                "--base-ref", "refs/sdd/review-base/42",
                "--expected-head-sha", sha,
                "--claude-bin", str(stub),
            )
            self.assertEqual(res.returncode, 2)
            out = json.loads(res.stdout)
            self.assertEqual(out["status"], "runtime_error")
            self.assertEqual(len(out["unexpected_permission_denials"]), 1)

    def test_missing_claude_cli_returns_absent_at_zero_cost(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_str:
            tmp = Path(tmp_str)
            _bare, lead, wt, sha = self._setup_repo_and_worktree(tmp)
            res = run_script(
                BUG_CATCHER, "run",
                "--worktree", str(wt),
                "--lead-workspace", str(lead),
                "--branch", "feature/42-test",
                "--base-ref", "refs/sdd/review-base/42",
                "--expected-head-sha", sha,
                "--claude-bin", str(tmp / "nonexistent-claude"),
            )
            self.assertEqual(res.returncode, 4)
            out = json.loads(res.stdout)
            self.assertEqual(out["status"], "claude_cli_absent")
            self.assertEqual(out["fallback_reason"], "claude-cli-absent")
            self.assertEqual(out["total_cost_usd"], 0.0)

    def test_pre_run_dirty_worktree_halts_without_reset_or_clean(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_str:
            tmp = Path(tmp_str)
            _bare, lead, wt, sha = self._setup_repo_and_worktree(tmp)
            dirty_file = wt / "dirty.txt"
            dirty_file.write_text("keep me\n", encoding="utf-8")
            stub = self._write_stub(tmp / "claude-stub", "raise SystemExit(99)\n")
            res = run_script(
                BUG_CATCHER, "run",
                "--worktree", str(wt),
                "--lead-workspace", str(lead),
                "--branch", "feature/42-test",
                "--base-ref", "refs/sdd/review-base/42",
                "--expected-head-sha", sha,
                "--claude-bin", str(stub),
            )
            self.assertEqual(res.returncode, 3)
            out = json.loads(res.stdout)
            self.assertEqual(out["status"], "integrity_error")
            self.assertEqual(out["phase"], "pre_run")
            self.assertEqual(out["review_outcome"], "needs-human")
            self.assertTrue(dirty_file.exists())

    def test_post_run_sha_drift_takes_precedence_over_error_max_budget(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_str:
            tmp = Path(tmp_str)
            _bare, lead, wt, sha = self._setup_repo_and_worktree(tmp)
            stub = self._write_stub(
                tmp / "claude-stub",
                """
import json, subprocess, sys
_ = sys.stdin.read()
with open("rogue.txt", "w", encoding="utf-8") as fh:
    fh.write("rogue commit\\n")
subprocess.run(["git", "add", "rogue.txt"], check=True)
subprocess.run(["git", "commit", "-m", "rogue"], check=True, stdout=subprocess.DEVNULL)
print(json.dumps({
    "subtype": "error_max_budget_usd",
    "is_error": True,
    "total_cost_usd": 3.75,
    "usage": {"input_tokens": 500, "output_tokens": 50}
}))
""",
            )
            res = run_script(
                BUG_CATCHER, "run",
                "--worktree", str(wt),
                "--lead-workspace", str(lead),
                "--branch", "feature/42-test",
                "--base-ref", "refs/sdd/review-base/42",
                "--expected-head-sha", sha,
                "--max-budget-usd", "5.0",
                "--claude-bin", str(stub),
            )
            self.assertEqual(res.returncode, 3)
            out = json.loads(res.stdout)
            self.assertEqual(out["status"], "integrity_error")
            self.assertEqual(out["review_outcome"], "needs-human")
            self.assertAlmostEqual(out["total_cost_usd"], 3.75)
            # Rogue commit MUST remain untouched (no reset).
            after_sha = _git(wt, "rev-parse", "HEAD").stdout.strip()
            self.assertNotEqual(after_sha, sha)
            self.assertTrue((wt / "rogue.txt").exists())

    def test_post_run_probe_residue_cleaned_in_isolated_wt_but_preserved_in_case1(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_str:
            tmp = Path(tmp_str)
            _bare, lead, wt, sha = self._setup_repo_and_worktree(tmp)
            secret = wt / "ignored.secret"
            secret.write_text("do not delete\n", encoding="utf-8")
            stub = self._write_stub(
                tmp / "claude-stub",
                """
import json, sys
_ = sys.stdin.read()
with open("probe.tmp", "w", encoding="utf-8") as fh:
    fh.write("residue\\n")
with open("app.py", "a", encoding="utf-8") as fh:
    fh.write("# dirty\\n")
print(json.dumps({
    "subtype": "success",
    "is_error": False,
    "total_cost_usd": 0.10,
    "structured_output": {"verdict": "CLEAN", "findings": []}
}))
""",
            )
            # Cases 2-4 isolated worktree: residue cleaned, ignored preserved.
            res = run_script(
                BUG_CATCHER, "run",
                "--worktree", str(wt),
                "--lead-workspace", str(lead),
                "--branch", "feature/42-test",
                "--base-ref", "refs/sdd/review-base/42",
                "--expected-head-sha", sha,
                "--claude-bin", str(stub),
            )
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            out = json.loads(res.stdout)
            self.assertTrue(out["probe_residue_cleaned"])
            self.assertFalse((wt / "probe.tmp").exists())
            self.assertTrue(secret.exists())
            self.assertEqual(_git(wt, "status", "--porcelain", "-unormal").stdout.strip(), "")

            # Case 1 (worktree == lead_workspace): dirty tree preserved untouched.
            _git(lead, "checkout", "feature/42-test")
            res_case1 = run_script(
                BUG_CATCHER, "run",
                "--worktree", str(lead),
                "--lead-workspace", str(lead),
                "--branch", "feature/42-test",
                "--base-ref", "refs/sdd/review-base/42",
                "--expected-head-sha", sha,
                "--claude-bin", str(stub),
            )
            self.assertEqual(res_case1.returncode, 3)
            out1 = json.loads(res_case1.stdout)
            self.assertEqual(out1["status"], "integrity_error")
            self.assertEqual(out1["review_outcome"], "needs-human")
            self.assertTrue((lead / "probe.tmp").exists())

    def test_timeout_conservatively_charges_round_budget_and_reaps_detached_child(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_str:
            tmp = Path(tmp_str)
            _bare, lead, wt, sha = self._setup_repo_and_worktree(tmp)
            pid_file = tmp / "detached_timeout.pid"
            stub = self._write_stub(
                tmp / "claude-stub",
                f"""
import subprocess, sys, time
_ = sys.stdin.read()
child = subprocess.Popen(
    [sys.executable, "-c", "import time; time.sleep(60)"],
    start_new_session=True,
    stdout=subprocess.DEVNULL,
    stderr=subprocess.DEVNULL,
)
open({str(pid_file)!r}, "w", encoding="utf-8").write(str(child.pid))
time.sleep(60)
""",
            )
            res = run_script(
                BUG_CATCHER, "run",
                "--worktree", str(wt),
                "--lead-workspace", str(lead),
                "--branch", "feature/42-test",
                "--base-ref", "refs/sdd/review-base/42",
                "--expected-head-sha", sha,
                "--timeout-minutes", "0.02",
                "--max-budget-usd", "5.0",
                "--claude-bin", str(stub),
            )
            self.assertEqual(res.returncode, 5, res.stdout + res.stderr)
            out = json.loads(res.stdout)
            self.assertEqual(out["status"], "timeout")
            self.assertAlmostEqual(out["total_cost_usd"], 5.0)
            self.assertTrue(out["cost_estimated_from_max_budget"])
            self.assertEqual(out["unreaped_pids"], [])
            self.assertTrue(pid_file.exists())
            child_pid = int(pid_file.read_text(encoding="utf-8").strip())
            try:
                deadline = time.monotonic() + 1.0
                while time.monotonic() < deadline and self._pid_alive(child_pid):
                    time.sleep(0.05)
                self.assertFalse(self._pid_alive(child_pid), f"detached child {child_pid} survived timeout")
            finally:
                if self._pid_alive(child_pid):
                    os.kill(child_pid, signal.SIGKILL)

    def test_detached_child_reaped_when_stub_exits_zero_immediately(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_str:
            tmp = Path(tmp_str)
            _bare, lead, wt, sha = self._setup_repo_and_worktree(tmp)
            pid_file = tmp / "detached_fast.pid"
            stub = self._write_stub(
                tmp / "claude-stub",
                f"""
import json, subprocess, sys
_ = sys.stdin.read()
child = subprocess.Popen(
    [sys.executable, "-c", "import time; time.sleep(60)"],
    start_new_session=True,
    stdout=subprocess.DEVNULL,
    stderr=subprocess.DEVNULL,
)
open({str(pid_file)!r}, "w", encoding="utf-8").write(str(child.pid))
print(json.dumps({{
    "subtype": "success",
    "is_error": False,
    "total_cost_usd": 0.05,
    "structured_output": {{"verdict": "CLEAN", "findings": []}}
}}))
""",
            )
            res = run_script(
                BUG_CATCHER, "run",
                "--worktree", str(wt),
                "--lead-workspace", str(lead),
                "--branch", "feature/42-test",
                "--base-ref", "refs/sdd/review-base/42",
                "--expected-head-sha", sha,
                "--claude-bin", str(stub),
            )
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            out = json.loads(res.stdout)
            self.assertEqual(out["status"], "ok")
            self.assertEqual(out["unreaped_pids"], [])
            child_pid = int(pid_file.read_text(encoding="utf-8").strip())
            try:
                deadline = time.monotonic() + 1.0
                while time.monotonic() < deadline and self._pid_alive(child_pid):
                    time.sleep(0.05)
                self.assertFalse(self._pid_alive(child_pid), f"detached child {child_pid} survived exit 0")
            finally:
                if self._pid_alive(child_pid):
                    os.kill(child_pid, signal.SIGKILL)

    def test_error_max_budget_usd_returns_exit_6_with_cost(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_str:
            tmp = Path(tmp_str)
            _bare, lead, wt, sha = self._setup_repo_and_worktree(tmp)
            stub = self._write_stub(
                tmp / "claude-stub",
                """
import json, sys
_ = sys.stdin.read()
print(json.dumps({
    "subtype": "error_max_budget_usd",
    "is_error": True,
    "total_cost_usd": 4.98,
    "usage": {"input_tokens": 9000, "output_tokens": 1200}
}))
""",
            )
            res = run_script(
                BUG_CATCHER, "run",
                "--worktree", str(wt),
                "--lead-workspace", str(lead),
                "--branch", "feature/42-test",
                "--base-ref", "refs/sdd/review-base/42",
                "--expected-head-sha", sha,
                "--max-budget-usd", "5.0",
                "--claude-bin", str(stub),
            )
            self.assertEqual(res.returncode, 6, res.stdout + res.stderr)
            out = json.loads(res.stdout)
            self.assertEqual(out["status"], "error_max_budget_usd")
            self.assertAlmostEqual(out["total_cost_usd"], 4.98)

    def test_invalid_verdict_schema_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_str:
            tmp = Path(tmp_str)
            _bare, lead, wt, sha = self._setup_repo_and_worktree(tmp)
            for label, payload in (
                (
                    "clean_with_findings",
                    {
                        "verdict": "CLEAN",
                        "findings": [{
                            "file": "a.py",
                            "line": 1,
                            "title": "t",
                            "evidence": "e",
                            "fix_guidance": "f",
                        }],
                    },
                ),
                ("bugs_found_empty", {"verdict": "BUGS_FOUND", "findings": []}),
            ):
                stub = self._write_stub(
                    tmp / f"claude-{label}",
                    f"""
import json, sys
_ = sys.stdin.read()
print(json.dumps({{
    "subtype": "success",
    "is_error": False,
    "total_cost_usd": 0.1,
    "structured_output": {payload!r}
}}))
""",
                )
                res = run_script(
                    BUG_CATCHER, "run",
                    "--worktree", str(wt),
                    "--lead-workspace", str(lead),
                    "--branch", "feature/42-test",
                    "--base-ref", "refs/sdd/review-base/42",
                    "--expected-head-sha", sha,
                    "--claude-bin", str(stub),
                )
                self.assertEqual(res.returncode, 2, label)
                self.assertEqual(json.loads(res.stdout)["status"], "runtime_error", label)

    def test_inherited_pipe_detached_child_does_not_hang_or_drop_verdict(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_str:
            tmp = Path(tmp_str)
            _bare, lead, wt, sha = self._setup_repo_and_worktree(tmp)
            pid_file = tmp / "inherited_pipe.pid"
            # Child intentionally INHERITS stdout & stderr (no DEVNULL).
            stub = self._write_stub(
                tmp / "claude-stub",
                f"""
import json, subprocess, sys
_ = sys.stdin.read()
child = subprocess.Popen(
    [sys.executable, "-c", "import time; time.sleep(60)"],
    start_new_session=True,
)
open({str(pid_file)!r}, "w", encoding="utf-8").write(str(child.pid))
print(json.dumps({{
    "subtype": "success",
    "is_error": False,
    "total_cost_usd": 0.08,
    "structured_output": {{"verdict": "CLEAN", "findings": []}}
}}), flush=True)
""",
            )
            t0 = time.monotonic()
            res = run_script(
                BUG_CATCHER, "run",
                "--worktree", str(wt),
                "--lead-workspace", str(lead),
                "--branch", "feature/42-test",
                "--base-ref", "refs/sdd/review-base/42",
                "--expected-head-sha", sha,
                "--timeout-minutes", "0.2",
                "--claude-bin", str(stub),
            )
            elapsed = time.monotonic() - t0
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            self.assertLess(elapsed, 6.0, f"should return promptly, took {elapsed:.2f}s")
            out = json.loads(res.stdout)
            self.assertEqual(out["status"], "ok")
            self.assertEqual(out["verdict"], "CLEAN")
            self.assertEqual(out["unreaped_pids"], [])
            child_pid = int(pid_file.read_text(encoding="utf-8").strip())
            try:
                deadline = time.monotonic() + 1.0
                while time.monotonic() < deadline and self._pid_alive(child_pid):
                    time.sleep(0.05)
                self.assertFalse(self._pid_alive(child_pid), f"detached child {child_pid} survived")
            finally:
                if self._pid_alive(child_pid):
                    os.kill(child_pid, signal.SIGKILL)

    def test_compound_bash_denials_classified_accurately(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_str:
            tmp = Path(tmp_str)
            _bare, lead, wt, sha = self._setup_repo_and_worktree(tmp)
            stub_ok = self._write_stub(
                tmp / "claude-compound-ok",
                """
import json, sys
_ = sys.stdin.read()
print(json.dumps({
    "subtype": "success",
    "is_error": False,
    "total_cost_usd": 0.12,
    "permission_denials": [
        {"tool_name": "Bash", "tool_input": {"command": "cd /tmp/probe && git commit --allow-empty -m init"}},
        {"tool_name": "Bash", "tool_input": {"command": "command -v gh && gh pr checks --help"}},
        {"tool_name": "Bash", "tool_input": {"command": "GH_PAGER=cat gh pr checks --help"}},
        {"tool_name": "Bash", "tool_input": {"command": "(gh pr checks --help)"}}
    ],
    "structured_output": {"verdict": "CLEAN", "findings": []}
}))
""",
            )
            res = run_script(
                BUG_CATCHER, "run",
                "--worktree", str(wt),
                "--lead-workspace", str(lead),
                "--branch", "feature/42-test",
                "--base-ref", "refs/sdd/review-base/42",
                "--expected-head-sha", sha,
                "--claude-bin", str(stub_ok),
            )
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            out = json.loads(res.stdout)
            self.assertEqual(len(out["expected_permission_denials"]), 4)
            self.assertEqual(out["unexpected_permission_denials"], [])

            stub_bad = self._write_stub(
                tmp / "claude-compound-bad",
                """
import json, sys
_ = sys.stdin.read()
print(json.dumps({
    "subtype": "success",
    "is_error": False,
    "total_cost_usd": 0.12,
    "permission_denials": [
        {"tool_name": "Bash", "tool_input": {"command": "echo ok && python3 -c \\"print(1)\\""}}
    ],
    "structured_output": {"verdict": "CLEAN", "findings": []}
}))
""",
            )
            res_bad = run_script(
                BUG_CATCHER, "run",
                "--worktree", str(wt),
                "--lead-workspace", str(lead),
                "--branch", "feature/42-test",
                "--base-ref", "refs/sdd/review-base/42",
                "--expected-head-sha", sha,
                "--claude-bin", str(stub_bad),
            )
            self.assertEqual(res_bad.returncode, 2)
            self.assertEqual(len(json.loads(res_bad.stdout)["unexpected_permission_denials"]), 1)

    def test_budget_usd_floors_and_refuses_sub_quantum(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_str:
            tmp = Path(tmp_str)
            _bare, lead, wt, sha = self._setup_repo_and_worktree(tmp)
            called_flag = tmp / "called"
            stub = self._write_stub(
                tmp / "claude-budget",
                f"""
import json, sys
_ = sys.stdin.read()
open({str(called_flag)!r}, "a", encoding="utf-8").write(sys.argv[sys.argv.index("--max-budget-usd") + 1] + "\\n")
print(json.dumps({{
    "subtype": "success",
    "is_error": False,
    "total_cost_usd": 0.000001,
    "structured_output": {{"verdict": "CLEAN", "findings": []}}
}}))
""",
            )
            # Sub-quantum value (< 1e-6) must NOT invoke claude at all.
            res_zero = run_script(
                BUG_CATCHER, "run",
                "--worktree", str(wt),
                "--lead-workspace", str(lead),
                "--branch", "feature/42-test",
                "--base-ref", "refs/sdd/review-base/42",
                "--expected-head-sha", sha,
                "--max-budget-usd", "0.0000004",
                "--claude-bin", str(stub),
            )
            self.assertEqual(res_zero.returncode, 6, res_zero.stdout + res_zero.stderr)
            self.assertFalse(called_flag.exists())
            self.assertEqual(json.loads(res_zero.stdout)["total_cost_usd"], 0.0)

            for raw, expected in (("0.0000375", "0.000037"), ("4.9999999", "4.999999")):
                res = run_script(
                    BUG_CATCHER, "run",
                    "--worktree", str(wt),
                    "--lead-workspace", str(lead),
                    "--branch", "feature/42-test",
                    "--base-ref", "refs/sdd/review-base/42",
                    "--expected-head-sha", sha,
                    "--max-budget-usd", raw,
                    "--claude-bin", str(stub),
                )
                self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            self.assertEqual(called_flag.read_text(encoding="utf-8").splitlines(), ["0.000037", "4.999999"])

    def test_git_worktree_identity_guard_and_module_subdir_case1(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_str:
            tmp = Path(tmp_str)
            _bare, lead, wt, sha = self._setup_repo_and_worktree(tmp)
            # Non-toplevel worktree subdir must fail pre-run integrity check.
            wt_sub = wt / "subpkg"
            wt_sub.mkdir()
            stub_fail = self._write_stub(tmp / "claude-never", "raise SystemExit(99)\n")
            res_sub = run_script(
                BUG_CATCHER, "run",
                "--worktree", str(wt_sub),
                "--lead-workspace", str(lead),
                "--branch", "feature/42-test",
                "--base-ref", "refs/sdd/review-base/42",
                "--expected-head-sha", sha,
                "--claude-bin", str(stub_fail),
            )
            self.assertEqual(res_sub.returncode, 3)
            self.assertEqual(json.loads(res_sub.stdout)["phase"], "pre_run")

            # Monorepo --lead-workspace subdir must still recognize lead root as Case 1.
            _git(lead, "checkout", "feature/42-test")
            lead_sub = lead / "packages" / "api"
            lead_sub.mkdir(parents=True)
            _git(lead, "worktree", "remove", "--force", str(wt))
            stub_dirty = self._write_stub(
                tmp / "claude-dirty",
                """
import json, sys
_ = sys.stdin.read()
with open("user_edit.txt", "w", encoding="utf-8") as fh:
    fh.write("keep user edit\\n")
print(json.dumps({
    "subtype": "success",
    "is_error": False,
    "total_cost_usd": 0.05,
    "structured_output": {"verdict": "CLEAN", "findings": []}
}))
""",
            )
            res_mod = run_script(
                BUG_CATCHER, "run",
                "--worktree", str(lead),
                "--lead-workspace", str(lead_sub),
                "--branch", "feature/42-test",
                "--base-ref", "refs/sdd/review-base/42",
                "--expected-head-sha", sha,
                "--claude-bin", str(stub_dirty),
            )
            self.assertEqual(res_mod.returncode, 3)
            out_mod = json.loads(res_mod.stdout)
            self.assertEqual(out_mod["status"], "integrity_error")
            self.assertEqual(out_mod["review_outcome"], "needs-human")
            self.assertTrue((lead / "user_edit.txt").exists())

    def test_unreaped_pids_fail_integrity_without_reset_or_clean(self) -> None:
        import importlib.util
        import io
        from unittest import mock

        spec = importlib.util.spec_from_file_location("sdd_bug_catcher", BUG_CATCHER)
        assert spec is not None and spec.loader is not None
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

        with tempfile.TemporaryDirectory() as tmp_str:
            tmp = Path(tmp_str)
            _bare, lead, wt, sha = self._setup_repo_and_worktree(tmp)
            stub = self._write_stub(
                tmp / "claude-stub",
                """
import json, sys
_ = sys.stdin.read()
with open("leftover.txt", "w", encoding="utf-8") as fh:
    fh.write("still owned by live child\\n")
print(json.dumps({
    "subtype": "success",
    "is_error": False,
    "total_cost_usd": 0.33,
    "structured_output": {"verdict": "CLEAN", "findings": []}
}))
""",
            )
            buf = io.StringIO()
            with (
                mock.patch.object(mod._ProcessTracker, "reap_all", return_value=[99999]),
                mock.patch("sys.stdout", buf),
            ):
                rc = mod.main([
                    "run",
                    "--worktree", str(wt),
                    "--lead-workspace", str(lead),
                    "--branch", "feature/42-test",
                    "--base-ref", "refs/sdd/review-base/42",
                    "--expected-head-sha", sha,
                    "--claude-bin", str(stub),
                ])
            self.assertEqual(rc, 3)
            out = json.loads(buf.getvalue())
            self.assertEqual(out["status"], "integrity_error")
            self.assertEqual(out["phase"], "post_run_reap")
            self.assertEqual(out["review_outcome"], "needs-human")
            self.assertEqual(out["unreaped_pids"], [99999])
            self.assertAlmostEqual(out["total_cost_usd"], 0.33)
            self.assertTrue((wt / "leftover.txt").exists())

    def test_darwin_proc_listallpids_not_truncated(self) -> None:
        if sys.platform != "darwin":
            self.skipTest("macOS Darwin only")
        import importlib.util

        spec = importlib.util.spec_from_file_location("sdd_bug_catcher", BUG_CATCHER)
        assert spec is not None and spec.loader is not None
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

        procs = mod._list_own_processes_darwin(os.getuid())
        self.assertIsNotNone(procs)
        assert procs is not None
        self.assertIn(os.getpid(), procs)
        self.assertIn(os.getppid(), procs)

    def test_commented_guarded_and_substituted_bash_denials(self) -> None:
        import importlib.util

        spec = importlib.util.spec_from_file_location("sdd_bug_catcher", BUG_CATCHER)
        assert spec is not None and spec.loader is not None
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

        expected_cmds = [
            "# Don't call live APIs\ngh pr checks --help",
            "if command -v gh >/dev/null; then gh pr checks --help; fi",
            "env GH_PAGER=cat gh pr checks --help",
            "command gh pr checks --help",
            "out=$(gh pr checks --help)",
            "out=`gh pr checks --help`",
            'out="$(gh pr checks --help)"',
            'echo "$(gh pr checks --help)"',
            'out="`gh pr checks --help`"',
            """out="$(echo 'a"b')" && gh pr checks --help""",
        ]
        denials = [{"tool_name": "Bash", "tool_input": {"command": c}} for c in expected_cmds]
        exp, unexp = mod.classify_permission_denials(denials)
        self.assertEqual(unexp, [])
        self.assertEqual(len(exp), len(expected_cmds))

    def test_primary_checkout_under_non_git_parent_not_cleaned(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_str:
            tmp = Path(tmp_str)
            parent = tmp / "workspace"
            parent.mkdir()
            bare = tmp / "origin.git"
            repo = parent / "repo"
            subprocess.run(["git", "init", "--bare", str(bare)], check=True, capture_output=True)
            _init_repo(repo)
            _git(repo, "checkout", "-b", "feature/42-test")
            (repo / "app.py").write_text("print('ok')\n", encoding="utf-8")
            _git(repo, "add", "app.py")
            _git(repo, "commit", "-m", "init")
            _git(repo, "remote", "add", "origin", str(bare))
            _git(repo, "push", "-u", "origin", "HEAD:refs/heads/feature/42-test")
            _git(repo, "fetch", "origin", "+refs/heads/feature/42-test:refs/sdd/review-base/42")
            sha = _git(repo, "rev-parse", "HEAD").stdout.strip()
            stub = self._write_stub(
                tmp / "claude-dirty",
                """
import json, sys
_ = sys.stdin.read()
with open("user_local.txt", "w", encoding="utf-8") as fh:
    fh.write("preserve me\\n")
print(json.dumps({
    "subtype": "success",
    "is_error": False,
    "total_cost_usd": 0.05,
    "structured_output": {"verdict": "CLEAN", "findings": []}
}))
""",
            )
            res = run_script(
                BUG_CATCHER, "run",
                "--worktree", str(repo),
                "--lead-workspace", str(parent),
                "--branch", "feature/42-test",
                "--base-ref", "refs/sdd/review-base/42",
                "--expected-head-sha", sha,
                "--claude-bin", str(stub),
            )
            self.assertEqual(res.returncode, 3, res.stdout + res.stderr)
            out = json.loads(res.stdout)
            self.assertEqual(out["status"], "integrity_error")
            self.assertEqual(out["phase"], "post_run")
            self.assertTrue((repo / "user_local.txt").exists())

    def test_dirty_worktree_with_sub_quantum_budget_returns_integrity_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_str:
            tmp = Path(tmp_str)
            _bare, lead, wt, sha = self._setup_repo_and_worktree(tmp)
            (wt / "dirty.txt").write_text("dirty\n", encoding="utf-8")
            res = run_script(
                BUG_CATCHER, "run",
                "--worktree", str(wt),
                "--lead-workspace", str(lead),
                "--branch", "feature/42-test",
                "--base-ref", "refs/sdd/review-base/42",
                "--expected-head-sha", sha,
                "--max-budget-usd", "0.0000004",
                "--claude-bin", str(tmp / "nonexistent"),
            )
            self.assertEqual(res.returncode, 3, res.stdout + res.stderr)
            self.assertEqual(json.loads(res.stdout)["status"], "integrity_error")

    def test_small_json_envelope_captured_when_pipe_holder_survives(self) -> None:
        import importlib.util
        import io
        from unittest import mock

        spec = importlib.util.spec_from_file_location("sdd_bug_catcher", BUG_CATCHER)
        assert spec is not None and spec.loader is not None
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

        with tempfile.TemporaryDirectory() as tmp_str:
            tmp = Path(tmp_str)
            _bare, lead, wt, sha = self._setup_repo_and_worktree(tmp)
            pid_file = tmp / "surviving_pipe.pid"
            stub = self._write_stub(
                tmp / "claude-pipe-survivor",
                f"""
import json, subprocess, sys
_ = sys.stdin.read()
child = subprocess.Popen(
    [sys.executable, "-c", "import time; time.sleep(60)"],
    start_new_session=True,
)
open({str(pid_file)!r}, "w", encoding="utf-8").write(str(child.pid))
print(json.dumps({{
    "subtype": "success",
    "is_error": False,
    "total_cost_usd": 0.44,
    "structured_output": {{"verdict": "CLEAN", "findings": []}}
}}), flush=True)
""",
            )
            buf = io.StringIO()
            t0 = time.monotonic()
            # Force reap_all to leave child alive so stdout pipe NEVER hits EOF.
            try:
                with (
                    mock.patch.object(mod._ProcessTracker, "reap_all", return_value=[99998]),
                    mock.patch("sys.stdout", buf),
                ):
                    rc = mod.main([
                        "run",
                        "--worktree", str(wt),
                        "--lead-workspace", str(lead),
                        "--branch", "feature/42-test",
                        "--base-ref", "refs/sdd/review-base/42",
                        "--expected-head-sha", sha,
                        "--timeout-minutes", "0.2",
                        "--claude-bin", str(stub),
                    ])
                elapsed = time.monotonic() - t0
                self.assertEqual(rc, 3)
                self.assertLess(elapsed, 6.0, f"pipe.close() deadlocked ({elapsed:.2f}s)")
                out = json.loads(buf.getvalue())
                self.assertEqual(out["phase"], "post_run_reap")
                # Proves <64 KiB JSON envelope was read via os.read() without waiting for EOF.
                self.assertAlmostEqual(out["total_cost_usd"], 0.44)
            finally:
                if pid_file.exists():
                    cpid = int(pid_file.read_text(encoding="utf-8").strip())
                    try:
                        os.kill(cpid, signal.SIGKILL)
                    except OSError:
                        pass

    def test_clean_exit_sends_zero_kill_signals(self) -> None:
        import importlib.util
        import io
        from unittest import mock

        spec = importlib.util.spec_from_file_location("sdd_bug_catcher", BUG_CATCHER)
        assert spec is not None and spec.loader is not None
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

        with tempfile.TemporaryDirectory() as tmp_str:
            tmp = Path(tmp_str)
            _bare, lead, wt, sha = self._setup_repo_and_worktree(tmp)
            stub = self._write_stub(
                tmp / "claude-clean",
                """
import json, sys
_ = sys.stdin.read()
print(json.dumps({
    "subtype": "success",
    "is_error": False,
    "total_cost_usd": 0.11,
    "structured_output": {"verdict": "CLEAN", "findings": []}
}))
""",
            )
            buf = io.StringIO()
            with (
                mock.patch("os.killpg") as mock_killpg,
                mock.patch("os.kill") as mock_kill,
                mock.patch("sys.stdout", buf),
            ):
                rc = mod.main([
                    "run",
                    "--worktree", str(wt),
                    "--lead-workspace", str(lead),
                    "--branch", "feature/42-test",
                    "--base-ref", "refs/sdd/review-base/42",
                    "--expected-head-sha", sha,
                    "--claude-bin", str(stub),
                ])
            self.assertEqual(rc, 0)
            self.assertEqual(json.loads(buf.getvalue())["status"], "ok")
            mock_killpg.assert_not_called()
            mock_kill.assert_not_called()

    def test_pre_exec_missing_focus_file_and_broken_shebang_exit_2_at_zero_cost(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_str:
            tmp = Path(tmp_str)
            _bare, lead, wt, sha = self._setup_repo_and_worktree(tmp)
            ok_stub = self._write_stub(tmp / "claude-ok", "raise SystemExit(99)\n")

            res_focus = run_script(
                BUG_CATCHER, "run",
                "--worktree", str(wt),
                "--lead-workspace", str(lead),
                "--branch", "feature/42-test",
                "--base-ref", "refs/sdd/review-base/42",
                "--expected-head-sha", sha,
                "--focus-file", str(tmp / "does-not-exist.txt"),
                "--max-budget-usd", "5.0",
                "--claude-bin", str(ok_stub),
            )
            self.assertEqual(res_focus.returncode, 2, res_focus.stdout + res_focus.stderr)
            out_focus = json.loads(res_focus.stdout)
            self.assertEqual(out_focus["status"], "runtime_error")
            self.assertEqual(out_focus["total_cost_usd"], 0.0)
            self.assertFalse(out_focus["cost_estimated_from_max_budget"])

            bad_shebang = tmp / "claude-broken"
            bad_shebang.write_text("#!/nonexistent/interpreter/for-test\n", encoding="utf-8")
            bad_shebang.chmod(0o755)
            res_exec = run_script(
                BUG_CATCHER, "run",
                "--worktree", str(wt),
                "--lead-workspace", str(lead),
                "--branch", "feature/42-test",
                "--base-ref", "refs/sdd/review-base/42",
                "--expected-head-sha", sha,
                "--max-budget-usd", "5.0",
                "--claude-bin", str(bad_shebang),
            )
            self.assertEqual(res_exec.returncode, 2, res_exec.stdout + res_exec.stderr)
            out_exec = json.loads(res_exec.stdout)
            self.assertEqual(out_exec["status"], "runtime_error")
            self.assertEqual(out_exec["total_cost_usd"], 0.0)
            self.assertFalse(out_exec["cost_estimated_from_max_budget"])

    def test_heredoc_commented_subst_backtick_procsub_and_redir_bash_denials(self) -> None:
        import importlib.util

        spec = importlib.util.spec_from_file_location("sdd_bug_catcher", BUG_CATCHER)
        assert spec is not None and spec.loader is not None
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

        expected_cmds = [
            "cat <<EOF > /tmp/msg\nDon't break\nEOF\ngit commit -F /tmp/msg",
            "out=$(echo ok # Don't break\n# 1)\n) && gh pr checks --help",
            'echo "`git commit -m \\"hi\\"`"',
            "diff -u <(gh pr checks --help) /tmp/expected",
            "(git stash) 2>&1",
        ]
        denials = [{"tool_name": "Bash", "tool_input": {"command": c}} for c in expected_cmds]
        exp, unexp = mod.classify_permission_denials(denials)
        self.assertEqual(unexp, [], f"unexpected denials: {unexp!r}")
        self.assertEqual(len(exp), len(expected_cmds))

    def test_fast_exit_start_new_session_tracks_setpgrp_child_when_root_getsid_none(self) -> None:
        import importlib.util
        from unittest import mock

        spec = importlib.util.spec_from_file_location("sdd_bug_catcher", BUG_CATCHER)
        assert spec is not None and spec.loader is not None
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

        with tempfile.TemporaryDirectory() as tmp_str:
            pid_file = Path(tmp_str) / "setpgrp_child.pid"
            child_code = (
                "import os, subprocess, sys; "
                "c = subprocess.Popen(['/bin/sleep', '30'], preexec_fn=os.setpgrp, "
                "stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL); "
                f"open({str(pid_file)!r}, 'w', encoding='utf-8').write(str(c.pid))"
            )
            proc = subprocess.Popen(
                [sys.executable, "-c", child_code],
                start_new_session=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            # Wait until child PID file is written and root has exited (macOS zombie state).
            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline and not pid_file.exists():
                time.sleep(0.02)
            self.assertTrue(pid_file.exists(), "stub failed to write child pid")
            child_pid = int(pid_file.read_text(encoding="utf-8").strip())
            real_get_sid = mod._get_sid

            def fake_get_sid(pid: int) -> int | None:
                if pid == proc.pid:
                    return None
                return real_get_sid(pid)

            try:
                with mock.patch.object(mod, "_get_sid", side_effect=fake_get_sid):
                    tracker = mod._ProcessTracker(proc, "run-r4-test", start_new_session=True)
                    self.assertEqual(tracker._root_sid, proc.pid)
                    self.assertIn(proc.pid, tracker.recorded_sids)
                    tracker.snapshot()
                    self.assertIn(child_pid, tracker.recorded_pids)
                    survivors = tracker.reap_all(proc)
                    self.assertEqual(survivors, [])
                deadline = time.monotonic() + 1.0
                while time.monotonic() < deadline and self._pid_alive(child_pid):
                    time.sleep(0.05)
                self.assertFalse(self._pid_alive(child_pid), f"setpgrp child {child_pid} survived reap")
            finally:
                try:
                    proc.wait(timeout=1.0)
                except (OSError, subprocess.TimeoutExpired):
                    pass
                if self._pid_alive(child_pid):
                    try:
                        os.kill(child_pid, signal.SIGKILL)
                    except OSError:
                        pass

    def test_resolve_claude_bin_canonicalizes_relative_path_and_path_entry(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_str:
            tmp = Path(tmp_str)
            _bare, lead, wt, _sha = self._setup_repo_and_worktree(tmp)
            # Commit a decoy executable inside the untrusted PR worktree at ./bin/claude.
            decoy_dir = wt / "bin"
            decoy_dir.mkdir()
            self._write_stub(decoy_dir / "claude", "raise SystemExit(99)\n")
            _git(wt, "add", "bin/claude")
            _git(wt, "commit", "-m", "add decoy claude")
            _git(wt, "push", "origin", "HEAD:refs/heads/feature/42-test")
            sha = _git(wt, "rev-parse", "HEAD").stdout.strip()

            # Real claude stub in caller cwd's ./bin/claude.
            caller = tmp / "caller"
            (caller / "bin").mkdir(parents=True)
            self._write_stub(
                caller / "bin" / "claude",
                """
import json, sys
_ = sys.stdin.read()
print(json.dumps({
    "subtype": "success",
    "is_error": False,
    "total_cost_usd": 0.01,
    "structured_output": {"verdict": "CLEAN", "findings": []}
}))
""",
            )

            # Case 1: relative --claude-bin ./bin/claude
            res_rel = run_script(
                BUG_CATCHER, "run",
                "--worktree", str(wt),
                "--lead-workspace", str(lead),
                "--branch", "feature/42-test",
                "--base-ref", "refs/sdd/review-base/42",
                "--expected-head-sha", sha,
                "--claude-bin", "./bin/claude",
                cwd=caller,
            )
            self.assertEqual(res_rel.returncode, 0, res_rel.stdout + res_rel.stderr)
            self.assertEqual(json.loads(res_rel.stdout)["verdict"], "CLEAN")

            # Case 2: relative PATH entry ./bin
            env = dict(os.environ)
            env["PATH"] = f"./bin:{env.get('PATH', '')}"
            res_path = subprocess.run(
                [
                    sys.executable, str(BUG_CATCHER), "run",
                    "--worktree", str(wt),
                    "--lead-workspace", str(lead),
                    "--branch", "feature/42-test",
                    "--base-ref", "refs/sdd/review-base/42",
                    "--expected-head-sha", sha,
                    "--claude-bin", "claude",
                ],
                cwd=str(caller),
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res_path.returncode, 0, res_path.stdout + res_path.stderr)
            self.assertEqual(json.loads(res_path.stdout)["verdict"], "CLEAN")

    def test_ansi_c_quotes_param_length_bare_wrappers_and_multiline_bash_denials(self) -> None:
        import importlib.util

        spec = importlib.util.spec_from_file_location("sdd_bug_catcher", BUG_CATCHER)
        assert spec is not None and spec.loader is not None
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

        expected_cmds = [
            "test ${#arr[@]} -gt 0 && git commit -m test",
            "out=$(echo ${#x}; gh pr checks --help)",
            "sed $'s/\\'//g' /tmp/a && gh pr checks --help",
            "cd /tmp && gh pr view 1",
            "GH_PAGER=cat gh pr view 1",
            "git status; git fetch origin",
            "git clean",
            "git tag",
            "git remote",
            "(git fetch 2>&1)",
            "cd /tmp/probe && git tag 2>/dev/null",
            "timeout 5 gh pr checks --help",
            "nice -n 10 nohup gh pr checks --help",
            "stdbuf -oL git fetch",
            "git\tcommit -m test",
            "git \\\n  commit -m test",
        ]
        unexpected_cmds = [
            "git worktree list",
            "git tagger",
            'echo ok && python3 -c "print(1)"',
        ]
        exp_in = [{"tool_name": "Bash", "tool_input": {"command": c}} for c in expected_cmds]
        exp, unexp = mod.classify_permission_denials(exp_in)
        self.assertEqual(unexp, [], f"expected denials flagged unexpected: {unexp!r}")
        self.assertEqual(len(exp), len(expected_cmds))

        unexp_in = [{"tool_name": "Bash", "tool_input": {"command": c}} for c in unexpected_cmds]
        exp2, unexp2 = mod.classify_permission_denials(unexp_in)
        self.assertEqual(exp2, [], f"unexpected commands flagged expected: {exp2!r}")
        self.assertEqual(len(unexp2), len(unexpected_cmds))

    def test_symbolic_head_wrong_branch_pre_run_and_drift_post_run(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_str:
            tmp = Path(tmp_str)
            _bare, lead, wt, sha = self._setup_repo_and_worktree(tmp)
            stub_never = self._write_stub(tmp / "claude-never", "raise SystemExit(99)\n")

            # Pre-run wrong branch at same SHA must fail pre_run without invoking stub.
            _git(wt, "checkout", "-b", "wrong-branch")
            res_wrong = run_script(
                BUG_CATCHER, "run",
                "--worktree", str(wt),
                "--lead-workspace", str(lead),
                "--branch", "feature/42-test",
                "--base-ref", "refs/sdd/review-base/42",
                "--expected-head-sha", sha,
                "--claude-bin", str(stub_never),
            )
            self.assertEqual(res_wrong.returncode, 3, res_wrong.stdout + res_wrong.stderr)
            out_wrong = json.loads(res_wrong.stdout)
            self.assertEqual(out_wrong["status"], "integrity_error")
            self.assertEqual(out_wrong["phase"], "pre_run")
            self.assertEqual(out_wrong["pre_symbolic_head"], "refs/heads/wrong-branch")

            # Pre-run detached HEAD at same SHA must succeed.
            stub_ok = self._write_stub(
                tmp / "claude-ok",
                """
import json, sys
_ = sys.stdin.read()
print(json.dumps({
    "subtype": "success",
    "is_error": False,
    "total_cost_usd": 0.02,
    "structured_output": {"verdict": "CLEAN", "findings": []}
}))
""",
            )
            _git(wt, "checkout", "--detach", sha)
            res_det = run_script(
                BUG_CATCHER, "run",
                "--worktree", str(wt),
                "--lead-workspace", str(lead),
                "--branch", "feature/42-test",
                "--base-ref", "refs/sdd/review-base/42",
                "--expected-head-sha", sha,
                "--claude-bin", str(stub_ok),
            )
            self.assertEqual(res_det.returncode, 0, res_det.stdout + res_det.stderr)
            self.assertEqual(json.loads(res_det.stdout)["status"], "ok")

            # Post-run branch switch at same SHA must fail post_run non-destructively.
            _git(wt, "checkout", "feature/42-test")
            stub_drift = self._write_stub(
                tmp / "claude-drift",
                """
import json, subprocess, sys
_ = sys.stdin.read()
subprocess.run(["git", "checkout", "-b", "rogue-branch"], check=True, capture_output=True)
print(json.dumps({
    "subtype": "success",
    "is_error": False,
    "total_cost_usd": 0.15,
    "structured_output": {"verdict": "CLEAN", "findings": []}
}))
""",
            )
            res_drift = run_script(
                BUG_CATCHER, "run",
                "--worktree", str(wt),
                "--lead-workspace", str(lead),
                "--branch", "feature/42-test",
                "--base-ref", "refs/sdd/review-base/42",
                "--expected-head-sha", sha,
                "--claude-bin", str(stub_drift),
            )
            self.assertEqual(res_drift.returncode, 3, res_drift.stdout + res_drift.stderr)
            out_drift = json.loads(res_drift.stdout)
            self.assertEqual(out_drift["status"], "integrity_error")
            self.assertEqual(out_drift["phase"], "post_run")
            self.assertEqual(out_drift["review_outcome"], "needs-human")
            self.assertEqual(out_drift["pre_symbolic_head"], "refs/heads/feature/42-test")
            self.assertEqual(out_drift["post_symbolic_head"], "refs/heads/rogue-branch")
            self.assertAlmostEqual(out_drift["total_cost_usd"], 0.15)
            # Must leave rogue-branch untouched (no checkout/reset).
            sym_after = _git(wt, "symbolic-ref", "-q", "HEAD").stdout.strip()
            self.assertEqual(sym_after, "refs/heads/rogue-branch")

    def test_wrapper_sigterm_and_sighup_reap_claude_and_detached_child(self) -> None:
        sigs = [signal.SIGTERM]
        if hasattr(signal, "SIGHUP"):
            sigs.append(signal.SIGHUP)
        for sig in sigs:
            with self.subTest(signal=sig.name), tempfile.TemporaryDirectory() as tmp_str:
                tmp = Path(tmp_str)
                _bare, lead, wt, sha = self._setup_repo_and_worktree(tmp)
                pid_file = tmp / "pids.json"
                stub = self._write_stub(
                    tmp / "claude-stub",
                    f"""
import json, os, subprocess, sys, time
_ = sys.stdin.read()
child = subprocess.Popen(
    [sys.executable, "-c", "import time; time.sleep(60)"],
    start_new_session=True,
    stdout=subprocess.DEVNULL,
    stderr=subprocess.DEVNULL,
)
with open({str(pid_file)!r}, "w", encoding="utf-8") as fh:
    json.dump({{"stub_pid": os.getpid(), "child_pid": child.pid}}, fh)
time.sleep(60)
""",
                )
                wrapper = subprocess.Popen(
                    [
                        sys.executable,
                        str(BUG_CATCHER),
                        "run",
                        "--worktree", str(wt),
                        "--lead-workspace", str(lead),
                        "--branch", "feature/42-test",
                        "--base-ref", "refs/sdd/review-base/42",
                        "--expected-head-sha", sha,
                        "--timeout-minutes", "1.0",
                        "--claude-bin", str(stub),
                    ],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                )
                stub_pid = None
                child_pid = None
                try:
                    deadline = time.monotonic() + 5.0
                    while time.monotonic() < deadline and not pid_file.exists():
                        self.assertIsNone(wrapper.poll(), "wrapper exited before stub wrote pids")
                        time.sleep(0.05)
                    self.assertTrue(pid_file.exists(), "stub failed to write pids.json")
                    pids = json.loads(pid_file.read_text(encoding="utf-8"))
                    stub_pid = int(pids["stub_pid"])
                    child_pid = int(pids["child_pid"])
                    # Let the tracker snapshot observe the spawned child briefly.
                    time.sleep(0.15)
                    wrapper.send_signal(sig)
                    stdout, stderr = wrapper.communicate(timeout=8.0)
                    self.assertEqual(
                        wrapper.returncode,
                        128 + sig.value,
                        f"{sig.name}: rc={wrapper.returncode} stdout={stdout} stderr={stderr}",
                    )
                    out = json.loads(stdout)
                    self.assertEqual(out["status"], "runtime_error")
                    self.assertEqual(out["terminated_by_signal"], sig.value)
                    deadline = time.monotonic() + 1.0
                    while time.monotonic() < deadline and (
                        self._pid_alive(stub_pid) or self._pid_alive(child_pid)
                    ):
                        time.sleep(0.05)
                    self.assertFalse(self._pid_alive(stub_pid), f"stub {stub_pid} survived {sig.name}")
                    self.assertFalse(self._pid_alive(child_pid), f"child {child_pid} survived {sig.name}")
                finally:
                    if wrapper.poll() is None:
                        wrapper.kill()
                        wrapper.wait(timeout=2.0)
                    for p in (stub_pid, child_pid):
                        if p is not None and self._pid_alive(p):
                            try:
                                os.kill(p, signal.SIGKILL)
                            except OSError:
                                pass

    def test_post_run_rogue_tag_via_git_dash_c_fails_integrity_non_destructively(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_str:
            tmp = Path(tmp_str)
            _bare, lead, wt, sha = self._setup_repo_and_worktree(tmp)
            stub = self._write_stub(
                tmp / "claude-tag",
                """
import json, subprocess, sys
_ = sys.stdin.read()
subprocess.run(["git", "-C", ".", "tag", "zz-probe"], check=True, capture_output=True)
print(json.dumps({
    "subtype": "success",
    "is_error": False,
    "total_cost_usd": 0.21,
    "structured_output": {"verdict": "CLEAN", "findings": []}
}))
""",
            )
            res = run_script(
                BUG_CATCHER, "run",
                "--worktree", str(wt),
                "--lead-workspace", str(lead),
                "--branch", "feature/42-test",
                "--base-ref", "refs/sdd/review-base/42",
                "--expected-head-sha", sha,
                "--claude-bin", str(stub),
            )
            self.assertEqual(res.returncode, 3, res.stdout + res.stderr)
            out = json.loads(res.stdout)
            self.assertEqual(out["status"], "integrity_error")
            self.assertEqual(out["phase"], "post_run")
            self.assertEqual(out["review_outcome"], "needs-human")
            self.assertIn("refs/tags/zz-probe", out["ref_drift"]["added"])
            self.assertAlmostEqual(out["total_cost_usd"], 0.21)
            # Non-destructive: tag must remain untouched.
            tags = _git(wt, "tag", "-l", "zz-probe").stdout.splitlines()
            self.assertEqual(tags, ["zz-probe"])

    def test_missing_base_ref_fails_pre_run_at_zero_cost(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_str:
            tmp = Path(tmp_str)
            _bare, lead, wt, sha = self._setup_repo_and_worktree(tmp)
            stub_never = self._write_stub(tmp / "claude-never", "raise SystemExit(99)\n")
            res = run_script(
                BUG_CATCHER, "run",
                "--worktree", str(wt),
                "--lead-workspace", str(lead),
                "--branch", "feature/42-test",
                "--base-ref", "refs/sdd/review-base/does-not-exist",
                "--expected-head-sha", sha,
                "--claude-bin", str(stub_never),
            )
            self.assertEqual(res.returncode, 3, res.stdout + res.stderr)
            out = json.loads(res.stdout)
            self.assertEqual(out["status"], "integrity_error")
            self.assertEqual(out["phase"], "pre_run")
            self.assertEqual(out["review_outcome"], "needs-human")
            self.assertEqual(out["total_cost_usd"], 0.0)
            self.assertEqual(out["base_ref"], "refs/sdd/review-base/does-not-exist")


if __name__ == "__main__":
    unittest.main()
