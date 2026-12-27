#!/usr/bin/env python3
# Governing: ADR-0033 (cgg call graph integration), ADR-0038 (Antigravity-Native Port), SPEC-0034 REQ "Call Graph Generation Uses cgg With Filtering", SPEC-0034 REQ "Error Messages and Logs Must Be Clear", SPEC-0034 REQ "Graceful Degradation"
"""Unit tests for scripts/sdd-cgg.py."""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent / "sdd-cgg.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("sdd_cgg", SCRIPT)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


sdd_cgg = _load_module()


def _make_fake_cgg(directory: Path, body: str) -> Path:
    path = directory / "fake-cgg"
    preamble = """\
import argparse as _ap
import sys as _sys
_parser = _ap.ArgumentParser(prog="cgg")
_parser.add_argument("target")
_parser.add_argument("-t", "--type", dest="output_type", required=True)
_parser.add_argument("--filter", dest="filter_regex", default=None)
_ns = _parser.parse_args()
if _ns.output_type != "mermaid":
    print(f"error: unexpected output type {_ns.output_type!r}", file=_sys.stderr)
    raise SystemExit(2)
"""
    content = f"#!{sys.executable}\n" + preamble + textwrap.dedent(body)
    path.write_text(content, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


def _run_cli(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        capture_output=True,
        text=True,
        check=False,
    )


class TestSddCgg(unittest.TestCase):
    def test_unavailable_cgg(self) -> None:
        proc = _run_cli(".", "--cgg-bin", "/nonexistent/cgg-binary", "--format", "json")
        self.assertEqual(proc.returncode, 0)
        data = json.loads(proc.stdout)
        self.assertEqual(data["status"], "unavailable")
        self.assertIsNone(data["exit_code"])
        self.assertIsNone(data["mermaid"])
        self.assertIn("cargo install cgg", data["error"])
        self.assertIn("https://github.com/NeuralNotwerk/cgg", data["error"])

    def test_timeout_without_gnu_timeout(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fake = _make_fake_cgg(
                Path(tmp),
                """
                import time
                time.sleep(5)
                """,
            )
            env = dict(os.environ)
            env["PATH"] = "/usr/bin:/bin"
            start = time.monotonic()
            proc = subprocess.run(
                [sys.executable, str(SCRIPT), tmp, "--cgg-bin", str(fake), "--timeout", "0.2"],
                capture_output=True,
                text=True,
                env=env,
                check=False,
            )
            elapsed = time.monotonic() - start
            self.assertEqual(proc.returncode, 0)
            self.assertLess(elapsed, 2.0)
            data = json.loads(proc.stdout)
            self.assertEqual(data["status"], "timeout")
            self.assertEqual(data["exit_code"], 124)
            self.assertIn("timed out (0.2s)", data["error"])
            self.assertIn("Try: cgg ", data["error"])
            self.assertNotIn("/cgg", data["error"])

    def test_mermaid_format_timeout_exit_124(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fake = _make_fake_cgg(
                Path(tmp),
                """
                import time
                time.sleep(5)
                """,
            )
            proc = _run_cli(
                tmp, "--cgg-bin", str(fake), "--timeout", "0.2", "--format", "mermaid"
            )
            self.assertEqual(proc.returncode, 124)
            self.assertIn("timed out", proc.stderr)

    def test_nonzero_exit_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fake = _make_fake_cgg(
                Path(tmp),
                """
                import sys
                print("parse error in foo.go", file=sys.stderr)
                raise SystemExit(1)
                """,
            )
            proc = _run_cli(tmp, "--cgg-bin", str(fake), "--format", "json")
            self.assertEqual(proc.returncode, 0)
            data = json.loads(proc.stdout)
            self.assertEqual(data["status"], "error")
            self.assertEqual(data["exit_code"], 1)
            self.assertIn("Call graph generation failed: parse error in foo.go", data["error"])

            proc_m = _run_cli(tmp, "--cgg-bin", str(fake), "--format", "mermaid")
            self.assertEqual(proc_m.returncode, 1)

    def test_partial_unsupported_language_warning(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fake = _make_fake_cgg(
                Path(tmp),
                """
                import sys
                print("warning: unsupported language for prisma/schema.prisma", file=sys.stderr)
                print("graph LR")
                print("    b[handler]")
                print("    a[entry]")
                print("    a --> b")
                """,
            )
            proc = _run_cli(tmp, "--cgg-bin", str(fake), "--filter", "handler", "--format", "json")
            self.assertEqual(proc.returncode, 0)
            data = json.loads(proc.stdout)
            self.assertEqual(data["status"], "ok")
            self.assertEqual(data["skipped_files"], ["prisma/schema.prisma"])
            self.assertEqual(
                data["warnings"],
                [
                    "Call graph generation skipped for prisma/schema.prisma "
                    "(language not supported by cgg). Showing other results."
                ],
            )
            self.assertEqual(data["node_count"], 2)
            self.assertTrue(data["mermaid"].startswith("graph TD\n"))

    def test_all_files_skipped_unsupported_language(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fake = _make_fake_cgg(
                Path(tmp),
                """
                import sys
                print("warning: unsupported language for db/schema.prisma", file=sys.stderr)
                print("graph TD")
                """,
            )
            proc = _run_cli(tmp, "--cgg-bin", str(fake), "--format", "json")
            self.assertEqual(proc.returncode, 0)
            data = json.loads(proc.stdout)
            self.assertEqual(data["status"], "all_skipped")
            self.assertIsNone(data["mermaid"])
            self.assertEqual(data["skipped_files"], ["db/schema.prisma"])
            self.assertEqual(len(data["warnings"]), 1)

    def test_empty_match_output(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fake = _make_fake_cgg(
                Path(tmp),
                """
                print("graph TD")
                """,
            )
            proc = _run_cli(tmp, "--cgg-bin", str(fake), "--filter", "nomatch", "--format", "json")
            self.assertEqual(proc.returncode, 0)
            data = json.loads(proc.stdout)
            self.assertEqual(data["status"], "empty")
            self.assertIn("No call graph nodes matched the filter", data["error"])

    def test_unfiltered_omits_filter_arg(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fake = _make_fake_cgg(
                Path(tmp),
                """
                import sys
                assert "--filter" not in sys.argv, sys.argv
                print("graph RL")
                print("    entry[entry]")
                """,
            )
            proc = _run_cli(
                tmp, "--cgg-bin", str(fake), "--filter", "ignored", "--unfiltered", "--format", "mermaid"
            )
            self.assertEqual(proc.returncode, 0)
            self.assertIn("graph TD", proc.stdout)
            self.assertIn(sdd_cgg.LEGEND_FOOTER, proc.stdout)

    def test_normalize_strips_hash_prefixes_sorts_and_removes_dangling(self) -> None:
        raw = textwrap.dedent(
            """
            graph LR
                0x7f1a2b_validateToken[validateToken]
                abc12345_parse[parse]
                dead1234_parse[parse2]
                auth_service[auth_service]
                0x7f1a2b_validateToken --> abc12345_parse
                auth_service --> 0x7f1a2b_validateToken
                auth_service --> missing_node
            """
        )
        mermaid, kept, omitted = sdd_cgg.normalize_mermaid(raw, max_nodes=20)
        assert mermaid is not None
        self.assertEqual(kept, 4)
        self.assertEqual(omitted, 0)
        lines = mermaid.splitlines()
        self.assertEqual(lines[0], "graph TD")
        self.assertEqual(
            lines[1:5],
            [
                "    auth_service[auth_service]",
                "    parse[parse]",
                "    parse_2[parse2]",
                "    validateToken[validateToken]",
            ],
        )
        self.assertIn("    auth_service --> validateToken", lines)
        self.assertIn("    validateToken --> parse", lines)
        self.assertNotIn("missing_node", mermaid)
        self.assertNotIn("0x7f1a2b_", mermaid)
        self.assertEqual(lines[-1], sdd_cgg.LEGEND_FOOTER)

    def test_normalize_20_node_connectivity_cap(self) -> None:
        node_lines = [f"    n{i:02d}[n{i:02d}]" for i in range(25)]
        # Make n00..n19 highly connected; leave n20..n24 isolated.
        edge_lines = [f"    n{i:02d} --> n{(i + 1) % 20:02d}" for i in range(20)]
        raw = "\n".join(["graph LR", *node_lines, *edge_lines])
        mermaid, kept, omitted = sdd_cgg.normalize_mermaid(raw, max_nodes=20)
        assert mermaid is not None
        self.assertEqual(kept, 20)
        self.assertEqual(omitted, 5)
        self.assertIn("n00[n00]", mermaid)
        self.assertNotIn("n24[n24]", mermaid)
        self.assertIn(
            "%% Showing top 20 nodes by connectivity; 5 nodes omitted. Use cgg with --filter to refine.",
            mermaid,
        )
        self.assertNotIn("/cgg", mermaid)
        self.assertTrue(mermaid.endswith(sdd_cgg.LEGEND_FOOTER))

    def test_empty_placeholder_node_reported_as_empty(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fake = _make_fake_cgg(
                Path(tmp),
                """
                print('graph TD')
                print('    Empty["no callables"]')
                """,
            )
            proc = _run_cli(tmp, "--cgg-bin", str(fake), "--filter", "nomatch", "--format", "json")
            self.assertEqual(proc.returncode, 0)
            data = json.loads(proc.stdout)
            self.assertEqual(data["status"], "empty")
            self.assertIsNone(data["mermaid"])
            self.assertEqual(data["node_count"], 0)
            self.assertIn("No call graph nodes matched the filter", data["error"])

    def test_fake_cgg_rejects_format_flag(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fake = _make_fake_cgg(Path(tmp), 'print("graph TD")')
            proc = subprocess.run(
                [str(fake), tmp, "-t", "mermaid", "--format", "mermaid"],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 2)
            self.assertIn("unrecognized arguments: --format", proc.stderr)

    @unittest.skipUnless(shutil.which("cgg"), "cgg not installed")
    def test_real_cgg_smoke(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sample = Path(tmp) / "sample.py"
            sample.write_text(
                "def helper():\n    return 1\n\ndef main():\n    return helper()\n",
                encoding="utf-8",
            )
            proc_hit = _run_cli(tmp, "--filter", "main", "--format", "json")
            self.assertEqual(proc_hit.returncode, 0)
            hit = json.loads(proc_hit.stdout)
            self.assertEqual(hit["status"], "ok")
            self.assertTrue(hit["mermaid"])

            proc_miss = _run_cli(
                tmp, "--filter", "__definitely_no_such_symbol_xyz__", "--format", "json"
            )
            self.assertEqual(proc_miss.returncode, 0)
            miss = json.loads(proc_miss.stdout)
            self.assertEqual(miss["status"], "empty")
            self.assertIsNone(miss["mermaid"])

    def test_invalid_timeout_returns_2(self) -> None:
        proc = _run_cli(".", "--timeout", "0")
        self.assertEqual(proc.returncode, 2)
        proc_nan = _run_cli(".", "--timeout", "nan")
        self.assertEqual(proc_nan.returncode, 2)

    def test_dangling_hash_prefixed_edge_is_dropped(self) -> None:
        raw = textwrap.dedent(
            """
            graph TD
                foo[foo]
                bar[bar]
                abc12345_foo --> bar
                foo --> bar
            """
        )
        mermaid, kept, omitted = sdd_cgg.normalize_mermaid(raw)
        assert mermaid is not None
        self.assertEqual(kept, 2)
        self.assertEqual(omitted, 0)
        self.assertEqual(mermaid.count("foo --> bar"), 1)
        # Ensure undeclared hash-prefixed node does NOT attach when foo is absent.
        raw_absent = textwrap.dedent(
            """
            graph TD
                foo[foo]
                bar[bar]
                abc12345_foo --> bar
            """
        )
        mermaid2, _, _ = sdd_cgg.normalize_mermaid(raw_absent)
        assert mermaid2 is not None
        self.assertNotIn("-->", mermaid2)

    def test_inline_node_declarations_on_edge_lines(self) -> None:
        raw = textwrap.dedent(
            """
            graph LR
                a[alpha] -- call-site --> b[beta]
                b -. async .-> c([gamma])
                ghost --> a
            """
        )
        mermaid, kept, omitted = sdd_cgg.normalize_mermaid(raw)
        assert mermaid is not None
        self.assertEqual(kept, 3)
        self.assertEqual(omitted, 0)
        self.assertIn("    a[alpha]", mermaid)
        self.assertIn("    b[beta]", mermaid)
        self.assertIn("    c([gamma])", mermaid)
        self.assertIn("    a -- call-site --> b", mermaid)
        self.assertIn("    b -. async .-> c", mermaid)
        self.assertNotIn("ghost", mermaid)


if __name__ == "__main__":
    unittest.main()
