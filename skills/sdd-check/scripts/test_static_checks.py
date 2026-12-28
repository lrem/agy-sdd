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
from unittest import mock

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
                "docs/openspec/specs/auth/spec.md",
                "# SPEC-0001: Auth\n",
            )
            _write(
                root,
                "docs/openspec/specs/auth/design.md",
                "# Design\n",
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
- (Dana, 2026-01-03): Postgres
- TBD: confirm schema (@alice, due 2026-01-15)
""",
            )
            _write(
                root,
                "docs/prds/PRD-0003-shipped.md",
                """---
status: shipped
governs: [ADR-0001, SPEC-0001]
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
            inv_status = _findings_for(res, "prd-invalid-status")
            self.assertEqual(len(inv_status), 1)
            self.assertIn("SPEC-0037", inv_status[0]["message"])
            self.assertNotIn("SPEC-0016", inv_status[0]["message"])
            self.assertEqual(len(_findings_for(res, "prd-committed-no-governs")), 1)
            oq = _findings_for(res, "prd-unresolved-open-questions")
            self.assertEqual(len(oq), 1)
            self.assertIn("2 unresolved", oq[0]["message"])
            # Bare [x] and custom-headers criteria have no concrete evidence/waiver.
            unmet = _findings_for(res, "prd-shipped-unmet-criteria")
            self.assertEqual(len(unmet), 2)
            self.assertTrue(all(f["severity"] == "CRITICAL" for f in unmet))
            self.assertEqual(_findings_for(res, "prd-shipped-no-spec"), [])

    def test_shipped_prd_no_criteria_and_adr_only_governs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write(root, "docs/adrs/ADR-0001-auth.md", "---\nstatus: accepted\n---\n# ADR-0001\n")
            _write(
                root,
                "docs/prds/PRD-0010-adr-only.md",
                """---
status: shipped
governs: [ADR-0001]
---
# PRD-0010: Shipped ADR only
""",
            )
            res = static_checks.run_checks(root)
            no_spec = _findings_for(res, "prd-shipped-no-spec")
            self.assertEqual(len(no_spec), 1)
            self.assertEqual(no_spec[0]["severity"], "CRITICAL")
            unmet = _findings_for(res, "prd-shipped-unmet-criteria")
            self.assertEqual(len(unmet), 1)
            self.assertEqual(unmet[0]["severity"], "CRITICAL")

    def test_shipped_prd_per_criterion_evidence_section(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write(root, "docs/openspec/specs/export/spec.md", "# SPEC-0001: Export\n")
            _write(root, "docs/openspec/specs/export/design.md", "# Design\n")
            _write(
                root,
                "docs/prds/PRD-0011-partial.md",
                """---
status: shipped
governs: [SPEC-0001]
---
# PRD-0011: Partial

## Success criteria
- SC-1: The system shall export CSV reports.
- SC-2: The system shall throttle bulk downloads.
- SC-3: The system shall sign export URLs.

## Evidence
- SC-1 verified in PR #99.
""",
            )
            res = static_checks.run_checks(root)
            unmet = _findings_for(res, "prd-shipped-unmet-criteria")
            self.assertEqual(len(unmet), 2)
            msgs = " ".join(str(f["message"]) for f in unmet)
            self.assertIn("SC-2", msgs)
            self.assertIn("SC-3", msgs)

    def test_shipped_prd_evidence_isolation_and_test_refs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write(root, "docs/openspec/specs/invoices/spec.md", "# SPEC-0001: Invoices\n")
            _write(root, "docs/openspec/specs/invoices/design.md", "# Design\n")
            # Unlabeled similar criteria: CSV evidence must NOT clear PDF.
            _write(
                root,
                "docs/prds/PRD-0012-invoices.md",
                """---
status: shipped
governs: [SPEC-0001]
---
# PRD-0012: Invoices

## Success criteria
- The system shall export invoices as CSV.
- The system shall export invoices as PDF.

## Evidence
- Verified in PR #101: export invoices as CSV.
""",
            )
            # Labeled criteria sharing words: SC-1 evidence must NOT clear SC-2.
            _write(
                root,
                "docs/prds/PRD-0013-payments.md",
                """---
status: shipped
governs: [SPEC-0001]
---
# PRD-0013: Payments

## Success criteria
- SC-1: The system shall send weekly payment messages to admins.
- SC-2: The system shall send weekly payment messages to clients.

## Evidence
- SC-1 verified in PR #102 (weekly payment messages).
""",
            )
            # Pytest node ID reference must count as valid evidence.
            _write(
                root,
                "docs/prds/PRD-0014-cards.md",
                """---
status: shipped
governs: [SPEC-0001]
---
# PRD-0014: Cards

## Success criteria
- The system shall reject expired cards (Test: tests/test_cards.py::test_expired).
""",
            )
            res = static_checks.run_checks(root)
            unmet = _findings_for(res, "prd-shipped-unmet-criteria")
            self.assertEqual(len(unmet), 2)
            msgs = " | ".join(str(f["message"]) for f in unmet)
            self.assertIn("PDF", msgs)
            self.assertIn("SC-2", msgs)
            self.assertNotIn("expired cards", msgs)

    def test_shipped_prd_placeholder_evidence_and_spare_line_spillover(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write(root, "docs/openspec/specs/billing/spec.md", "# SPEC-0001: Billing\n")
            _write(root, "docs/openspec/specs/billing/design.md", "# Design\n")
            _write(
                root,
                "docs/prds/PRD-0020-placeholders.md",
                """---
status: shipped
governs: [SPEC-0001]
---
# PRD-0020: Placeholders

## Success criteria
- The system shall charge renewals (Test: TBD).
- The system shall retry declines (Tests: pending).
- The system shall email receipts (Evidence: none).
- The system shall enforce quotas (Verified: no).
""",
            )
            # Duplicate CSV evidence lines (and inline + section) must NOT spill over to PDF.
            _write(
                root,
                "docs/prds/PRD-0021-spillover.md",
                """---
status: shipped
governs: [SPEC-0001]
---
# PRD-0021: Spillover

## Success criteria
- The system shall export invoices as CSV (Verified: PR #10).
- The system shall export invoices as PDF.

## Evidence
- Verified in PR #11: export invoices as CSV.
- Verified in PR #12: export invoices as CSV.
""",
            )
            res = static_checks.run_checks(root)
            unmet = _findings_for(res, "prd-shipped-unmet-criteria")
            p20 = [f for f in unmet if f["source"] == "PRD-0020"]
            p21 = [f for f in unmet if f["source"] == "PRD-0021"]
            self.assertEqual(len(p20), 4)
            self.assertEqual(len(p21), 1)
            self.assertIn("PDF", p21[0]["message"])

    def test_misplaced_prd_without_prd_dir_sets_has_prd_findings(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write(root, "docs/openspec/specs/PRD-0099-stray.md", "# Stray\n")
            res = static_checks.run_checks(root)
            self.assertFalse(res["metadata"]["prd_dir_present"])  # type: ignore[index]
            self.assertTrue(res["metadata"]["has_prd_findings"])  # type: ignore[index]
            self.assertEqual(len(_findings_for(res, "prd-misplaced-in-specs")), 1)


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

    def test_missing_auth_and_body_parser_variants(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write(
                root,
                "src/routes.js",
                """const express = require('express');
const bodyParser = require('body-parser');
const app = express();
app.use(express.json({ strict: true }));
app.use(bodyParser.json());
app.use(express.json({ strict: true, limit: '1mb' }));
app.get('/users', listUsers);
app.get('/protected', requireAuth, listUsers);
app.get('/x', auth, listUsers);
app.get('/y', auth(), listUsers);
app.get('/z', isAuthenticated, listUsers);
app.get('/w', verifyToken, listUsers);
app.get('/body-auth', (req, res) => { db.auth(); res.send('ok'); });
""",
            )
            _write(
                root,
                "src/routes.go",
                """package main
import "net/http"
func routes() {
    http.HandleFunc("/authors", listAuthors)
    http.HandleFunc("/sessions", deleteSession)
    http.HandleFunc("/auth/login", listUsers)
    http.HandleFunc("/pkg-handler", auth.ListUsers)
    http.HandleFunc("/ok1", AuthRequired(handler))
    http.HandleFunc("/ok2", RequireLogin(handler))
    http.HandleFunc("/ok3", auth.Require(handler))
    http.HandleFunc(
        "/admin",
        requireAuth(adminHandler),
    )
}
""",
            )
            res = static_checks.run_checks(root)
            self.assertEqual(len(_findings_for(res, "security-unbounded-body")), 2)
            auth = _findings_for(res, "security-missing-auth")
            self.assertEqual(len(auth), 6)
            locs = " ".join(str(f["location"]) for f in auth)
            self.assertIn("routes.js:7", locs)
            self.assertIn("routes.js:13", locs)
            self.assertIn("routes.go:4", locs)
            self.assertIn("routes.go:5", locs)
            self.assertIn("routes.go:6", locs)
            self.assertIn("routes.go:7", locs)

    def test_missing_git_binary_falls_back_to_walk(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write(root, "src/a.js", "function f(el, x) { el.innerHTML = x; }\n")
            with mock.patch.object(static_checks.subprocess, "run", side_effect=FileNotFoundError("git")):
                res = static_checks.run_checks(root)
            dom = _findings_for(res, "security-dom-injection")
            self.assertEqual(len(dom), 1)
            self.assertEqual(dom[0]["location"], "src/a.js:1")

    def test_tracked_files_in_build_and_target_are_scanned(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init", "-q", str(root)], check=True)
            _write(root, "build/app.js", "function f(el, x) { el.innerHTML = x; }\n")
            _write(root, "target/app.js", "function f(el, x) { el.innerHTML = x; }\n")
            _write(root, "vendor/dep/bad.js", "function f(el, x) { el.innerHTML = x; }\n")
            subprocess.run(
                ["git", "-C", str(root), "add", "build/app.js", "target/app.js", "vendor/dep/bad.js"],
                check=True,
            )
            res = static_checks.run_checks(root)
            locs = sorted(str(f["location"]) for f in _findings_for(res, "security-dom-injection"))
            self.assertEqual(locs, ["build/app.js:1", "target/app.js:1"])

    def test_gitignore_and_non_skipped_skills_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init", "-q", str(root)], check=True)
            _write(root, ".gitignore", ".venv/\n.next/\n")
            _write(root, ".venv/bad.js", "function f(el, x) { el.innerHTML = x; }\n")
            _write(root, ".next/bad.js", "function f(el, x) { el.innerHTML = x; }\n")
            _write(root, "skills/app.js", "function f(el, x) { el.innerHTML = x; }\n")
            res = static_checks.run_checks(root)
            dom = _findings_for(res, "security-dom-injection")
            self.assertEqual(len(dom), 1)
            self.assertEqual(dom[0]["location"], "skills/app.js:1")

    def test_multiple_js_frameworks_in_jsx(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write(
                root,
                "src/Widget.jsx",
                """import React from 'react';
import $ from 'jquery';
export function Widget() { return <div />; }
""",
            )
            res = static_checks.run_checks(root)
            fw = _findings_for(res, "template-multiple-js-frameworks")
            self.assertEqual(len(fw), 1)
            self.assertIn("React", fw[0]["message"])
            self.assertIn("jQuery", fw[0]["message"])

    def test_submodule_does_not_hide_root_repo(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write(
                root,
                ".gitmodules",
                '[submodule "third_party/lib"]\n\tpath = third_party/lib\n\turl = https://example.com/lib.git\n',
            )
            _write(root, "third_party/lib/README.md", "# Lib\n")
            _write(root, "docs/openspec/specs/unpaired/spec.md", "# SPEC-0001: Unpaired\n")
            _write(root, "src/a.js", "function f(el, x) { el.innerHTML = x; }\n")

            res = static_checks.run_checks(root)
            self.assertEqual(len(_findings_for(res, "spec-missing-design")), 1)
            dom = _findings_for(res, "security-dom-injection")
            self.assertEqual(len(dom), 1)
            self.assertEqual(dom[0]["location"], "src/a.js:1")

            res_target = static_checks.run_checks(root, targets=[Path("src/a.js")])
            dom_t = _findings_for(res_target, "security-dom-injection")
            self.assertEqual(len(dom_t), 1)
            self.assertEqual(dom_t[0]["location"], "src/a.js:1")

    def test_target_outside_module_scope_raises(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write(
                root,
                "AGENTS.md",
                "### Workspace Modules\n\n| Module | Path |\n|--------|------|\n| api | services/api |\n| worker | services/worker |\n",
            )
            _write(root, "services/api/src/a.js", "const a = 1;\n")
            _write(root, "services/worker/src/job.js", "const b = 2;\n")
            with self.assertRaises(ValueError):
                static_checks.run_checks(
                    root,
                    module_filter="api",
                    targets=[Path("services/worker/src/job.js")],
                )

    def test_repo_self_scan_succeeds_cleanly(self) -> None:
        res = static_checks.run_checks(REPO_ROOT)
        self.assertEqual(res["schema_version"], "1")
        self.assertFalse(res["metadata"]["constitution_present"])  # type: ignore[index]
        # Repo has paired specs and no constitution/PRDs; ensure no spurious constitution/spec-pairing findings.
        self.assertEqual(_findings_for(res, "spec-missing-design"), [])
        self.assertEqual(_findings_for(res, "spec-missing-spec"), [])


if __name__ == "__main__":
    unittest.main()
