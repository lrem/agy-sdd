#!/usr/bin/env python3
"""Deterministic static checks for sdd-check and sdd-audit.

Runs in a single pass with zero third-party dependencies (stdlib Python 3.10+):
  1. Spec pairing (spec.md + design.md) — ADR-0003 / SPEC-0003
  2. PRD status gates, EARS success criteria, open questions, shipped evidence — ADR-0036 / SPEC-0037
  3. Constitution rule syntax and dangling/deprecated Governs pointers — ADR-0037
  4. Security Lint (6 regex patterns) — ADR-0018 / SPEC-0016
  5. Template Quality (5 patterns; allowlists Antigravity gstatic Tailwind URL) — ADR-0019 / SPEC-0016

Reuses workspace detection, artifact discovery, frontmatter parsing, status parsing,
section extraction, and open-question helpers from skills/sdd-graph/lib/.

Exit codes:
  0  scan completed (findings reported in payload)
  2  invocation error (bad arguments, missing root/target, unknown module)

Governing: ADR-0001, ADR-0018, ADR-0019, ADR-0023, ADR-0024, ADR-0036, ADR-0037,
           SPEC-0001, SPEC-0016, SPEC-0018, SPEC-0019
"""

from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from typing import Iterable

_GRAPH_LIB = Path(__file__).resolve().parents[2] / "sdd-graph" / "lib"
if str(_GRAPH_LIB) not in sys.path:
    sys.path.insert(0, str(_GRAPH_LIB))

import graph  # noqa: E402
import summary  # noqa: E402

SCHEMA_VERSION = "1"

# Official Antigravity generative_ui Tailwind CDN asset — exempt from Pattern 4's /dev/ heuristic.
ALLOWED_DEV_CDN_URLS: frozenset[str] = frozenset({
    "https://www.gstatic.com/antigravity/web/dev/tailwindcss.min.js",
})

VALID_PRD_STATUSES: frozenset[str] = frozenset({
    "draft",
    "client-review",
    "approved",
    "shipped",
})

VALID_CONSTITUTION_SKILLS: frozenset[str] = frozenset({
    "sdd-work",
    "sdd-respond",
    "sdd-review",
    "sdd-check",
    "sdd-status",
})

_GIT_EXCLUDED_DIRS: frozenset[str] = frozenset({
    ".git",
    ".sdd",
    "node_modules",
    "vendor",
    "__pycache__",
    ".docusaurus",
    "docs-generated",
})

_FALLBACK_EXCLUDED_DIRS: frozenset[str] = _GIT_EXCLUDED_DIRS | frozenset({
    ".venv",
    "venv",
    ".next",
    ".nuxt",
    ".tox",
    ".mypy_cache",
    ".pytest_cache",
    "build",
    "dist",
    "target",
})

_TEMPLATE_EXTS: frozenset[str] = frozenset({
    ".html",
    ".htm",
    ".tmpl",
    ".gohtml",
    ".jinja",
    ".jinja2",
    ".j2",
    ".ejs",
    ".hbs",
    ".vue",
    ".svelte",
})

_CODE_JS_EXTS: frozenset[str] = frozenset({".js", ".ts", ".jsx", ".tsx", ".mjs", ".cjs"})
_CODE_GO_EXTS: frozenset[str] = frozenset({".go"})
_CODE_PY_EXTS: frozenset[str] = frozenset({".py"})
_SRI_EXTS: frozenset[str] = _TEMPLATE_EXTS | {".jsx", ".tsx"}

_PRD_FILENAME_RE = re.compile(r"^PRD-\d{4}-[a-z0-9][a-z0-9-]*\.md$")
_ARTIFACT_ID_RE = re.compile(r"\b(?:ADR|SPEC)-\d{4}\b")
_RULE_HEAD_RE = re.compile(r"^### Rule (\d+)(?:\s*[—–-]\s*(.*))?$")
_BAD_RULE_HEAD_RE = re.compile(r"^###\s+Rule\b", re.IGNORECASE)
_FIELD_RE = re.compile(r"^\s*-\s+\*\*(.+?)\*\*\s*:\s*(.*)$")
_GOVERNS_TARGET_SPEC = r'(?:ADR-\d{4}|SPEC-\d{4}(?:\s+(?:Req\s+\d+|REQ\s+"[^"]+"))?)'
_GOVERNS_RE = re.compile(rf"^{_GOVERNS_TARGET_SPEC}(?:\s*,\s*{_GOVERNS_TARGET_SPEC})*$")
_FENCE_RE = re.compile(r"^\s*(?:```|~~~)")
_LIST_ITEM_RE = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+(.*)$")
_CHECKBOX_RE = re.compile(r"^\[([ xX])\]\s*")
_LEADING_LABEL_RE = re.compile(r"^(?:\*\*[^*]+\*\*|[A-Z]{1,5}-\d+)\s*[:—–-]\s*")
_ISO_DATE_RE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
_OWNER_RE = re.compile(r"(?:@[a-zA-Z0-9_-]+|\bowner\s*:|\bresolved\s+by\b)", re.IGNORECASE)
_NAME_DATE_OWNER_RE = re.compile(
    r"(?:\(\s*[A-Z][a-zA-Z0-9._-]+\s*,\s*\d{4}-\d{2}-\d{2}\s*\)|\b[A-Z][a-zA-Z0-9._-]+\s*,\s*\d{4}-\d{2}-\d{2}\b)"
)
_OPEN_TBD_OR_DUE_RE = re.compile(r"(?:\bTBD\b|\b(?:due|by)\s+\d{4}-\d{2}-\d{2}\b)", re.IGNORECASE)
_CRITERION_LABEL_RE = re.compile(r"\b(?:SC|CR|REQ|C)[-\s]?\d+\b|\bCriterion\s+\d+\b", re.IGNORECASE)
_WORD_TOKEN_RE = re.compile(r"\b[a-z][a-z0-9_-]{2,}\b")
_CRITERION_STOPWORDS: frozenset[str] = frozenset({
    "the", "and", "for", "not", "are", "but", "all", "any", "can", "has", "had", "was",
    "one", "our", "out", "per", "via", "may", "use", "set", "get", "run",
    "shall", "must", "should", "will", "would", "system", "when", "while", "where",
    "then", "than", "that", "this", "with", "from", "into", "have", "been", "were",
    "they", "them", "their", "there", "each", "more", "most", "some", "such", "only",
    "also", "both", "very", "allow", "users", "user", "verified", "waived", "waiver",
    "evidence", "passed", "commit",
})
_EVIDENCE_COLON_RE = re.compile(
    r"\b(?:verified|waived|waiver|passed|evidence|test|tests|run)\s*:\s*([^\n.;)]+)",
    re.IGNORECASE,
)
_EVIDENCE_DIRECT_RE = re.compile(
    r"(?:\b(?:verified|waived)\s+(?:in|by|on|via)\s+(?!(?:none|no|tbd|todo|pending|missing|unverified|false|n/?a)\b)\S+"
    r"|https?://\S+"
    r"|\bPR\s*#\d+"
    r"|\bcommit\s+[0-9a-f]{7,40}\b"
    r"|\b[a-zA-Z0-9_./-]+::[a-zA-Z0-9_]+)",
    re.IGNORECASE,
)
_PLACEHOLDER_EVIDENCE_RE = re.compile(
    r"^(?:tbd|todo|n/?a|na|none|no|pending|missing|unverified|false|placeholder|\.\.\.|[-—–])\.?$",
    re.IGNORECASE,
)

# EARS patterns (case-insensitive)
_EARS_UBIQUITOUS_RE = re.compile(r"\b(?:the\s+\S.*|system)\b.*\bshall\b", re.IGNORECASE)
_EARS_EVENT_RE = re.compile(r"^when\b.*\bshall\b", re.IGNORECASE)
_EARS_STATE_RE = re.compile(r"^while\b.*\bshall\b", re.IGNORECASE)
_EARS_UNWANTED_RE = re.compile(r"^if\b.*\bthen\b.*\bshall\b", re.IGNORECASE)
_EARS_OPTIONAL_RE = re.compile(r"^where\b.*\bshall\b", re.IGNORECASE)
_EARS_COMPLEX_RE = re.compile(r"\b(?:while|where|when|if)\b.*\bshall\b", re.IGNORECASE)

# Constitution config parsing
_SDD_CONFIG_HEAD_RE = re.compile(r"^###\s+SDD\s+Configuration\s*$", re.IGNORECASE)
_CONSTITUTION_SUBHEAD_RE = re.compile(r"^####\s+Constitution\s*$", re.IGNORECASE)
_CONFIG_KV_RE = re.compile(r"^\s*-\s+\*\*(.+?)\*\*\s*:\s*`?([^`\n]+?)`?\s*$")

# Security Lint regexes (ADR-0018)
_GO_UNBOUNDED_BODY_RE = re.compile(r"\b(?:io|ioutil)\.ReadAll\s*\(\s*r\.Body\b")
_JS_REQ_ON_DATA_RE = re.compile(r"\breq\.on\s*\(\s*['\"]data['\"]")
_JS_BODY_PARSER_RE = re.compile(r"\b(?:express|bodyParser)\.(?:json|urlencoded|text|raw)\s*\(([^)]*)\)")
_JS_BODY_LIMIT_OPT_RE = re.compile(r"\blimit\s*:", re.IGNORECASE)
_PY_WEB_IMPORT_RE = re.compile(r"^\s*(?:import|from)\s+(?:django|flask|fastapi|starlette)\b", re.MULTILINE)
_PY_DJANGO_FLASK_IMPORT_RE = re.compile(r"^\s*(?:import|from)\s+(?:django|flask)\b", re.MULTILINE)
_PY_REQ_BODY_RE = re.compile(r"\brequest\.(?:body|data)\b")
_GO_TEMPLATE_HTML_RE = re.compile(r"\btemplate\.HTML\s*\(")
_REACT_DANGEROUS_HTML_RE = re.compile(r"\bdangerouslySetInnerHTML\b")
_JINJA_SAFE_RE = re.compile(r"\|\s*safe\b|\{%\s*autoescape\s+false\s*%\}")
_GO_USER_REDIRECT_RE = re.compile(
    r"\bhttp\.Redirect\s*\([^)]*(?:r\.URL\.Query|r\.FormValue|r\.PostFormValue)"
)
_JS_USER_REDIRECT_RE = re.compile(
    r"\bres\.redirect\s*\([^)]*\breq\.(?:query|body|params)\b"
)
_PY_USER_REDIRECT_RE = re.compile(
    r"\b(?:redirect|HttpResponseRedirect)\s*\([^)]*\brequest\.(?:GET|POST|args|form)\s*[\[(.]"
)
_GO_ROUTE_RE = re.compile(
    r"\b(?:http\.HandleFunc|mux\.Handle(?:Func)?|\brouter\.(?:GET|POST|PUT|DELETE|PATCH))\s*\("
)
_AUTH_MIDDLEWARE_RE = re.compile(
    r"(?:"
    r"(?<!\.)\bauth\b(?!\.)"
    r"|\b(?:requireAuth|requireLogin|authRequired|loginRequired|authMiddleware|withAuth|"
    r"authenticate|authenticated|isAuthenticated|verifyToken|verifyJwt|verifySession|"
    r"jwtAuth|jwtMiddleware|sessionAuth|protectedRoute|ensureAuth|mustAuth|checkAuth)\b"
    r"|\bauth\.(?:Require\w*|Middleware\w*|Wrap\w*|Protect\w*|Guard\w*|Check\w*|Verify\w*)\b"
    r"|\bmiddleware\.(?:Auth|Require|JWT|Session|Login)\w*\b"
    r")",
    re.IGNORECASE,
)
_JS_ROUTE_RE = re.compile(
    r"\b(?:app|router)\.(?:get|post|put|delete|patch)\s*\(\s*['\"][^'\"]+['\"]\s*,"
)
_PY_VIEW_RE = re.compile(r"^\s*def\s+\w+\s*\(\s*request\b")
_PY_AUTH_GUARD_RE = re.compile(
    r"(?:@login_required|@permission_required|@auth|IsAuthenticated)", re.IGNORECASE
)
_PUBLIC_COMMENT_RE = re.compile(r"(?://|#)\s*Public\s*:")
_INNER_HTML_ASSIGN_RE = re.compile(r"\.innerHTML\s*(?:\+?=)(?!=)")
_SCRIPT_TAG_RE = re.compile(r"<script\b([^>]*)>", re.IGNORECASE)
_SCRIPT_BLOCK_RE = re.compile(r"<script\b([^>]*)>(.*?)</script>", re.IGNORECASE | re.DOTALL)
_LINK_TAG_RE = re.compile(r"<link\b([^>]*)>", re.IGNORECASE)
_FORM_BLOCK_RE = re.compile(r"<form\b([^>]*)>(.*?)</form>", re.IGNORECASE | re.DOTALL)
_FORM_FIELD_RE = re.compile(r"<(?:input|select|textarea)\b([^>]*)>", re.IGNORECASE)
_ATTR_RE = re.compile(r"""\b([a-zA-Z_:][a-zA-Z0-9_.:-]*)\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'=<>`]+))""")
_NAV_RE = re.compile(r"""<nav\b|\brole\s*=\s*["']navigation["']""", re.IGNORECASE)
_PARTIAL_INCLUDE_RE = re.compile(
    r"""\{\{\s*template\b|\{%\s*(?:include|extends)\b|<%-\s*include\b|\{\{>""",
    re.IGNORECASE,
)
_DEV_CDN_HINT_RE = re.compile(r"(?:cdn\.tailwindcss\.com|unpkg\.com|/dev/|/debug/)", re.IGNORECASE)
_URL_ATTR_RE = re.compile(r"""\b(?:src|href)\s*=\s*["'](https?://[^"']+)["']""", re.IGNORECASE)

_JS_FRAMEWORK_MARKERS: dict[str, re.Pattern[str]] = {
    "HTMX": re.compile(r"""htmx\.org|\bhx-(?:get|post|put|delete|patch|swap|target)\s*=""", re.IGNORECASE),
    "Alpine.js": re.compile(r"""alpinejs|\bx-(?:data|bind|on|show|if|model)\s*=""", re.IGNORECASE),
    "Hyperscript": re.compile(r"""hyperscript\.org|\b_=["']on\b""", re.IGNORECASE),
    "React": re.compile(r"""\breact\.|\bReactDOM\b|from\s+["']react["']""", re.IGNORECASE),
    "jQuery": re.compile(r"""\bjquery\b|\$\(\s*(?:document|function)\b""", re.IGNORECASE),
    "Vue": re.compile(r"""\bvue(?:\.min)?\.js|\bv-(?:bind|model|if|for|on)\s*=""", re.IGNORECASE),
    "Stimulus": re.compile(r"""\bstimulus\b|\bdata-controller\s*=""", re.IGNORECASE),
}

_SEVERITY_ORDER = {"CRITICAL": 0, "WARNING": 1, "INFO": 2}


@dataclass(frozen=True)
class Finding:
    severity: str
    category: str
    rule: str
    message: str
    source: str
    location: str
    module: str | None = None


def _rel(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return path.as_posix()


def _is_test_file(path: Path) -> bool:
    name = path.name
    return (
        name.startswith("test_") and name.endswith(".py")
        or name.endswith("_test.py")
        or name.endswith("_test.go")
        or name.endswith(".test.js")
        or name.endswith(".test.ts")
        or name.endswith(".test.jsx")
        or name.endswith(".test.tsx")
        or name.endswith(".spec.js")
        or name.endswith(".spec.ts")
        or name.endswith(".spec.jsx")
        or name.endswith(".spec.tsx")
    )


def _read_text_safe(path: Path) -> str | None:
    try:
        raw = path.read_bytes()
    except OSError:
        return None
    if graph._looks_binary(raw[:4096]):
        return None
    return raw.decode("utf-8", errors="ignore")


def _extract_attrs(attr_str: str) -> dict[str, str]:
    attrs: dict[str, str] = {}
    for m in _ATTR_RE.finditer(attr_str):
        key = m.group(1).lower()
        val = m.group(2) if m.group(2) is not None else (m.group(3) if m.group(3) is not None else (m.group(4) or ""))
        attrs[key] = val.strip()
    return attrs


def _line_number_at(text: str, offset: int) -> int:
    return text.count("\n", 0, max(0, offset)) + 1


def _strip_single_line_comment(line: str, ext: str) -> bool:
    stripped = line.lstrip()
    if ext in _CODE_PY_EXTS:
        return stripped.startswith("#")
    if ext in (_CODE_GO_EXTS | _CODE_JS_EXTS):
        return stripped.startswith("//")
    return False


def _is_ears_criterion(criterion: str) -> bool:
    text = _CHECKBOX_RE.sub("", criterion).strip()
    text = _LEADING_LABEL_RE.sub("", text).strip()
    return bool(
        _EARS_UNWANTED_RE.search(text)
        or _EARS_EVENT_RE.search(text)
        or _EARS_STATE_RE.search(text)
        or _EARS_OPTIONAL_RE.search(text)
        or _EARS_UBIQUITOUS_RE.search(text)
        or _EARS_COMPLEX_RE.search(text)
    )


def _extract_top_level_bullets(section_text: str) -> list[str]:
    items: list[str] = []
    base_indent: int | None = None
    in_fence = False
    for line in section_text.splitlines():
        if _FENCE_RE.match(line):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        m = _LIST_ITEM_RE.match(line)
        if not m:
            continue
        indent = len(line) - len(line.lstrip(" \t"))
        if base_indent is None:
            base_indent = indent
        if indent > base_indent:
            continue
        item = m.group(1).strip()
        if item:
            items.append(item)
    return items


def _count_unresolved_open_questions(body: str) -> int:
    section = summary._extract_section(body, ("open questions",))
    if not section:
        return 0
    unresolved = 0
    for item in _extract_top_level_bullets(section):
        if _CHECKBOX_RE.match(item) and item[1] in ("x", "X"):
            continue
        if item.startswith("~~") and item.endswith("~~"):
            continue
        stripped = _CHECKBOX_RE.sub("", item).strip()
        if stripped.lower().rstrip(".") in ("none", "n/a", "no open questions"):
            continue
        if _OWNER_RE.search(stripped) and _ISO_DATE_RE.search(stripped):
            if not _OPEN_TBD_OR_DUE_RE.search(stripped):
                continue
        if _NAME_DATE_OWNER_RE.search(stripped) and not _OPEN_TBD_OR_DUE_RE.search(stripped):
            continue
        unresolved += 1
    return unresolved


def _criterion_tokens(text: str) -> set[str]:
    return {t for t in _WORD_TOKEN_RE.findall(text.lower()) if t not in _CRITERION_STOPWORDS}


def _extract_criterion_labels(text: str) -> set[str]:
    return {re.sub(r"[\s-]+", "", m.group(0)).upper() for m in _CRITERION_LABEL_RE.finditer(text)}


def _has_concrete_evidence(text: str) -> bool:
    """Return True if `text` contains a real evidence/waiver reference (rejecting placeholders)."""
    for m in _EVIDENCE_COLON_RE.finditer(text):
        val = m.group(1).strip().strip("`'\"[]")
        if not val:
            continue
        first_word = val.split()[0].rstrip(".,;:")
        if _PLACEHOLDER_EVIDENCE_RE.match(val) or _PLACEHOLDER_EVIDENCE_RE.match(first_word):
            continue
        return True
    return bool(_EVIDENCE_DIRECT_RE.search(text))


def _match_evidence_to_criteria(criteria: list[str], evidence_lines: list[str]) -> set[int]:
    """Return 0-based indices of criteria covered by inline or `## Evidence` references.

    Rules:
    - Inline evidence/waiver always covers that criterion.
    - Labeled criteria (e.g., `SC-1`) ONLY match evidence carrying the same label.
    - Labeled evidence lines ONLY apply to criteria carrying that same label.
    - Unlabeled evidence lines score against ALL unlabeled criteria (including already-covered
      ones) and apply ONLY to their single best match — if that best match is already covered,
      the spare line is discarded rather than spilling over onto another criterion.
    """
    covered: set[int] = set()
    crit_labels = [_extract_criterion_labels(c) for c in criteria]
    ev_labels = [_extract_criterion_labels(e) for e in evidence_lines]

    for ci, criterion in enumerate(criteria):
        if _has_concrete_evidence(criterion):
            covered.add(ci)

    # Pass 1: strict label-to-label matching.
    for ci, c_lbls in enumerate(crit_labels):
        if ci in covered or not c_lbls:
            continue
        for ei, e_lbls in enumerate(ev_labels):
            if e_lbls and (c_lbls & e_lbls):
                covered.add(ci)
                break

    # Pass 2: each unlabeled evidence line maps strictly to its single best-matching unlabeled criterion.
    crit_tokens = [_criterion_tokens(c) for c in criteria]
    for ei, ev_line in enumerate(evidence_lines):
        if ev_labels[ei]:
            continue
        e_tokens = _criterion_tokens(ev_line)
        if not e_tokens:
            continue
        best_score: tuple[float, int, int] | None = None
        best_ci: int | None = None
        for ci in range(len(criteria)):
            if crit_labels[ci]:
                continue
            c_tokens = crit_tokens[ci]
            if not c_tokens:
                continue
            shared = len(c_tokens & e_tokens)
            if shared >= 3 or (len(c_tokens) >= 2 and shared * 2 >= len(c_tokens)):
                score = (shared / len(c_tokens), shared, -ci)
                if best_score is None or score > best_score:
                    best_score = score
                    best_ci = ci
        if best_ci is not None:
            covered.add(best_ci)

    return covered


def _raw_prd_status(text: str, fm: dict[str, object]) -> str | None:
    yaml_status = graph._str_or_none(fm.get("status"))
    if yaml_status is not None:
        return yaml_status.strip().lower()
    inline_status, _, _ = summary._scan_inline_metadata(text)
    if inline_status is not None:
        return inline_status.strip().lower()
    return None


def _resolve_constitution_config(
    module_root: Path,
    project_root: Path,
    override_path: Path | None,
) -> tuple[bool, Path]:
    if override_path is not None:
        resolved = override_path if override_path.is_absolute() else (project_root / override_path)
        return True, resolved

    def _parse_mem(root: Path) -> tuple[bool | None, str | None]:
        for mem_file in graph._memory_files(root):
            text = _read_text_safe(mem_file)
            if not text:
                continue
            in_sdd = False
            in_const = False
            enabled: bool | None = None
            path_val: str | None = None
            for line in text.splitlines():
                if _SDD_CONFIG_HEAD_RE.match(line.strip()):
                    in_sdd = True
                    in_const = False
                    continue
                if in_sdd and (
                    (line.startswith("## ") and not line.startswith("### "))
                    or (line.startswith("### ") and not line.startswith("#### "))
                ):
                    in_sdd = False
                    in_const = False
                    continue
                if in_sdd and _CONSTITUTION_SUBHEAD_RE.match(line.strip()):
                    in_const = True
                    continue
                if in_const and line.startswith("#"):
                    in_const = False
                    continue
                if in_const:
                    m = _CONFIG_KV_RE.match(line)
                    if not m:
                        continue
                    key = m.group(1).strip().lower()
                    val = m.group(2).strip()
                    if key == "enabled":
                        enabled = val.lower() in ("true", "yes", "1", "on")
                    elif key == "path" and val:
                        path_val = val
            if enabled is not None or path_val is not None:
                return enabled, path_val
        return None, None

    mod_enabled, mod_path = _parse_mem(module_root)
    root_enabled, root_path = (None, None)
    if module_root.resolve() != project_root.resolve():
        root_enabled, root_path = _parse_mem(project_root)

    enabled = mod_enabled if mod_enabled is not None else (root_enabled if root_enabled is not None else True)
    rel_path = mod_path or root_path or "docs/constitution.md"
    return enabled, (module_root / rel_path)


def check_spec_pairing(
    spec_dir: Path,
    root: Path,
    module_name: str | None,
) -> list[Finding]:
    findings: list[Finding] = []
    if not spec_dir.is_dir():
        return findings
    for child in sorted(spec_dir.iterdir()):
        if not child.is_dir() or child.name.startswith("."):
            continue
        has_spec = (child / "spec.md").is_file()
        has_design = (child / "design.md").is_file()
        if has_spec and not has_design:
            spec_rel = _rel(child / "spec.md", root)
            findings.append(Finding(
                severity="WARNING",
                category="Code vs. Spec",
                rule="spec-missing-design",
                message=(
                    f"Unpaired spec artifact: {spec_rel} exists but design.md is missing. "
                    "Per ADR-0003, spec.md and design.md are a paired unit."
                ),
                source="ADR-0003",
                location=spec_rel,
                module=module_name,
            ))
        elif has_design and not has_spec:
            design_rel = _rel(child / "design.md", root)
            findings.append(Finding(
                severity="WARNING",
                category="Code vs. Spec",
                rule="spec-missing-spec",
                message=(
                    f"Unpaired spec artifact: {design_rel} exists but spec.md is missing. "
                    "Per ADR-0003, spec.md and design.md are a paired unit."
                ),
                source="ADR-0003",
                location=design_rel,
                module=module_name,
            ))
    return findings


def check_prds(
    prd_dir: Path | None,
    spec_dir: Path | None,
    known_design_ids: set[str],
    known_spec_ids: set[str],
    root: Path,
    module_name: str | None,
) -> tuple[list[Finding], bool, int]:
    findings: list[Finding] = []

    # ADR-0036: PRDs must never live inside the spec directory.
    if spec_dir is not None and spec_dir.is_dir():
        for misplaced in sorted(spec_dir.rglob("PRD-*.md")):
            if misplaced.is_file():
                rel = _rel(misplaced, root)
                findings.append(Finding(
                    severity="WARNING",
                    category="PRD Compliance",
                    rule="prd-misplaced-in-specs",
                    message=(
                        f"PRD file {rel} is located inside the spec directory. "
                        "Per ADR-0036, PRDs live under docs/prds/, not alongside specs."
                    ),
                    source="ADR-0036",
                    location=rel,
                    module=module_name,
                ))

    if prd_dir is None or not prd_dir.is_dir():
        return findings, False, 0

    prd_files = sorted(
        p for p in prd_dir.iterdir()
        if p.is_file()
        and p.suffix.lower() == ".md"
        and not p.name.startswith(".")
        and p.name.lower() not in ("readme.md", "index.md")
    )
    if not prd_files:
        return findings, False, 0

    for path in prd_files:
        rel = _rel(path, root)
        id_match = re.match(r"^(PRD-\d{4})", path.name)
        prd_id = id_match.group(1) if id_match else path.stem

        if not _PRD_FILENAME_RE.match(path.name):
            findings.append(Finding(
                severity="WARNING",
                category="PRD Compliance",
                rule="prd-invalid-filename",
                message=(
                    f"PRD filename `{path.name}` does not match `PRD-XXXX-slug.md` (ADR-0036)."
                ),
                source=prd_id,
                location=rel,
                module=module_name,
            ))

        text = _read_text_safe(path)
        if text is None:
            continue
        fm = graph.parse_frontmatter(text)
        body = summary._strip_frontmatter(text)
        raw_status = _raw_prd_status(text, fm)

        if raw_status not in VALID_PRD_STATUSES:
            findings.append(Finding(
                severity="WARNING",
                category="PRD Compliance",
                rule="prd-invalid-status",
                message=(
                    f"PRD {prd_id} declares unknown status `{raw_status or 'missing'}`. "
                    "Per SPEC-0037 the gates are draft -> client-review -> approved -> shipped."
                ),
                source=prd_id,
                location=rel,
                module=module_name,
            ))

        # EARS success criteria check
        criteria_section = summary._extract_section(body, ("success criteria",))
        criteria = _extract_top_level_bullets(criteria_section) if criteria_section else []
        for criterion in criteria:
            if not _is_ears_criterion(criterion):
                findings.append(Finding(
                    severity="WARNING",
                    category="PRD Compliance",
                    rule="prd-non-ears-criterion",
                    message=(
                        f'PRD {prd_id} success criterion is not EARS-shaped: "{criterion}". '
                        "Use a `shall` clause with an EARS pattern (The/When/While/If-then/Where)."
                    ),
                    source=prd_id,
                    location=rel,
                    module=module_name,
                ))

        resolved_targets: list[str] = []
        if raw_status in ("approved", "shipped"):
            governs_raw = summary._as_str_list(fm.get("governs"))
            resolved_targets = [
                tid for item in governs_raw for tid in _ARTIFACT_ID_RE.findall(item.upper())
                if tid in known_design_ids
            ]
            if not resolved_targets:
                findings.append(Finding(
                    severity="WARNING",
                    category="PRD Compliance",
                    rule="prd-committed-no-governs",
                    message=(
                        f"PRD {prd_id} is `{raw_status}` but governs no existing ADR or spec."
                    ),
                    source=prd_id,
                    location=rel,
                    module=module_name,
                ))

            unresolved_q = _count_unresolved_open_questions(body)
            if unresolved_q > 0:
                findings.append(Finding(
                    severity="WARNING",
                    category="PRD Compliance",
                    rule="prd-unresolved-open-questions",
                    message=(
                        f"PRD {prd_id} is `{raw_status}` with {unresolved_q} unresolved open question(s)."
                    ),
                    source=prd_id,
                    location=rel,
                    module=module_name,
                ))

        if raw_status == "shipped":
            if not any(tid in known_spec_ids for tid in resolved_targets):
                findings.append(Finding(
                    severity="CRITICAL",
                    category="PRD Compliance",
                    rule="prd-shipped-no-spec",
                    message=(
                        f"PRD {prd_id} is shipped but governs no existing spec "
                        "(SPEC-0037 requires at least one governed spec)."
                    ),
                    source=prd_id,
                    location=rel,
                    module=module_name,
                ))
            if not criteria:
                findings.append(Finding(
                    severity="CRITICAL",
                    category="PRD Compliance",
                    rule="prd-shipped-unmet-criteria",
                    message=(
                        f"PRD {prd_id} is shipped but defines no success criteria under "
                        "`## Success criteria` (SPEC-0037)."
                    ),
                    source=prd_id,
                    location=rel,
                    module=module_name,
                ))
            else:
                evidence_section = summary._extract_section(
                    body, ("evidence", "shipped evidence", "verification")
                ).strip()
                evidence_lines = [
                    cleaned
                    for ln in evidence_section.splitlines()
                    if (cleaned := re.sub(r"^\s*(?:[-*+]|\d+[.)])\s*", "", ln).strip())
                    and not _PLACEHOLDER_EVIDENCE_RE.match(cleaned)
                    and _has_concrete_evidence(cleaned)
                ]
                covered_indices = _match_evidence_to_criteria(criteria, evidence_lines)
                for ci, criterion in enumerate(criteria):
                    if ci in covered_indices:
                        continue
                    findings.append(Finding(
                        severity="CRITICAL",
                        category="PRD Compliance",
                        rule="prd-shipped-unmet-criteria",
                        message=(
                            f'PRD {prd_id} is shipped but criterion "{criterion}" has no met evidence '
                            "and no waiver (SPEC-0037)."
                        ),
                        source=prd_id,
                        location=rel,
                        module=module_name,
                    ))

    return findings, True, len(prd_files)


def check_constitution(
    constitution_path: Path,
    enabled: bool,
    artifact_statuses: dict[str, str | None],
    root: Path,
    module_name: str | None,
) -> tuple[list[Finding], bool, list[dict[str, object]]]:
    if not enabled or not constitution_path.is_file():
        return [], False, []

    rel = _rel(constitution_path, root)
    text = _read_text_safe(constitution_path)
    if text is None:
        return [Finding(
            severity="WARNING",
            category="Constitution vs. Design",
            rule="constitution-unreadable",
            message=f"{rel} could not be read as UTF-8 text.",
            source="ADR-0037",
            location=rel,
            module=module_name,
        )], True, []

    findings: list[Finding] = []
    rules_with_governs: list[dict[str, object]] = []
    lines = text.splitlines()

    for idx, line in enumerate(lines, start=1):
        if line.lstrip().startswith("```"):
            findings.append(Finding(
                severity="WARNING",
                category="Constitution vs. Design",
                rule="constitution-fenced-code",
                message=(
                    f"{rel}:{idx} contains a fenced code block; a constitution holds decisions, "
                    "not procedures or commands (ADR-0037)."
                ),
                source="ADR-0037",
                location=f"{rel}:{idx}",
                module=module_name,
            ))
            break

    first_h2 = next((i for i, line in enumerate(lines, start=1) if line.startswith("## ") and not line.startswith("### ")), None)
    rules_line = next((i for i, line in enumerate(lines, start=1) if line.strip() == "## Rules"), None)
    if rules_line is None:
        findings.append(Finding(
            severity="WARNING",
            category="Constitution vs. Design",
            rule="constitution-missing-rules-heading",
            message=f"{rel} has no `## Rules` section, so no skill can apply it.",
            source="ADR-0037",
            location=rel,
            module=module_name,
        ))
        return findings, True, rules_with_governs

    if first_h2 is not None and first_h2 != rules_line:
        findings.append(Finding(
            severity="WARNING",
            category="Constitution vs. Design",
            rule="constitution-missing-rules-heading",
            message=f"{rel}:{rules_line} `## Rules` MUST be the first `##` section after the title (ADR-0037).",
            source="ADR-0037",
            location=f"{rel}:{rules_line}",
            module=module_name,
        ))

    numbers: dict[int, int] = {}
    current: dict[str, object] | None = None

    def _close_rule(rule: dict[str, object] | None) -> None:
        if rule is None:
            return
        if rule["retired"]:
            return
        if not rule["decision"]:
            findings.append(Finding(
                severity="WARNING",
                category="Constitution vs. Design",
                rule="constitution-missing-decision",
                message=(
                    f"Rule {rule['num']} ({rule['title'] or 'untitled'}) has no "
                    "`- **Decision**:` line, so it can never be applied."
                ),
                source="ADR-0037",
                location=f"{rel}:{rule['line']}",
                module=module_name,
            ))
        existing_targets: list[str] = []
        governs_entries: list[tuple[int, list[str]]] = list(rule["governs_entries"])  # type: ignore[arg-type]
        for g_line, ids in governs_entries:
            for target_id in ids:
                if target_id not in artifact_statuses:
                    findings.append(Finding(
                        severity="WARNING",
                        category="Constitution vs. Design",
                        rule="constitution-dangling-governs",
                        message=(
                            f"Rule {rule['num']} points at {target_id}, "
                            "which is not in this repo's design records."
                        ),
                        source=target_id,
                        location=f"{rel}:{g_line}",
                        module=module_name,
                    ))
                else:
                    status = artifact_statuses[target_id]
                    if status in ("deprecated", "superseded"):
                        findings.append(Finding(
                            severity="WARNING",
                            category="Constitution vs. Design",
                            rule="constitution-stale-governs",
                            message=(
                                f"Rule {rule['num']} cites {target_id} ({status}); "
                                "the rule needs a decision."
                            ),
                            source=target_id,
                            location=f"{rel}:{g_line}",
                            module=module_name,
                        ))
                    else:
                        existing_targets.append(target_id)
        if existing_targets:
            rules_with_governs.append({
                "rule": rule["num"],
                "title": rule["title"],
                "decision": rule["decision"],
                "governs": rule["governs"],
                "targets": existing_targets,
                "location": f"{rel}:{rule['line']}",
                "module": module_name,
            })

    for offset, line in enumerate(lines, start=1):
        head = _RULE_HEAD_RE.match(line)
        if head:
            _close_rule(current)
            num = int(head.group(1))
            title = (head.group(2) or "").strip()
            if num < 1:
                findings.append(Finding(
                    severity="WARNING",
                    category="Constitution vs. Design",
                    rule="constitution-malformed-rule",
                    message=f"Rule heading `{line.strip()}` must use a positive integer rule number.",
                    source="ADR-0037",
                    location=f"{rel}:{offset}",
                    module=module_name,
                ))
            if num in numbers:
                findings.append(Finding(
                    severity="WARNING",
                    category="Constitution vs. Design",
                    rule="constitution-duplicate-rule",
                    message=(
                        f"Rule {num} already defined at line {numbers[num]}; rule numbers MUST be unique."
                    ),
                    source="ADR-0037",
                    location=f"{rel}:{offset}",
                    module=module_name,
                ))
            else:
                numbers[num] = offset
            current = {
                "num": num,
                "title": title,
                "line": offset,
                "decision": "",
                "governs": "",
                "governs_entries": [],
                "retired": False,
            }
            continue

        if _BAD_RULE_HEAD_RE.match(line):
            findings.append(Finding(
                severity="WARNING",
                category="Constitution vs. Design",
                rule="constitution-malformed-rule",
                message=(
                    f"Rule heading `{line.strip()}` does not match `### Rule N — Title` with a positive integer N."
                ),
                source="ADR-0037",
                location=f"{rel}:{offset}",
                module=module_name,
            ))
            continue

        if current is None:
            continue
        if line.startswith("## ") and not line.startswith("### "):
            _close_rule(current)
            current = None
            continue

        fm_match = _FIELD_RE.match(line)
        if not fm_match:
            continue
        name = fm_match.group(1).strip().lower()
        value = fm_match.group(2).strip()
        if name == "decision":
            current["decision"] = value
        elif name == "status":
            low = value.lower()
            current["retired"] = low == "retired"
            if low not in ("retired", "active"):
                findings.append(Finding(
                    severity="WARNING",
                    category="Constitution vs. Design",
                    rule="constitution-invalid-status",
                    message=(
                        f"Rule {current['num']} Status MUST be `retired` or `active` (or omitted), got `{value}`."
                    ),
                    source="ADR-0037",
                    location=f"{rel}:{offset}",
                    module=module_name,
                ))
        elif name == "applies to":
            wanted = [part.strip().lower() for part in value.split(",") if part.strip()]
            if not wanted:
                findings.append(Finding(
                    severity="WARNING",
                    category="Constitution vs. Design",
                    rule="constitution-invalid-applies-to",
                    message=f"Rule {current['num']} `Applies to` is empty; omit the field to mean all skills.",
                    source="ADR-0037",
                    location=f"{rel}:{offset}",
                    module=module_name,
                ))
            else:
                unknown = [p for p in wanted if p not in VALID_CONSTITUTION_SKILLS]
                if unknown:
                    findings.append(Finding(
                        severity="WARNING",
                        category="Constitution vs. Design",
                        rule="constitution-invalid-applies-to",
                        message=(
                            f"Rule {current['num']} `Applies to` names unknown skill(s): "
                            f"{', '.join(unknown)}."
                        ),
                        source="ADR-0037",
                        location=f"{rel}:{offset}",
                        module=module_name,
                    ))
        elif name == "governs":
            current["governs"] = value
            if not value or not _GOVERNS_RE.match(value):
                findings.append(Finding(
                    severity="WARNING",
                    category="Constitution vs. Design",
                    rule="constitution-invalid-governs",
                    message=(
                        f"Rule {current['num']} `Governs` must name an ADR-XXXX or SPEC-XXXX Req N "
                        f"(optionally both), got `{value}`."
                    ),
                    source="ADR-0037",
                    location=f"{rel}:{offset}",
                    module=module_name,
                ))
            else:
                ids = _ARTIFACT_ID_RE.findall(value)
                current["governs_entries"].append((offset, ids))  # type: ignore[union-attr]

    _close_rule(current)
    return findings, True, rules_with_governs


def _collect_source_files(
    scan_root: Path,
    explicit_target: bool,
    excluded_subtrees: tuple[Path, ...] = (),
) -> list[Path]:
    if scan_root.is_file():
        return [scan_root]
    if not scan_root.is_dir():
        return []
    resolved_root = scan_root.resolve()
    resolved_excludes = tuple(p.resolve() for p in excluded_subtrees)

    def _is_excluded(path: Path, excluded_dirs: frozenset[str]) -> bool:
        rp = path.resolve()
        if any(summary._is_inside(rp, ex) for ex in resolved_excludes):
            return True
        try:
            rel_parts = rp.relative_to(resolved_root).parts
        except ValueError:
            rel_parts = rp.parts
        if any(part in excluded_dirs for part in rel_parts[:-1]):
            return True
        if not explicit_target and _is_test_file(rp):
            return True
        return False

    # Prefer `git ls-files` so `.gitignore` rules are respected while keeping tracked files in build/target.
    try:
        git_check = subprocess.run(
            ["git", "-C", str(resolved_root), "rev-parse", "--is-inside-work-tree"],
            capture_output=True,
            text=True,
            check=False,
        )
        if git_check.returncode == 0 and git_check.stdout.strip() == "true":
            ls_proc = subprocess.run(
                ["git", "-C", str(resolved_root), "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
                capture_output=True,
                check=False,
            )
            if ls_proc.returncode == 0:
                out: list[Path] = []
                for raw in ls_proc.stdout.split(b"\x00"):
                    if not raw:
                        continue
                    p = resolved_root / raw.decode("utf-8", errors="surrogateescape")
                    if not p.is_file():
                        continue
                    if _is_excluded(p, _GIT_EXCLUDED_DIRS):
                        continue
                    out.append(p)
                return sorted(out)
    except OSError:
        pass

    out = []
    for dirpath, dirnames, filenames in os.walk(resolved_root):
        dp = Path(dirpath)
        keep_dirs: list[str] = []
        for d in sorted(dirnames):
            if d in _FALLBACK_EXCLUDED_DIRS:
                continue
            cand = (dp / d).resolve()
            if any(summary._is_inside(cand, ex) for ex in resolved_excludes):
                continue
            keep_dirs.append(d)
        dirnames[:] = keep_dirs
        for fname in sorted(filenames):
            p = dp / fname
            if _is_excluded(p, _FALLBACK_EXCLUDED_DIRS):
                continue
            out.append(p)
    return out


def _collect_call_handler_part(lines: list[str], line_idx_0: int, paren_col: int, max_lines: int = 12) -> str:
    """Collect a call expression starting at `paren_col` ('(') and return text after the first top-level comma."""
    chunk = "\n".join(lines[line_idx_0:min(len(lines), line_idx_0 + max_lines)])
    depth = 0
    in_quote: str | None = None
    escaped = False
    comma_idx: int | None = None
    for i in range(paren_col, len(chunk)):
        ch = chunk[i]
        if in_quote is not None:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == in_quote:
                in_quote = None
            continue
        if ch in ('"', "'", "`"):
            in_quote = ch
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                if comma_idx is not None:
                    return chunk[comma_idx + 1:i]
                return ""
        elif ch == "," and depth == 1 and comma_idx is None:
            comma_idx = i
    if comma_idx is not None:
        return chunk[comma_idx + 1:]
    return ""


def _has_public_comment(lines: list[str], line_idx_0: int) -> bool:
    start = max(0, line_idx_0 - 2)
    return any(_PUBLIC_COMMENT_RE.search(lines[i]) for i in range(start, line_idx_0 + 1))


def check_security_lint(
    files: Iterable[Path],
    root: Path,
    module_name: str | None,
) -> list[Finding]:
    findings: list[Finding] = []
    for path in files:
        ext = path.suffix.lower()
        if ext not in (_CODE_GO_EXTS | _CODE_JS_EXTS | _CODE_PY_EXTS | _TEMPLATE_EXTS):
            continue
        text = _read_text_safe(path)
        if text is None:
            continue
        rel = _rel(path, root)
        lines = text.splitlines()

        has_go_max_bytes = ext in _CODE_GO_EXTS and "MaxBytesReader" in text
        is_py_web = ext in _CODE_PY_EXTS and bool(_PY_WEB_IMPORT_RE.search(text))
        is_py_django_flask = ext in _CODE_PY_EXTS and bool(_PY_DJANGO_FLASK_IMPORT_RE.search(text))
        has_py_body_limit = ext in _CODE_PY_EXTS and (
            "DATA_UPLOAD_MAX_MEMORY_SIZE" in text or "MAX_CONTENT_LENGTH" in text
        )

        # Pattern 1, 2, 3, 4, 5 line-level checks
        for idx0, line in enumerate(lines):
            lineno = idx0 + 1
            is_comment = _strip_single_line_comment(line, ext)

            # Pattern 1 — Unbounded body read
            if not is_comment:
                if ext in _CODE_GO_EXTS and _GO_UNBOUNDED_BODY_RE.search(line) and not has_go_max_bytes:
                    findings.append(Finding(
                        severity="WARNING",
                        category="Security Lint",
                        rule="security-unbounded-body",
                        message=(
                            "Unbounded body read: `ReadAll(r.Body)` without `http.MaxBytesReader`. "
                            "Wrap the body with `http.MaxBytesReader` before reading."
                        ),
                        source="ADR-0018",
                        location=f"{rel}:{lineno}",
                        module=module_name,
                    ))
                elif ext in _CODE_JS_EXTS:
                    for bp_match in _JS_BODY_PARSER_RE.finditer(line):
                        if not _JS_BODY_LIMIT_OPT_RE.search(bp_match.group(1)):
                            findings.append(Finding(
                                severity="WARNING",
                                category="Security Lint",
                                rule="security-unbounded-body",
                                message=(
                                    "Unbounded body read: body-parser/express middleware without a `limit` option. "
                                    "Pass `{ limit: '1mb' }` or appropriate cap."
                                ),
                                source="ADR-0018",
                                location=f"{rel}:{lineno}",
                                module=module_name,
                            ))
                    if _JS_REQ_ON_DATA_RE.search(line):
                        window = "\n".join(lines[idx0:min(len(lines), idx0 + 8)])
                        if not re.search(r"\b(?:length|size|bytes|maxBytes|limit)\b", window, re.IGNORECASE):
                            findings.append(Finding(
                                severity="WARNING",
                                category="Security Lint",
                                rule="security-unbounded-body",
                                message=(
                                    "Unbounded body read: `req.on('data', ...)` without a visible size limit check."
                                ),
                                source="ADR-0018",
                                location=f"{rel}:{lineno}",
                                module=module_name,
                            ))
                elif is_py_web and not has_py_body_limit and _PY_REQ_BODY_RE.search(line):
                    findings.append(Finding(
                        severity="WARNING",
                        category="Security Lint",
                        rule="security-unbounded-body",
                        message=(
                            "Unbounded body read: accessing `request.body`/`request.data` without "
                            "`DATA_UPLOAD_MAX_MEMORY_SIZE` or `MAX_CONTENT_LENGTH`."
                        ),
                        source="ADR-0018",
                        location=f"{rel}:{lineno}",
                        module=module_name,
                    ))

            # Pattern 2 — Template safety bypass
            if not is_comment:
                if ext in _CODE_GO_EXTS and _GO_TEMPLATE_HTML_RE.search(line):
                    findings.append(Finding(
                        severity="WARNING",
                        category="Security Lint",
                        rule="security-template-bypass",
                        message=(
                            "Template safety bypass: `template.HTML(...)` disables auto-escaping. "
                            "Sanitize input with a trusted library first."
                        ),
                        source="ADR-0018",
                        location=f"{rel}:{lineno}",
                        module=module_name,
                    ))
                elif ext in _CODE_JS_EXTS and _REACT_DANGEROUS_HTML_RE.search(line):
                    findings.append(Finding(
                        severity="WARNING",
                        category="Security Lint",
                        rule="security-template-bypass",
                        message=(
                            "Template safety bypass: `dangerouslySetInnerHTML` bypasses escaping. "
                            "Sanitize HTML with a trusted library before rendering."
                        ),
                        source="ADR-0018",
                        location=f"{rel}:{lineno}",
                        module=module_name,
                    ))
                elif ext in _TEMPLATE_EXTS and _JINJA_SAFE_RE.search(line):
                    findings.append(Finding(
                        severity="WARNING",
                        category="Security Lint",
                        rule="security-template-bypass",
                        message=(
                            "Template safety bypass: `|safe` or `autoescape false` disables escaping. "
                            "Sanitize untrusted content before bypassing escaping."
                        ),
                        source="ADR-0018",
                        location=f"{rel}:{lineno}",
                        module=module_name,
                    ))

            # Pattern 3 — User-controlled redirect
            if not is_comment:
                if (
                    (ext in _CODE_GO_EXTS and _GO_USER_REDIRECT_RE.search(line))
                    or (ext in _CODE_JS_EXTS and _JS_USER_REDIRECT_RE.search(line))
                    or (ext in _CODE_PY_EXTS and _PY_USER_REDIRECT_RE.search(line))
                ):
                    findings.append(Finding(
                        severity="WARNING",
                        category="Security Lint",
                        rule="security-user-redirect",
                        message=(
                            "User-controlled redirect: validate redirect target against an allowlist "
                            "instead of passing raw request parameters."
                        ),
                        source="ADR-0018",
                        location=f"{rel}:{lineno}",
                        module=module_name,
                    ))

            # Pattern 4 — Missing auth middleware
            if not is_comment:
                if ext in _CODE_GO_EXTS:
                    go_route = _GO_ROUTE_RE.search(line)
                    if go_route:
                        handler_part = _collect_call_handler_part(lines, idx0, go_route.end() - 1)
                        if not _AUTH_MIDDLEWARE_RE.search(handler_part) and not _has_public_comment(lines, idx0):
                            findings.append(Finding(
                                severity="WARNING",
                                category="Security Lint",
                                rule="security-missing-auth",
                                message=(
                                    "Missing auth middleware on route registration. Add auth middleware "
                                    "or annotate with `// Public: [justification]`."
                                ),
                                source="ADR-0018",
                                location=f"{rel}:{lineno}",
                                module=module_name,
                            ))
                elif ext in _CODE_JS_EXTS:
                    js_route = _JS_ROUTE_RE.search(line)
                    if js_route:
                        open_paren = line.find("(", js_route.start())
                        handler_part = _collect_call_handler_part(lines, idx0, open_paren) if open_paren >= 0 else ""
                        # Strip inline callback body so references like `db.auth()` inside the handler do not exempt it.
                        sig_part = handler_part.split("{", 1)[0]
                        if not _AUTH_MIDDLEWARE_RE.search(sig_part) and not _has_public_comment(lines, idx0):
                            findings.append(Finding(
                                severity="WARNING",
                                category="Security Lint",
                                rule="security-missing-auth",
                                message=(
                                    "Missing auth middleware on route handler. Add auth middleware "
                                    "or annotate with `// Public: [justification]`."
                                ),
                                source="ADR-0018",
                                location=f"{rel}:{lineno}",
                                module=module_name,
                            ))
                elif is_py_django_flask and _PY_VIEW_RE.search(line):
                    preceding = "\n".join(lines[max(0, idx0 - 5):idx0])
                    if not _PY_AUTH_GUARD_RE.search(preceding) and not _has_public_comment(lines, idx0):
                        findings.append(Finding(
                            severity="WARNING",
                            category="Security Lint",
                            rule="security-missing-auth",
                            message=(
                                "Missing auth decorator on view function. Add `@login_required`/"
                                "`@permission_required` or annotate with `# Public: [justification]`."
                            ),
                            source="ADR-0018",
                            location=f"{rel}:{lineno}",
                            module=module_name,
                        ))

            # Pattern 5 — DOM injection
            if (
                not is_comment
                and ext in (_CODE_JS_EXTS | _TEMPLATE_EXTS)
                and _INNER_HTML_ASSIGN_RE.search(line)
            ):
                findings.append(Finding(
                    severity="WARNING",
                    category="Security Lint",
                    rule="security-dom-injection",
                    message=(
                        "DOM injection: `.innerHTML` assignment bypasses escaping. "
                        "Prefer `textContent` or sanitize with DOMPurify."
                    ),
                    source="ADR-0018",
                    location=f"{rel}:{lineno}",
                    module=module_name,
                ))

        # Pattern 6 — CDN without SRI
        if ext in _SRI_EXTS:
            for m in _SCRIPT_TAG_RE.finditer(text):
                attrs = _extract_attrs(m.group(1))
                src = attrs.get("src", "")
                if src.startswith(("http://", "https://")) and "integrity" not in attrs:
                    lineno = _line_number_at(text, m.start())
                    findings.append(Finding(
                        severity="WARNING",
                        category="Security Lint",
                        rule="security-cdn-no-sri",
                        message=(
                            f"CDN without SRI: external script `{src}` is missing an `integrity` attribute. "
                            "Add `integrity` and `crossorigin` attributes."
                        ),
                        source="ADR-0018",
                        location=f"{rel}:{lineno}",
                        module=module_name,
                    ))
            for m in _LINK_TAG_RE.finditer(text):
                attrs = _extract_attrs(m.group(1))
                rel_attr = attrs.get("rel", "").lower()
                href = attrs.get("href", "")
                if (
                    "stylesheet" in rel_attr.split()
                    and href.startswith(("http://", "https://"))
                    and "integrity" not in attrs
                ):
                    lineno = _line_number_at(text, m.start())
                    findings.append(Finding(
                        severity="WARNING",
                        category="Security Lint",
                        rule="security-cdn-no-sri",
                        message=(
                            f"CDN without SRI: external stylesheet `{href}` is missing an `integrity` attribute. "
                            "Add `integrity` and `crossorigin` attributes."
                        ),
                        source="ADR-0018",
                        location=f"{rel}:{lineno}",
                        module=module_name,
                    ))

    return findings


def check_template_quality(
    files: Iterable[Path],
    root: Path,
    module_name: str | None,
) -> list[Finding]:
    findings: list[Finding] = []
    file_list = list(files)
    template_files = [p for p in file_list if p.suffix.lower() in _TEMPLATE_EXTS]
    framework_files = [p for p in file_list if p.suffix.lower() in (_TEMPLATE_EXTS | _CODE_JS_EXTS)]
    if not template_files and not framework_files:
        return findings

    inline_scripts: dict[str, list[str]] = {}
    form_signatures: dict[str, list[str]] = {}
    nav_files_without_partial: list[str] = []
    framework_hits: dict[str, set[str]] = {}

    for path in template_files:
        text = _read_text_safe(path)
        if text is None:
            continue
        rel = _rel(path, root)

        # Pattern 1 — Duplicate inline <script>
        for m in _SCRIPT_BLOCK_RE.finditer(text):
            attrs = _extract_attrs(m.group(1))
            if "src" in attrs:
                continue
            body = re.sub(r"\s+", " ", m.group(2)).strip()
            if len(body) < 30:
                continue
            lineno = _line_number_at(text, m.start())
            inline_scripts.setdefault(body, []).append(f"{rel}:{lineno}")

        # Pattern 2 — Duplicate <form> structure
        for m in _FORM_BLOCK_RE.finditer(text):
            form_attrs = _extract_attrs(m.group(1))
            action = form_attrs.get("action", "")
            fields: list[tuple[str, str]] = []
            for fm in _FORM_FIELD_RE.finditer(m.group(2)):
                fa = _extract_attrs(fm.group(1))
                fname = fa.get("name", "")
                ftype = fa.get("type", "text").lower()
                if fname:
                    fields.append((fname, ftype))
            if len(fields) >= 2:
                sig = f"action={action}|fields={','.join(f'{n}:{t}' for n, t in sorted(fields))}"
                lineno = _line_number_at(text, m.start())
                form_signatures.setdefault(sig, []).append(f"{rel}:{lineno}")

        # Pattern 3 — Duplicate <nav> without partial/include
        if _NAV_RE.search(text):
            m = _NAV_RE.search(text)
            lineno = _line_number_at(text, m.start()) if m else 1
            if not _PARTIAL_INCLUDE_RE.search(text):
                nav_files_without_partial.append(f"{rel}:{lineno}")

        # Pattern 4 — Dev-only CDN URLs (with Antigravity generative_ui allowlist)
        for m in _URL_ATTR_RE.finditer(text):
            url = m.group(1).strip()
            if url in ALLOWED_DEV_CDN_URLS:
                continue
            if _DEV_CDN_HINT_RE.search(url):
                lineno = _line_number_at(text, m.start())
                findings.append(Finding(
                    severity="WARNING",
                    category="Template Quality",
                    rule="template-dev-cdn",
                    message=(
                        f"Dev-only CDN detected: `{url}`. Replace with a production build "
                        "(bundler, CLI tool, or self-hosted asset)."
                    ),
                    source="ADR-0019",
                    location=f"{rel}:{lineno}",
                    module=module_name,
                ))

    # Pattern 5 — Multiple JS interaction frameworks across templates and JS/TS/JSX/TSX files
    for path in framework_files:
        text = _read_text_safe(path)
        if text is None:
            continue
        rel = _rel(path, root)
        for fw_name, fw_re in _JS_FRAMEWORK_MARKERS.items():
            if fw_re.search(text):
                framework_hits.setdefault(fw_name, set()).add(rel)

    for locs in inline_scripts.values():
        if len(locs) >= 2:
            findings.append(Finding(
                severity="WARNING",
                category="Template Quality",
                rule="template-duplicate-script",
                message=(
                    f"Duplicate inline script detected in {', '.join(locs)}. "
                    "Extract to a shared JavaScript file or template partial."
                ),
                source="ADR-0019",
                location=locs[0],
                module=module_name,
            ))

    for locs in form_signatures.values():
        if len(locs) >= 2:
            findings.append(Finding(
                severity="INFO",
                category="Template Quality",
                rule="template-duplicate-form",
                message=(
                    f"Similar form structure found in {', '.join(locs)}. "
                    "Consider extracting to a shared form partial or component."
                ),
                source="ADR-0019",
                location=locs[0],
                module=module_name,
            ))

    if len(nav_files_without_partial) >= 2:
        findings.append(Finding(
            severity="WARNING",
            category="Template Quality",
            rule="template-duplicate-nav",
            message=(
                f"Navigation markup appears in multiple templates without a shared partial: "
                f"{', '.join(nav_files_without_partial)}. Extract to a shared partial/include."
            ),
            source="ADR-0019",
            location=nav_files_without_partial[0],
            module=module_name,
        ))

    if len(framework_hits) >= 2:
        fw_names = sorted(framework_hits)
        all_files = sorted({f for files_set in framework_hits.values() for f in files_set})
        findings.append(Finding(
            severity="INFO",
            category="Template Quality",
            rule="template-multiple-js-frameworks",
            message=(
                f"Multiple JS interaction frameworks detected: {', '.join(fw_names)}. "
                "Consider an ADR to document the rationale or consolidate."
            ),
            source="ADR-0019",
            location=all_files[0],
            module=module_name,
        ))

    return findings


def _scan_unit(
    project_root: Path,
    unit_root: Path,
    module_name: str | None,
    adr_dir: Path | None,
    spec_dir: Path | None,
    prd_dir: Path | None,
    targets: list[Path],
    constitution_override: Path | None,
    excluded_subtrees: tuple[Path, ...] = (),
) -> tuple[list[Finding], dict[str, object]]:
    findings: list[Finding] = []

    adrs = graph.discover_adrs(adr_dir) if adr_dir is not None else []
    specs = graph.discover_specs(spec_dir) if spec_dir is not None else []
    artifact_statuses: dict[str, str | None] = {}
    known_spec_ids: set[str] = set()
    for aid, apath, fm in adrs:
        txt = _read_text_safe(apath) or ""
        status, *_ = summary.extract_status_metadata(txt, fm)
        artifact_statuses[aid] = status
    for sid, spath, fm in specs:
        txt = _read_text_safe(spath) or ""
        status, *_ = summary.extract_status_metadata(txt, fm)
        artifact_statuses[sid] = status
        known_spec_ids.add(sid)

    # 1. Spec pairing
    if spec_dir is not None:
        findings.extend(check_spec_pairing(spec_dir, project_root, module_name))

    # 2. PRD compliance
    prd_findings, prd_present, prd_count = check_prds(
        prd_dir, spec_dir, set(artifact_statuses), known_spec_ids, project_root, module_name
    )
    findings.extend(prd_findings)

    # 3. Constitution syntax & pointers
    enabled, const_path = _resolve_constitution_config(unit_root, project_root, constitution_override)
    const_findings, const_present, rules_with_governs = check_constitution(
        const_path, enabled, artifact_statuses, project_root, module_name
    )
    findings.extend(const_findings)

    # 4 & 5. Security Lint and Template Quality
    explicit_target = bool(targets)
    if targets:
        scan_files: list[Path] = []
        seen: set[Path] = set()
        for t in targets:
            for f in _collect_source_files(t, explicit_target=True, excluded_subtrees=excluded_subtrees):
                rf = f.resolve()
                if rf not in seen:
                    seen.add(rf)
                    scan_files.append(f)
    else:
        scan_files = _collect_source_files(
            unit_root, explicit_target=False, excluded_subtrees=excluded_subtrees
        )

    findings.extend(check_security_lint(scan_files, project_root, module_name))
    findings.extend(check_template_quality(scan_files, project_root, module_name))

    meta: dict[str, object] = {
        "adrs_count": len(adrs),
        "specs_count": len(specs),
        "prds_count": prd_count,
        "prd_dir_present": prd_present,
        "has_prd_findings": bool(prd_findings),
        "constitution_present": const_present,
        "constitution_path": _rel(const_path, project_root) if const_present else None,
        "constitution_rules_with_governs": rules_with_governs,
        "files_scanned": len(scan_files),
    }
    return findings, meta


def run_checks(
    root: Path,
    targets: list[Path] | None = None,
    module_filter: str | None = None,
    adr_dir_override: Path | None = None,
    spec_dir_override: Path | None = None,
    prd_dir_override: Path | None = None,
    constitution_override: Path | None = None,
) -> dict[str, object]:
    project_root = root.resolve()
    resolved_targets: list[Path] = []
    for t in (targets or []):
        rt = (t if t.is_absolute() else (project_root / t)).resolve()
        if not rt.exists():
            raise ValueError(f"Target not found: {t}")
        resolved_targets.append(rt)

    modules = graph.detect_workspace(project_root)
    all_findings: list[Finding] = []
    rules_with_governs: list[dict[str, object]] = []
    total_adrs = 0
    total_specs = 0
    total_prds = 0
    total_files = 0
    any_prd_dir = False
    any_prd_findings = False
    any_constitution = False
    module_meta: dict[str, dict[str, object]] = {}

    if modules:
        root_paths = graph._read_module_artifact_paths(project_root)
        r_adr, r_spec, r_prd = summary._root_non_overlapping_paths(root_paths, modules)
        mod_roots = tuple(m.root.resolve() for m in modules)

        # Build candidate scan units: root (excluding submodule subtrees) + discovered modules.
        unit_defs: list[tuple[str, Path, Path | None, Path | None, Path | None, tuple[Path, ...]]] = [
            ("root", project_root, adr_dir_override or r_adr, spec_dir_override or r_spec, prd_dir_override or r_prd, mod_roots),
        ]
        for mod in modules:
            m_adr, m_spec, m_prd = graph._read_module_artifact_paths(mod.root)
            unit_defs.append(
                (mod.name, mod.root.resolve(), adr_dir_override or m_adr, spec_dir_override or m_spec, prd_dir_override or m_prd, ())
            )

        if module_filter:
            selected_units = [u for u in unit_defs if u[0] == module_filter]
            if not selected_units:
                available = ", ".join(u[0] for u in unit_defs)
                raise ValueError(f"Unknown module `{module_filter}` (available: {available})")
        else:
            selected_units = unit_defs

        # Map each resolved target to matching unit(s); error if any target belongs to no unit in scope.
        unit_targets: dict[str, list[Path]] = {u[0]: [] for u in selected_units}
        if resolved_targets:
            for t in resolved_targets:
                matched_any = False
                for uname, uroot, _, _, _, uexcludes in selected_units:
                    if uname == "root":
                        # Target belongs to root only if inside project_root and outside every submodule root.
                        if summary._is_inside(t, uroot) and not any(summary._is_inside(t, ex) for ex in uexcludes):
                            unit_targets[uname].append(t)
                            matched_any = True
                        elif any(summary._is_inside(u, t) for u in (uroot,)):
                            # Target is an ancestor containing project_root.
                            unit_targets[uname].append(uroot)
                            matched_any = True
                    else:
                        if summary._is_inside(t, uroot):
                            unit_targets[uname].append(t)
                            matched_any = True
                        elif summary._is_inside(uroot, t):
                            unit_targets[uname].append(uroot)
                            matched_any = True
                if not matched_any:
                    raise ValueError(f"Target `{t}` does not belong to any module in scope.")

        for uname, uroot, u_adr, u_spec, u_prd, uexcludes in selected_units:
            if resolved_targets and not unit_targets[uname]:
                continue
            f_list, meta = _scan_unit(
                project_root=project_root,
                unit_root=uroot,
                module_name=uname if not module_filter else None,
                adr_dir=u_adr,
                spec_dir=u_spec,
                prd_dir=u_prd,
                targets=unit_targets[uname],
                constitution_override=constitution_override,
                excluded_subtrees=uexcludes,
            )
            all_findings.extend(f_list)
            total_adrs += int(meta["adrs_count"])  # type: ignore[arg-type]
            total_specs += int(meta["specs_count"])  # type: ignore[arg-type]
            total_prds += int(meta["prds_count"])  # type: ignore[arg-type]
            total_files += int(meta["files_scanned"])  # type: ignore[arg-type]
            any_prd_dir = any_prd_dir or bool(meta["prd_dir_present"])
            any_prd_findings = any_prd_findings or bool(meta["has_prd_findings"])
            any_constitution = any_constitution or bool(meta["constitution_present"])
            rules_with_governs.extend(meta["constitution_rules_with_governs"])  # type: ignore[arg-type]
            module_meta[uname] = meta
    else:
        adr_d, spec_d, prd_d = graph._read_module_artifact_paths(project_root)
        f_list, meta = _scan_unit(
            project_root=project_root,
            unit_root=project_root,
            module_name=None,
            adr_dir=adr_dir_override or adr_d,
            spec_dir=spec_dir_override or spec_d,
            prd_dir=prd_dir_override or prd_d,
            targets=resolved_targets,
            constitution_override=constitution_override,
        )
        all_findings.extend(f_list)
        total_adrs = int(meta["adrs_count"])  # type: ignore[arg-type]
        total_specs = int(meta["specs_count"])  # type: ignore[arg-type]
        total_prds = int(meta["prds_count"])  # type: ignore[arg-type]
        total_files = int(meta["files_scanned"])  # type: ignore[arg-type]
        any_prd_dir = bool(meta["prd_dir_present"])
        any_prd_findings = bool(meta["has_prd_findings"])
        any_constitution = bool(meta["constitution_present"])
        rules_with_governs = list(meta["constitution_rules_with_governs"])  # type: ignore[arg-type]

    all_findings.sort(
        key=lambda f: (_SEVERITY_ORDER.get(f.severity, 9), f.category, f.module or "", f.location, f.rule)
    )

    by_severity = {"CRITICAL": 0, "WARNING": 0, "INFO": 0}
    by_category: dict[str, int] = {}
    for f in all_findings:
        by_severity[f.severity] = by_severity.get(f.severity, 0) + 1
        by_category[f.category] = by_category.get(f.category, 0) + 1

    metadata: dict[str, object] = {
        "adrs_count": total_adrs,
        "specs_count": total_specs,
        "prds_count": total_prds,
        "prd_dir_present": any_prd_dir,
        "has_prd_findings": any_prd_findings,
        "constitution_present": any_constitution,
        "constitution_rules_with_governs": rules_with_governs,
        "files_scanned": total_files,
        "allowlisted_dev_cdn_urls": sorted(ALLOWED_DEV_CDN_URLS),
    }
    if modules and not module_filter:
        metadata["modules"] = module_meta

    return {
        "schema_version": SCHEMA_VERSION,
        "root": project_root.as_posix(),
        "summary": {
            "total": len(all_findings),
            "critical": by_severity["CRITICAL"],
            "warning": by_severity["WARNING"],
            "info": by_severity["INFO"],
            "by_category": dict(sorted(by_category.items())),
        },
        "findings": [asdict(f) for f in all_findings],
        "metadata": metadata,
    }


def render_markdown(payload: dict[str, object]) -> str:
    summary_data = payload["summary"]  # type: ignore[assignment]
    findings: list[dict[str, object]] = payload["findings"]  # type: ignore[assignment]
    meta: dict[str, object] = payload["metadata"]  # type: ignore[assignment]

    lines = [
        "## Static Checks",
        "",
        (
            f"Scanned {meta['files_scanned']} source files, {meta['adrs_count']} ADRs, "
            f"{meta['specs_count']} specs"
            + (f", {meta['prds_count']} PRDs" if meta["prd_dir_present"] else "")
            + f". Found {summary_data['total']} finding(s) "  # type: ignore[index]
            f"({summary_data['critical']} critical, {summary_data['warning']} warning, "  # type: ignore[index]
            f"{summary_data['info']} info)."  # type: ignore[index]
        ),
        "",
    ]

    if not findings:
        lines.append("No deterministic static check findings.")
        return "\n".join(lines)

    has_module = any(f.get("module") for f in findings)
    if has_module:
        lines.append("| Module | Severity | Category | Rule | Finding | Source | Location |")
        lines.append("|--------|----------|----------|------|---------|--------|----------|")
        for f in findings:
            msg = str(f["message"]).replace("|", "\\|")
            lines.append(
                f"| [{f.get('module') or ''}] | [{f['severity']}] | {f['category']} | "
                f"`{f['rule']}` | {msg} | {f['source']} | {f['location']} |"
            )
    else:
        lines.append("| Severity | Category | Rule | Finding | Source | Location |")
        lines.append("|----------|----------|------|---------|--------|----------|")
        for f in findings:
            msg = str(f["message"]).replace("|", "\\|")
            lines.append(
                f"| [{f['severity']}] | {f['category']} | "
                f"`{f['rule']}` | {msg} | {f['source']} | {f['location']} |"
            )

    return "\n".join(lines)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="static_checks",
        description="Deterministic static checks for sdd-check and sdd-audit (stdlib Python).",
    )
    parser.add_argument("--root", default=".", help="Project root directory (default: cwd)")
    parser.add_argument(
        "--target",
        action="append",
        default=[],
        help="Optional target file or directory (repeatable) to scope Security Lint and Template Quality scans",
    )
    parser.add_argument("--module", default=None, help="Scope checks to a single workspace module")
    parser.add_argument("--adr-dir", default=None, help="Override ADR directory")
    parser.add_argument("--spec-dir", default=None, help="Override spec directory")
    parser.add_argument("--prd-dir", default=None, help="Override PRD directory")
    parser.add_argument("--constitution", default=None, help="Override constitution file path")
    parser.add_argument(
        "--format",
        choices=("json", "markdown"),
        default="json",
        help="Output format (default: json)",
    )
    parser.add_argument("--json", action="store_true", help="Alias for --format json")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    root = Path(args.root)
    if not root.is_dir():
        print(f"error: root directory does not exist: {root}", file=sys.stderr)
        return 2

    def _opt_path(raw: str | None) -> Path | None:
        if not raw:
            return None
        p = Path(raw)
        return p if p.is_absolute() else (root.resolve() / p)

    try:
        payload = run_checks(
            root=root,
            targets=[Path(t) for t in args.target],
            module_filter=args.module,
            adr_dir_override=_opt_path(args.adr_dir),
            spec_dir_override=_opt_path(args.spec_dir),
            prd_dir_override=_opt_path(args.prd_dir),
            constitution_override=_opt_path(args.constitution),
        )
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    fmt = "json" if args.json else args.format
    if fmt == "json":
        print(json.dumps(payload, indent=2, sort_keys=True))
    else:
        print(render_markdown(payload))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
