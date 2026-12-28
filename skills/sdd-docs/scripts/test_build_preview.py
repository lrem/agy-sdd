#!/usr/bin/env python3
"""Unit tests for skills/sdd-docs/scripts/build_preview.py.

Governing: ADR-0004, ADR-0023, ADR-0038, SPEC-0004, SPEC-0018
"""

from __future__ import annotations

import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parents[2]
GRAPH_SCRIPT = REPO_ROOT / "skills" / "sdd-graph" / "lib" / "graph.py"
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import build_preview  # noqa: E402


class BuildPreviewTests(unittest.TestCase):
    def test_repo_edges_match_graph_impact_for_adr_0024(self) -> None:
        data = build_preview.build_preview_data(REPO_ROOT)
        self.assertEqual(data["schema_version"], "1")
        self.assertGreater(data["counts"]["edges"], 0)  # type: ignore[index]

        # Compare direct downstream neighbors of ADR-0024 against `graph.py impact ADR-0024 --json`.
        impact_proc = subprocess.run(
            [sys.executable, str(GRAPH_SCRIPT), "impact", "ADR-0024", "--root", str(REPO_ROOT), "--json"],
            capture_output=True,
            text=True,
            check=True,
        )
        impact_payload = json.loads(impact_proc.stdout)
        expected_ids = {item["id"] for item in impact_payload["results"]}
        self.assertTrue(expected_ids)

        preview_edges = data["edges"]  # type: ignore[assignment]
        adj: dict[str, set[str]] = {}
        for edge in preview_edges:
            if edge["type"] == "related":
                continue
            adj.setdefault(edge["source"], set()).add(edge["target"])
        # Ensure ADR-0024's exported edges connect into the same graph neighborhood reported by impact.
        self.assertTrue(adj.get("ADR-0024", set()) & expected_ids)

    def test_paths_are_repo_relative_only(self) -> None:
        data = build_preview.build_preview_data(REPO_ROOT)
        for node in data["nodes"]:  # type: ignore[assignment]
            p = str(node["path"])
            self.assertFalse(p.startswith("/"), f"absolute path leaked: {p}")
            self.assertNotIn("/Users/", p)
            for cf in node["code_files"]:
                self.assertFalse(str(cf).startswith("/"), f"absolute code path leaked: {cf}")

    def test_html_csp_theming_escaping_and_compact(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            adr = root / "docs/adrs/ADR-0001-xss.md"
            adr.parent.mkdir(parents=True)
            adr.write_text(
                "---\nstatus: accepted\n---\n# ADR-0001: Title </script><script>alert(1)</script>\n\n"
                "## Context and Problem Statement\nWe need safe JSON escaping for embedded HTML previews.\n\n"
                "## Decision Outcome\nChosen option: escape all HTML-significant characters.\n",
                encoding="utf-8",
            )
            full_data = build_preview.build_preview_data(root, compact=False)
            compact_data = build_preview.build_preview_data(root, compact=True)
            self.assertTrue(full_data["nodes"][0]["summary"])  # type: ignore[index]
            self.assertEqual(compact_data["nodes"][0]["summary"], "")  # type: ignore[index]

            html = build_preview.render_html(full_data)
            # Only the allowlisted gstatic Tailwind script may be loaded externally.
            ext_srcs = re.findall(r"""<(?:script|link)\b[^>]*\b(?:src|href)=["'](https?://[^"']+)["']""", html, re.I)
            self.assertEqual(ext_srcs, [build_preview.ALLOWLISTED_TAILWIND_URL])
            self.assertNotIn(":root", html)
            self.assertNotIn("</script><script>alert(1)</script>", html)
            self.assertIn("docs/adrs/ADR-0001-xss.md", html)
            self.assertIn("<!-- sdd-preview:generated -->", html)
            self.assertIn('<path d="${d}" fill="none"', html)
            self.assertNotIn("<line x1=", html)

    def test_third_party_submodule_does_not_empty_preview(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".gitmodules").write_text(
                '[submodule "third_party/lib"]\n\tpath = third_party/lib\n\turl = https://example.com/lib.git\n',
                encoding="utf-8",
            )
            (root / "third_party/lib").mkdir(parents=True)
            (root / "third_party/lib/README.md").write_text("# Lib\n", encoding="utf-8")
            (root / "third_party/lib/helper.py").write_text("def helper(): return 1\n", encoding="utf-8")
            (root / "src").mkdir(parents=True)
            (root / "src/app.py").write_text("def app(): return 2\n", encoding="utf-8")
            (root / "docs/adrs").mkdir(parents=True)
            (root / "docs/adrs/ADR-0001-one.md").write_text(
                "---\nstatus: accepted\n---\n# ADR-0001: One\n", encoding="utf-8"
            )
            (root / "docs/adrs/ADR-0002-two.md").write_text(
                "---\nstatus: accepted\nrelated: [ADR-0001]\n---\n# ADR-0002: Two\n", encoding="utf-8"
            )
            for mod_filter in (None, "root"):
                data = build_preview.build_preview_data(root, module_filter=mod_filter)
                self.assertEqual(data["counts"]["adrs"], 2)  # type: ignore[index]
                self.assertGreater(data["counts"]["edges"], 0)  # type: ignore[index]
                code_orphans = data["orphans"]["code_files_without_governing"]  # type: ignore[index]
                self.assertIn("src/app.py", code_orphans)
                self.assertNotIn("third_party/lib/helper.py", code_orphans)

    def test_cli_html_json_output_and_bad_root(self) -> None:
        script = SCRIPT_DIR / "build_preview.py"
        with tempfile.TemporaryDirectory() as tmp:
            out_html = Path(tmp) / "preview.html"
            proc_html = subprocess.run(
                [sys.executable, str(script), "--root", str(REPO_ROOT), "--output", str(out_html)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc_html.returncode, 0, proc_html.stderr)
            self.assertTrue(out_html.is_file())
            self.assertIn("sdd-data", out_html.read_text(encoding="utf-8"))

            proc_json = subprocess.run(
                [sys.executable, str(script), "--root", str(REPO_ROOT), "--format", "json", "--compact"],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc_json.returncode, 0, proc_json.stderr)
            payload = json.loads(proc_json.stdout)
            self.assertEqual(payload["schema_version"], "1")
            self.assertGreater(len(payload["edges"]), 0)

            proc_bad = subprocess.run(
                [sys.executable, str(script), "--root", str(Path(tmp) / "missing")],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc_bad.returncode, 2)


if __name__ == "__main__":
    unittest.main()
