#!/usr/bin/env python3
"""Unit tests for skills/sdd-check/scripts/static_checks.py.

Governing: ADR-0001, ADR-0018, ADR-0019, ADR-0023, ADR-0024, ADR-0036, ADR-0037,
           SPEC-0001, SPEC-0016, SPEC-0018, SPEC-0019
"""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parents[2]
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import static_checks  # noqa: E402


def _write(root: Path, rel: str, content: str) -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def _rules(result: dict[str, object]) -> list[str]:
    return [f["rule"] for f in result["findings"]]  # type: ignore[index]


def _findings_for(result: dict[str, object], rule: str) -> list[dict[str, object]]:
    return [f for f in result["findings"] if f["rule"] == rule]  # type: ignore[index]


class SpecPairingTests(unittest.TestCase):
    def test_detects_missing_design_and_missing_spec_and_accepts_pair(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write(root, "docs/openspec/specs/complete/spec.md", "# SPEC-0001: Complete\n")
            _write(root, "docs/openspec/specs/complete/design.md", "# Design\n")
            _write(root, "docs/openspec/specs/no-design/spec.md", "# SPEC-0002: Missing design\n")
            _write(root, "docs/openspec/specs/no-spec/design.md", "# Design only\n")

            res = static_checks.run_checks(root)
            self.assertEqual(len(_findings_for(res, "spec-missing-design")), 1)
            self.assertEqual(len(_findings_for(res, "spec-missing-spec")), 1)
            self.assertIn("no-design/spec.md", _findings_for(res, "spec-missing-design")[0]["location"])
            self.assertIn("no-spec/design.md", _findings_for(res, "spec-missing-spec")[0]["location"])


class PrdComplianceTests(unittest.TestCase):
    def test_absent_prd_dir_is_silent(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write(root, "docs/adrs/ADR-0001-choice.md", "---\nstatus: accepted\n---\n# ADR-0001\n")
            res = static_checks.run_checks(root)
            self.assertFalse(res["metadata"]["prd_dir_present"])  # type: ignore[index]
            self.assertEqual(res["findings"], [])

    def test_ears_valid_and_invalid_criteria(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write(
                root,
                "docs/prds/PRD-0001-login.md",
                """---
status: draft
governs: []
---
# PRD-0001: Login

## Success criteria
- The system shall authenticate valid credentials within 200ms.
- When a user enters a bad password, the system shall return HTTP 401.
- While the account is locked, the system shall reject login attempts.
- If the rate limit is exceeded, then the system shall throttle requests.
- Where SSO is enabled, the system shall redirect to the identity provider.
- Fast and delightful login experience.
""",
            )
            res = static_checks.run_checks(root)
            bad = _findings_for(res, "prd-non-ears-criterion")
            self.assertEqual(len(bad), 1)
            self.assertIn("delightful", bad[0]["message"])
            self.assertEqual(_findings_for(res, "prd-committed-no-governs"), [])

    def test_approved_and_shipped_gates_and_misplaced_prd(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write(root, "docs/adrs/ADR-0001-auth.md", "---\nstatus: accepted\n---\n# ADR-0001\n")
            _write(root, "docs/openspec/specs/PRD-0099-stray.md", "# Stray\n")
            _write(
                root,
                "docs/prds/bad-name.md",
                """---
status: unknown-gate
---
# Bad PRD
""",
            )
            _write(
                root,
                "docs/prds/PRD-0002-approved.md",
                """---
status: approved
governs: [ADR-9999]
---
# PRD-0002: Approved

## Success criteria
- The system shall export CSV reports.

## Open questions
- TBD: Which date format?
- ~~Which encoding?~~
- Confirm retention policy (@alice, 2026-01-15)
""",
            )
            _write(
                root,
                "docs/prds/PRD-0003-shipped.md",
                """---
status: shipped
governs: [ADR-0001]
---
# PRD-0003: Shipped

## Success criteria
- [x] The system shall enforce TLS.
- The system shall log audit events (verified in PR #42).
- The system shall allow users to pass custom headers when thresholds are met.

## Evidence
- TBD
""",
            )
            res = static_checks.run_checks(root)
            self.assertEqual(len(_findings_for(res, "prd-misplaced-in-specs")), 1)
            self.assertEqual(len(_findings_for(res, "prd-invalid-filename")), 1)
            self.assertEqual(len(_findings_for(res, "prd-invalid-status")), 1)
            self.assertEqual(len(_findings_for(res, "prd-committed-no-governs")), 1)
            oq = _findings_for(res, "prd-unresolved-open-questions")
            self.assertEqual(len(oq), 1)
            self.assertIn("1 unresolved", oq[0]["message"])
            unmet = _findings_for(res, "prd-shipped-unmet-criteria")
            self.assertEqual(len(unmet), 1)
            self.assertEqual(unmet[0]["severity"], "CRITICAL")
            self.assertIn("custom headers", unmet[0]["message"])


class ConstitutionTests(unittest.TestCase):
    def test_absent_constitution_is_silent(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write(root, "docs/adrs/ADR-0001-choice.md", "---\nstatus: accepted\n---\n# ADR-0001\n")
            res = static_checks.run_checks(root)
            self.assertFalse(res["metadata"]["constitution_present"])  # type: ignore[index]
            self.assertEqual(res["findings"], [])

    def test_disabled_constitution_in_agents_md_is_silent(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write(
                root,
                "AGENTS.md",
                "### SDD Configuration\n\n#### Constitution\n- **Enabled**: false\n",
            )
            _write(root, "docs/constitution.md", "# Bad constitution without rules\n")
            res = static_checks.run_checks(root)
            self.assertFalse(res["metadata"]["constitution_present"])  # type: ignore[index]
            self.assertEqual(res["findings"], [])

    def test_syntax_and_pointer_checks_and_custom_path(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write(
                root,
                "AGENTS.md",
                "### SDD Configuration\n\n#### Constitution\n- **Path**: docs/decisions/rules.md\n",
            )
            _write(root, "docs/adrs/ADR-0001-live.md", "---\nstatus: accepted\n---\n# ADR-0001\n")
            _write(root, "docs/adrs/ADR-0002-old.md", "---\nstatus: deprecated\n---\n# ADR-0002\n")
            _write(
                root,
                "docs/decisions/rules.md",
                """# Project Constitution

## Rules

### Rule 1 — Valid live rule
- **Decision**: Follow the default branch on conflicts.
- **Governs**: ADR-0001
- **Applies to**: sdd-work, sdd-review

### Rule 1 — Duplicate number
- **Decision**: Duplicate.

### Rule 2 — Dangling pointer
- **Decision**: Use retry wrapper.
- **Governs**: ADR-9999

### Rule 3 — Stale pointer
- **Decision**: Use legacy queue.
- **Governs**: ADR-0002

### Rule 4 — Missing decision
- **Applies to**: review

### Rule 5 — Retired with dangling governs before status
- **Governs**: ADR-8888
- **Status**: retired
- **Decision**: Old rule.

### Rule bad heading

```bash
echo not allowed
```
""",
            )
            res = static_checks.run_checks(root)
            self.assertTrue(res["metadata"]["constitution_present"])  # type: ignore[index]
            rules = set(_rules(res))
            self.assertIn("constitution-fenced-code", rules)
            self.assertIn("constitution-duplicate-rule", rules)
            self.assertIn("constitution-dangling-governs", rules)
            self.assertIn("constitution-stale-governs", rules)
            self.assertIn("constitution-missing-decision", rules)
            self.assertIn("constitution-invalid-applies-to", rules)
            self.assertIn("constitution-malformed-rule", rules)
            # Short alias 'review' is rejected as non-canonical.
            applies_findings = _findings_for(res, "constitution-invalid-applies-to")
            self.assertEqual(len(applies_findings), 1)
            self.assertIn("review", applies_findings[0]["message"])
            # Retired rule with Governs before Status: retired must NOT emit dangling warning.
            dangling = _findings_for(res, "constitution-dangling-governs")
            self.assertEqual(len(dangling), 1)
            self.assertIn("ADR-9999", dangling[0]["message"])
            governs_meta = res["metadata"]["constitution_rules_with_governs"]  # type: ignore[index]
            self.assertTrue(any(item["rule"] == 1 and "ADR-0001" in item["targets"] for item in governs_meta))
            self.assertFalse(any(item["rule"] in (2, 3, 5) for item in governs_meta))

    def test_missing_rules_heading(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write(root, "docs/constitution.md", "# Constitution\n\nSome prose only.\n")
            res = static_checks.run_checks(root)
            self.assertEqual(_rules(res), ["constitution-missing-rules-heading"])


class SecurityLintTests(unittest.TestCase):
    def test_all_six_patterns_and_exemptions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write(
                root,
                "src/server.go",
                """package main
import ("io"; "net/http"; "html/template")
func bad(w http.ResponseWriter, r *http.Request) {
    _, _ = io.ReadAll(r.Body)
    _ = template.HTML("<b>hi</b>")
    http.Redirect(w, r, r.URL.Query().Get("next"), http.StatusFound)
}
func routes() {
    http.HandleFunc("/admin", bad)
    http.HandleFunc("/auth/login", bad)
    // Public: health check endpoint
    http.HandleFunc("/health", bad)
}
""",
            )
            _write(
                root,
                "src/safe.go",
                """package main
import ("io"; "net/http")
func ok(w http.ResponseWriter, r *http.Request) {
    r.Body = http.MaxBytesReader(w, r.Body, 1024)
    _, _ = io.ReadAll(r.Body)
}
func routes() {
    http.HandleFunc("/secure", authMiddleware(ok))
}
""",
            )
            _write(
                root,
                "src/app.js",
                """const express = require('express');
const app = express();
app.use(express.json());
app.get('/go', (req, res) => { res.redirect(req.query.next); });
// Public: landing page
app.get('/', (req, res) => { res.send('ok'); });
function render(el, msg) { el.innerHTML = msg; }
""",
            )
            _write(
                root,
                "src/views.py",
                """from django.shortcuts import redirect
def go(request):
    _ = request.body
    return redirect(request.GET.get('next'))
# Public: status probe
def health(request):
    return None
""",
            )
            _write(
                root,
                "src/page.html",
                """<!doctype html>
<html>
<head>
  <link rel="stylesheet" href="https://cdn.example.com/app.css">
  <link rel="stylesheet" href="https://cdn.example.com/ok.css" integrity="sha384-abc" crossorigin="anonymous">
  <script src="https://cdn.example.com/app.js"></script>
</head>
<body>{{ user_html|safe }}</body>
</html>
""",
            )
            res = static_checks.run_checks(root)
            self.assertEqual(len(_findings_for(res, "security-unbounded-body")), 3)
            self.assertEqual(len(_findings_for(res, "security-template-bypass")), 2)
            self.assertEqual(len(_findings_for(res, "security-user-redirect")), 3)
            # /admin, /auth/login, /go, and views.go trigger; /health, /secure, /, and views.health are exempt.
            self.assertEqual(len(_findings_for(res, "security-missing-auth")), 4)
            self.assertEqual(len(_findings_for(res, "security-dom-injection")), 1)
            self.assertEqual(len(_findings_for(res, "security-cdn-no-sri")), 2)


class TemplateQualityTests(unittest.TestCase):
    def test_all_five_patterns_and_gstatic_allowlist(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            shared_script = "function track(eventName) { console.log('analytics', eventName); }"
            _write(
                root,
                "templates/a.html",
                f"""<html>
<head>
  <script src="https://www.gstatic.com/antigravity/web/dev/tailwindcss.min.js" integrity="sha384-ok"></script>
  <script src="https://cdn.tailwindcss.com" integrity="sha384-bad"></script>
  <script src="https://cdn.example.com/dev/widget.js" integrity="sha384-bad"></script>
</head>
<body hx-get="/items">
  <nav><a href="/">Home</a></nav>
  <form action="/login"><input name="email" type="email"><input name="password" type="password"></form>
  <script>{shared_script}</script>
</body>
</html>
""",
            )
            _write(
                root,
                "templates/b.html",
                f"""<html>
<body x-data="{{ open: false }}">
  <nav role="navigation"><a href="/">Home</a></nav>
  <form action="/login"><input name="password" type="password"><input name="email" type="email"></form>
  <script>{shared_script}</script>
</body>
</html>
""",
            )
            res = static_checks.run_checks(root)
            self.assertEqual(len(_findings_for(res, "template-duplicate-script")), 1)
            self.assertEqual(len(_findings_for(res, "template-duplicate-form")), 1)
            self.assertEqual(len(_findings_for(res, "template-duplicate-nav")), 1)
            dev_cdns = _findings_for(res, "template-dev-cdn")
            self.assertEqual(len(dev_cdns), 2)
            for finding in dev_cdns:
                self.assertNotIn("gstatic.com/antigravity/web/dev/tailwindcss.min.js", finding["message"])
            self.assertEqual(len(_findings_for(res, "template-multiple-js-frameworks")), 1)

    def test_nav_with_partial_include_not_flagged(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write(root, "templates/a.html", '{% include "nav.html" %}<nav>A</nav>')
            _write(root, "templates/b.html", '{% include "nav.html" %}<nav>B</nav>')
            res = static_checks.run_checks(root)
            self.assertEqual(_findings_for(res, "template-duplicate-nav"), [])


class CliAndRepoSmokeTests(unittest.TestCase):
    def test_cli_json_markdown_and_bad_root(self) -> None:
        script = SCRIPT_DIR / "static_checks.py"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write(root, "docs/openspec/specs/a/spec.md", "# SPEC-0001: A\n")
            proc_json = subprocess.run(
                [sys.executable, str(script), "--root", str(root), "--format", "json"],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc_json.returncode, 0, proc_json.stderr)
            payload = json.loads(proc_json.stdout)
            self.assertEqual(payload["schema_version"], "1")
            self.assertEqual(payload["summary"]["total"], 1)

            proc_md = subprocess.run(
                [sys.executable, str(script), "--root", str(root), "--format", "markdown"],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc_md.returncode, 0, proc_md.stderr)
            self.assertIn("spec-missing-design", proc_md.stdout)

            proc_bad = subprocess.run(
                [sys.executable, str(script), "--root", str(root / "missing")],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc_bad.returncode, 2)

    def test_workspace_target_scopes_to_matching_module_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write(
                root,
                "AGENTS.md",
                """### Workspace Modules

| Module | Path |
|--------|------|
| api | services/api |
| worker | services/worker |
""",
            )
            _write(root, "services/api/docs/adrs/ADR-0001-api.md", "---\nstatus: accepted\n---\n# ADR-0001\n")
            _write(root, "services/worker/docs/adrs/ADR-0001-worker.md", "---\nstatus: accepted\n---\n# ADR-0001\n")
            _write(root, "services/api/src/app.js", "function render(el, x) { el.innerHTML = x; }\n")
            _write(root, "services/worker/src/job.js", "function render(el, x) { el.innerHTML = x; }\n")

            res = static_checks.run_checks(root, targets=[Path("services/api/src/app.js")])
            dom = _findings_for(res, "security-dom-injection")
            self.assertEqual(len(dom), 1)
            self.assertEqual(dom[0]["module"], "api")

    def test_repo_self_scan_succeeds_cleanly(self) -> None:
        res = static_checks.run_checks(REPO_ROOT)
        self.assertEqual(res["schema_version"], "1")
        self.assertFalse(res["metadata"]["constitution_present"])  # type: ignore[index]
        # Repo has paired specs and no constitution/PRDs; ensure no spurious constitution/spec-pairing findings.
        self.assertEqual(_findings_for(res, "spec-missing-design"), [])
        self.assertEqual(_findings_for(res, "spec-missing-spec"), [])


if __name__ == "__main__":
    unittest.main()
