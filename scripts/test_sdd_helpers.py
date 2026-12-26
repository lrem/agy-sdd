#!/usr/bin/env python3
# Governing: ADR-0017, ADR-0025, ADR-0026, ADR-0028, ADR-0030, ADR-0038, SPEC-0015, SPEC-0019, SPEC-0020
"""Unit tests for bundled stdlib helper scripts under scripts/."""

from __future__ import annotations

import datetime
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent
CONFLICTS = SCRIPTS_DIR / "sdd-check-conflicts.py"
SYNC = SCRIPTS_DIR / "sdd-tracker-sync.py"
TELEMETRY = SCRIPTS_DIR / "sdd-telemetry.py"
STASH_GUARD = SCRIPTS_DIR / "sdd-stash-guard.py"


def run_script(script: Path, *args: str, stdin_text: str | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(script), *args],
        input=stdin_text,
        capture_output=True,
        text=True,
        check=False,
    )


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

            history = Path(tmp) / ".sdd" / "loop" / "work.history.jsonl"
            val = run_script(TELEMETRY, "validate", str(history))
            self.assertEqual(val.returncode, 0, val.stderr)

    def test_rejects_stale_autofix_keys_and_bad_chain_combinations(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            stale = {
                "timestamp": "2026-12-26T20:00:00Z",
                "skill": "work",
                "chain_invoked": True,
                "review_outcome": "approve",
                "autofix_pr_invoked": True,
            }
            res1 = run_script(
                TELEMETRY, "append", "--skill", "work", "--root", tmp,
                "--record-json", json.dumps(stale),
            )
            self.assertEqual(res1.returncode, 1)
            self.assertIn("autofix_pr_invoked", res1.stderr)

            errored_with_status = {
                "timestamp": "2026-12-26T20:00:00Z",
                "skill": "work",
                "chain_invoked": True,
                "review_outcome": "errored",
                "respond_invoked": False,
                "respond_invocation_status": "skipped",
            }
            res2 = run_script(
                TELEMETRY, "append", "--skill", "work", "--root", tmp,
                "--record-json", json.dumps(errored_with_status),
            )
            self.assertEqual(res2.returncode, 1)
            self.assertIn("respond_invocation_status", res2.stderr)

            no_chain_with_outcome = {
                "timestamp": "2026-12-26T20:00:00Z",
                "skill": "work",
                "chain_invoked": False,
                "review_outcome": "approve",
            }
            res3 = run_script(
                TELEMETRY, "append", "--skill", "work", "--root", tmp,
                "--record-json", json.dumps(no_chain_with_outcome),
            )
            self.assertEqual(res3.returncode, 1)
            self.assertIn("review_outcome", res3.stderr)


class TestStashGuard(unittest.TestCase):
    def test_blocks_bare_stash_untagged_push_and_pop(self) -> None:
        for cmd in (
            "git stash",
            "git -C /tmp/wt stash",
            "git stash push -u",
            "git status && git stash pop",
        ):
            res = run_script(STASH_GUARD, "--assume-worktree", "--command", cmd)
            self.assertEqual(res.returncode, 2, f"expected block for {cmd!r}")

    def test_allows_tagged_push_apply_list_and_non_stash(self) -> None:
        for cmd in (
            'git stash push -u -m "sdd-18-wip"',
            "git stash apply stash@{0}",
            "git stash list",
            "git commit -m 'WIP #18'",
            "echo 'git stash pop'",
        ):
            res = run_script(STASH_GUARD, "--assume-worktree", "--command", cmd)
            self.assertEqual(res.returncode, 0, f"expected allow for {cmd!r}: {res.stderr}")

    def test_accepts_pretooluse_json_on_stdin(self) -> None:
        payload = json.dumps({"tool_input": {"CommandLine": "git stash pop"}})
        res = run_script(STASH_GUARD, "--assume-worktree", stdin_text=payload)
        self.assertEqual(res.returncode, 2)


if __name__ == "__main__":
    unittest.main()
