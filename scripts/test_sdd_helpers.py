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


if __name__ == "__main__":
    unittest.main()
