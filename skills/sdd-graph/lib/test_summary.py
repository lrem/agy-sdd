#!/usr/bin/env python3
# Governing: ADR-0002, ADR-0016, ADR-0027, ADR-0036, ADR-0038, SPEC-0002, SPEC-0003
"""Unit tests for skills/sdd-graph/lib/summary.py.

Run with `make test-graph` or:

    python3 -m unittest discover -s skills/sdd-graph/lib -p 'test_*.py'
"""

from __future__ import annotations

import json
import tempfile
import time
import unittest
from pathlib import Path

import summary

REPO_ROOT = Path(__file__).resolve().parents[3]


def _write(root: Path, rel: str, text: str) -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


class TestStatusExtraction(unittest.TestCase):
    def test_yaml_frontmatter_status(self) -> None:
        text = "---\nstatus: Accepted\ndate: 2026-01-10\n---\n\n# ADR-0001: Title\n"
        fm = summary.graph.parse_frontmatter(text)
        status, fmt, dual, note, date = summary.extract_status_metadata(text, fm)
        self.assertEqual(status, "accepted")
        self.assertEqual(fmt, "yaml-frontmatter")
        self.assertFalse(dual)
        self.assertIsNone(note)
        self.assertEqual(date, "2026-01-10")

    def test_inline_bullets_and_refinement_stripping(self) -> None:
        cases = [
            (
                "# ADR-0002: Test\n\n- **Status:** accepted (refined by ADR-0010, 2026-05-03)\n- **Date:** 2026-02-01\n",
                "accepted",
                "(refined by ADR-0010, 2026-05-03)",
                "2026-02-01",
            ),
            (
                "# ADR-0003: Test\n\n* Status: proposed (needs review)\n",
                "proposed",
                "(needs review)",
                None,
            ),
            (
                "# ADR-0004: Test\n\n+ **Status**: deprecated\n+ Date: 2026-03-04\n",
                "deprecated",
                None,
                "2026-03-04",
            ),
        ]
        for text, expected_status, expected_note, expected_date in cases:
            fm = summary.graph.parse_frontmatter(text)
            status, fmt, dual, note, date = summary.extract_status_metadata(text, fm)
            self.assertEqual(status, expected_status)
            self.assertEqual(fmt, "inline-bullet")
            self.assertFalse(dual)
            self.assertEqual(note, expected_note)
            self.assertEqual(date, expected_date)

    def test_inline_bullet_ignored_beyond_30_lines(self) -> None:
        padding = "\n".join(f"Line {i}" for i in range(35))
        text = f"# ADR-0005: Late\n\n{padding}\n- **Status:** accepted\n"
        fm = summary.graph.parse_frontmatter(text)
        status, fmt, dual, _, _ = summary.extract_status_metadata(text, fm)
        self.assertIsNone(status)
        self.assertEqual(fmt, "none")
        self.assertFalse(dual)

    def test_dual_format_flagged(self) -> None:
        text = "---\nstatus: accepted\ndate: 2026-01-01\n---\n\n# ADR-0006: Corrupt\n\n- **Status:** proposed\n"
        fm = summary.graph.parse_frontmatter(text)
        status, fmt, dual, _, _ = summary.extract_status_metadata(text, fm)
        self.assertEqual(status, "accepted")
        self.assertEqual(fmt, "dual-format")
        self.assertTrue(dual)


class TestCatalog(unittest.TestCase):
    def test_summaries_counts_and_partitioning(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write(root, "AGENTS.md", "## Architecture Context\n")
            _write(root, "docs/adrs/0000-template.md", "# Template\n\n- **Status:** template\n")
            _write(root, "docs/adrs/README.md", "# ADRs\n")
            _write(
                root,
                "docs/adrs/ADR-0001-old.md",
                "---\nstatus: superseded\ndate: 2026-01-01\n---\n\n"
                "# ADR-0001: Old Choice\n\n"
                "## Decision Outcome\n\n"
                "We chose approach A. It was simple.\n",
            )
            _write(
                root,
                "docs/adrs/ADR-0002-new.md",
                "---\nstatus: accepted\ndate: 2026-02-01\nsupersedes: [ADR-0001]\n---\n\n"
                "# ADR-0002: New Choice\n\n"
                "## Decision Outcome\n\n"
                "We chose approach B. It scales cleanly. This replaces approach A.\n\n"
                "### Consequences\n\nGood outcomes.\n",
            )
            _write(
                root,
                "docs/adrs/ADR-0010-dual.md",
                "---\nstatus: accepted\ndate: 2026-03-01\n---\n\n"
                "# ADR-0010: Dual Format\n\n- **Status:** proposed\n\n"
                "## Decision Outcome\n\nCorrupt file example.\n",
            )
            _write(
                root,
                "docs/openspec/specs/alpha/spec.md",
                "---\nstatus: approved\ndate: 2026-02-15\n---\n\n"
                "# SPEC-0001: Alpha Feature\n\n"
                "## Overview\n\n"
                "Defines alpha behavior end to end. Covers retries and errors.\n\n"
                "### Requirement: First\n\n#### Scenario: Happy\n\n#### Scenario: Sad\n\n"
                "### Requirement: Second\n\n#### Scenario: Edge\n",
            )
            _write(
                root,
                "docs/openspec/specs/old-spec/spec.md",
                "---\nstatus: deprecated\ndate: 2026-01-02\n---\n\n"
                "# SPEC-0002: Old Spec\n\n## Overview\n\nLegacy behavior.\n",
            )
            _write(
                root,
                "docs/prds/PRD-0001-checkout.md",
                "---\nstatus: client-review\ndate: 2026-04-01\n---\n\n"
                "# PRD-0001: Faster Checkout\n\n"
                "## Problem\n\n"
                "Checkout currently takes too many clicks. Mobile users drop off.\n\n"
                "## Open questions\n\n"
                "- Confirm payment retry budget\n"
                "- Confirm guest checkout policy\n"
                "- [x] Resolved item\n",
            )

            cat = summary.build_catalog(root)
            self.assertEqual(cat.mode, "single")
            self.assertEqual([a["id"] for a in cat.authoritative["adrs"]], ["ADR-0002", "ADR-0010"])
            self.assertEqual([a["id"] for a in cat.non_authoritative["adrs"]], ["ADR-0001"])
            self.assertEqual(cat.non_authoritative["adrs"][0]["superseded_by"], ["ADR-0002"])
            self.assertEqual([s["id"] for s in cat.authoritative["specs"]], ["SPEC-0001"])
            self.assertEqual(cat.authoritative["specs"][0]["requirements"], 2)
            self.assertEqual(cat.authoritative["specs"][0]["scenarios"], 3)
            self.assertEqual([s["id"] for s in cat.non_authoritative["specs"]], ["SPEC-0002"])
            self.assertEqual([p["id"] for p in cat.authoritative["prds"]], ["PRD-0001"])
            self.assertEqual(cat.authoritative["prds"][0]["open_questions"], 2)
            self.assertEqual(len(cat.warnings), 1)
            self.assertIn("Dual-format", cat.warnings[0])

            md = summary.render_catalog_markdown(cat)
            self.assertIn("ADR-0001: Old Choice → superseded by ADR-0002", md)
            self.assertIn("SPEC-0002: Old Spec (deprecated)", md)
            self.assertIn("2 requirements, 3 scenarios", md)
            self.assertIn("⚠ accepted (dual-format)", md)
            self.assertIn("### Product Requirements Documents", md)
            self.assertNotIn("0000-template", md)

    def test_workspace_aggregation_and_module_filter(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write(
                root,
                "AGENTS.md",
                "## Architecture Context\n\n### Workspace Modules\n\n"
                "| Module | Path |\n|--------|------|\n"
                "| api | services/api |\n"
                "| worker | services/worker |\n",
            )
            _write(
                root,
                "services/api/docs/adrs/ADR-0001-rest.md",
                "---\nstatus: accepted\ndate: 2026-01-01\n---\n\n"
                "# ADR-0001: Use REST\n\n## Decision Outcome\n\nUse REST for public API.\n",
            )
            _write(
                root,
                "services/worker/docs/adrs/ADR-0001-queues.md",
                "---\nstatus: accepted\ndate: 2026-01-02\n---\n\n"
                "# ADR-0001: Use Queues\n\n## Decision Outcome\n\nUse queues for jobs.\n",
            )
            _write(
                root,
                "services/worker/docs/adrs/ADR-0002-old.md",
                "---\nstatus: deprecated\n---\n\n# ADR-0002: Old Worker\n",
            )

            agg = summary.build_catalog(root)
            self.assertEqual(agg.mode, "workspace")
            self.assertEqual(agg.modules, ["api", "worker"])
            self.assertEqual(len(agg.authoritative["adrs"]), 2)
            md = summary.render_catalog_markdown(agg)
            self.assertIn("| [api] | ADR-0001 |", md)
            self.assertIn("| [worker] | ADR-0001 |", md)
            self.assertIn("- [worker] ADR-0002: Old Worker (deprecated)", md)

            scoped = summary.build_catalog(root, module_filter="api")
            self.assertEqual(scoped.mode, "module")
            self.assertEqual(len(scoped.authoritative["adrs"]), 1)
            scoped_md = summary.render_catalog_markdown(scoped)
            self.assertNotIn("[api]", scoped_md)
            self.assertIn("| ADR-0001 | Use REST |", scoped_md)

            with self.assertRaises(ValueError):
                summary.build_catalog(root, module_filter="missing")

    def test_status_column_dropped_when_all_missing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write(root, "docs/adrs/ADR-0001-nostatus.md", "# ADR-0001: No Status\n\n## Decision Outcome\n\nJust text.\n")
            cat = summary.build_catalog(root)
            self.assertFalse(cat.has_status["adrs"])
            md = summary.render_catalog_markdown(cat)
            self.assertNotIn("| Status |", md)


class TestSkillsTable(unittest.TestCase):
    def test_generation_and_additive_merge(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            plugin = Path(tmp)
            _write(
                plugin,
                "skills/_index.json",
                json.dumps({"Core": ["sdd-alpha", "sdd-beta"], "Other": ["sdd-gamma"]}),
            )
            _write(
                plugin,
                "skills/sdd-alpha/SKILL.md",
                "---\nname: sdd-alpha\ndescription: Do alpha things quickly. Use when testing alpha.\n---\n",
            )
            _write(
                plugin,
                "skills/sdd-beta/SKILL.md",
                "---\nname: sdd-beta\ndescription: Do beta things with a very long sentence exceeding eighty characters to check truncation cleanly. Use when testing.\n---\n",
            )
            _write(
                plugin,
                "skills/sdd-gamma/SKILL.md",
                "---\nname: sdd-gamma\ndescription: Do gamma work. Use when gamma.\n---\n",
            )
            _write(
                plugin,
                "skills/sdd-extra/SKILL.md",
                "---\nname: sdd-extra\ndescription: Extra unlisted skill. Use when extra.\n---\n",
            )

            gen = summary.build_skills_table(plugin)
            self.assertEqual(gen["order_source"], "_index.json")
            self.assertEqual(
                [s["name"] for s in gen["skills"]],
                ["sdd-alpha", "sdd-beta", "sdd-gamma", "sdd-extra"],
            )
            beta_purpose = gen["skills"][1]["purpose"]
            self.assertTrue(beta_purpose.endswith("…"))
            self.assertLessEqual(len(beta_purpose), 81)

            mem = _write(
                plugin,
                "AGENTS.md",
                "### SDD Skills\n\n"
                "| Skill | Purpose |\n"
                "|-------|---------|\n"
                "| `sdd-alpha` | Custom alpha description |\n"
                "| `my-custom-skill` | Keep me |\n"
                "| `sdd-gamma` | Custom gamma description |\n\n"
                "### Workflow\n\n1. Step\n",
            )
            merged = summary.build_skills_table(plugin, memory_file=mem)
            self.assertEqual(merged["added"], ["sdd-beta", "sdd-extra"])
            names = [s["name"] for s in merged["skills"]]
            self.assertEqual(
                names,
                ["sdd-alpha", "sdd-beta", "my-custom-skill", "sdd-gamma", "sdd-extra"],
            )
            table = str(merged["table"])
            self.assertIn("| `sdd-alpha` | Custom alpha description |", table)
            self.assertIn("| `my-custom-skill` | Keep me |", table)

            # Second merge after applying table is a no-op.
            mem2 = _write(plugin, "AGENTS2.md", f"### SDD Skills\n\n{table}")
            merged2 = summary.build_skills_table(plugin, memory_file=mem2)
            self.assertTrue(merged2["up_to_date"])
            self.assertEqual(merged2["added"], [])

    def test_alphabetical_fallback_without_index(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            plugin = Path(tmp)
            _write(plugin, "skills/sdd-z/SKILL.md", "---\nname: sdd-z\ndescription: Z skill.\n---\n")
            _write(plugin, "skills/sdd-a/SKILL.md", "---\nname: sdd-a\ndescription: A skill.\n---\n")
            res = summary.build_skills_table(plugin)
            self.assertEqual(res["order_source"], "alphabetical")
            self.assertEqual([s["name"] for s in res["skills"]], ["sdd-a", "sdd-z"])


class TestLiveRepoSmoke(unittest.TestCase):
    def test_live_catalog_and_skills_table_under_1s(self) -> None:
        t0 = time.monotonic()
        cat = summary.build_catalog(REPO_ROOT)
        cat_md = summary.render_catalog_markdown(cat)
        st = summary.build_skills_table(REPO_ROOT)
        elapsed = time.monotonic() - t0

        self.assertLess(elapsed, 1.0, f"summary helper took {elapsed:.3f}s (expected < 1.0s)")
        self.assertGreaterEqual(cat.counts["adrs"]["authoritative"], 1)
        self.assertGreaterEqual(cat.counts["specs"]["authoritative"], 1)
        self.assertIn("### Architecture Decision Records", cat_md)
        self.assertIn("### Specifications", cat_md)
        self.assertEqual(st["total"], 22)
        self.assertEqual(st["order_source"], "_index.json")


if __name__ == "__main__":
    unittest.main()
