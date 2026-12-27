#!/usr/bin/env python3
# Governing: ADR-0002, ADR-0016, ADR-0027, ADR-0036, ADR-0038, SPEC-0002, SPEC-0003
"""sdd summary — fast stdlib metadata, summary, and skills-table helper.

Eliminates full-corpus LLM reads in untargeted `sdd-prime`, `sdd-list`, and
`sdd-init` Step 2b by reusing the stdlib discovery and frontmatter helpers in
`graph.py`.

Invoke:
    python3 summary.py catalog [--root PATH] [--module NAME] [--format markdown|json]
    python3 summary.py skills-table [--plugin-root PATH] [--memory-file PATH] [--format markdown|json]

Exit codes:
    0  success
    2  invocation error (bad arguments, missing path, unknown module)

Requires Python 3.10+. Stdlib only.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path

# Allow direct execution (`python3 skills/sdd-graph/lib/summary.py`) as well
# as module import when `skills/sdd-graph/lib` is not yet on sys.path.
_LIB_DIR = str(Path(__file__).resolve().parent)
if _LIB_DIR not in sys.path:
    sys.path.insert(0, _LIB_DIR)

import graph  # noqa: E402

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

NON_AUTHORITATIVE_STATUSES: frozenset[str] = frozenset(
    {"superseded", "deprecated", "rejected"}
)

# Non-artifact markdown files under docs/adrs/ that must never enter catalog.
_EXCLUDED_ADR_FILES: frozenset[str] = frozenset({"0000-template.md", "README.md"})

# Inline bullet status/date lines (legacy / hand-authored artifacts).
_INLINE_STATUS_RE = re.compile(
    r"^[ \t]*[-*+][ \t]+(?:\*\*)?status(?::\*\*|\*\*:|:)[ \t]*(.+?)[ \t]*$",
    re.IGNORECASE,
)
_INLINE_DATE_RE = re.compile(
    r"^[ \t]*[-*+][ \t]+(?:\*\*)?date(?::\*\*|\*\*:|:)[ \t]*(.+?)[ \t]*$",
    re.IGNORECASE,
)

# Heading and structure patterns.
_FRONTMATTER_STRIP_RE = re.compile(r"\A---\s*\n.*?\n---\s*(?:\n|\Z)", re.DOTALL)
_LEADING_COMMENTS_RE = re.compile(r"\A(?:\s*<!--.*?-->)*\s*", re.DOTALL)
_HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
_FENCE_RE = re.compile(r"^[ \t]*(`{3,}|~{3,})")
_H1_RE = re.compile(r"^#\s+(.+?)\s*$")
_H2_RE = re.compile(r"^##\s+(.+?)\s*$")
_H3_RE = re.compile(r"^###\s+")
_REQ_RE = re.compile(r"^###\s+Requirement\s*:", re.IGNORECASE)
_SCENARIO_RE = re.compile(r"^####\s+Scenario\s*:", re.IGNORECASE)
_LIST_ITEM_RE = re.compile(r"^[ \t]*(?:[-*+]|\d+\.)[ \t]+(.+?)[ \t]*$")
_CHECKED_ITEM_RE = re.compile(r"^\[[xX]\]\s*")
_ID_NUM_RE = re.compile(r"(\d+)")
_TITLE_PREFIX_RE = re.compile(r"^(?:ADR|SPEC|PRD)-\d{4}\s*:\s*", re.IGNORECASE)
_LEADING_STATUS_RE = re.compile(r"([A-Za-z][A-Za-z0-9-]*)")
_ARTIFACT_REF_RE = re.compile(
    r"\[[\w.-]+\]/(?:ADR|SPEC|PRD)-\d{4}|(?:ADR|SPEC|PRD)-\d{4}",
    re.IGNORECASE,
)
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+(?=[A-Z\"'`(\[])")
_NON_BREAKING_ABBREV_RE = re.compile(
    r"(?:\be\.g|\bi\.e|\bvs|\betc|\bfig|\bsec|\bref|\bno|\bv\d+)\.$",
    re.IGNORECASE,
)

# Skills table parsing.
_SKILLS_HEADING_RE = re.compile(r"^###\s+SDD Skills\s*$", re.MULTILINE)
_ANY_HEADING_RE = re.compile(r"^#{1,3}\s+", re.MULTILINE)
_GFM_SEP_RE = re.compile(r"^\|[\s:|-]+\|[ \t]*$")
_UNESCAPED_PIPE_SPLIT_RE = re.compile(r"(?<!\\)\|")


# ---------------------------------------------------------------------------
# Data models
# ---------------------------------------------------------------------------


@dataclass
class ArtifactSummary:
    id: str
    kind: str  # "prd" | "adr" | "spec"
    module: str | None
    title: str
    raw_title: str
    status: str | None
    status_format: str  # "yaml-frontmatter" | "inline-bullet" | "dual-format" | "none"
    dual_format: bool
    refinement_note: str | None
    date: str | None
    superseded_by: list[str]
    path: str
    summary: str
    key_decision: str
    requirements: int = 0
    scenarios: int = 0
    open_questions: int = 0


@dataclass
class SkillRow:
    name: str
    purpose: str
    raw_row: str | None = None  # preserved verbatim when merging existing rows


@dataclass
class ExistingSkillsTable:
    header_row: str
    separator_row: str
    col_count: int
    rows: list[SkillRow]


@dataclass
class CatalogResult:
    root: str
    mode: str  # "single" | "module" | "workspace"
    module: str | None
    modules: list[str]
    counts: dict[str, dict[str, int]]
    has_status: dict[str, bool]
    authoritative: dict[str, list[dict[str, object]]]
    non_authoritative: dict[str, list[dict[str, object]]]
    warnings: list[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Status, date, and text helpers
# ---------------------------------------------------------------------------


def _strip_frontmatter(text: str) -> str:
    return _FRONTMATTER_STRIP_RE.sub("", text, count=1)


def _leading_status_word(raw: str | None) -> str | None:
    """Return the normalized leading status keyword from a status string."""
    if not raw:
        return None
    cleaned = raw.strip().strip("*`'\"").strip()
    m = _LEADING_STATUS_RE.match(cleaned)
    return m.group(1).lower() if m else None


def _extract_artifact_refs(text: str | None) -> list[str]:
    """Extract artifact IDs (including `[module]/ID`) from free text."""
    if not text:
        return []
    refs: list[str] = []
    for m in _ARTIFACT_REF_RE.finditer(text):
        token = m.group(0)
        if "/" in token:
            mod, art_id = token.split("/", 1)
            refs.append(f"{mod}/{art_id.upper()}")
        else:
            refs.append(token.upper())
    return refs


def _strip_refinement(raw: str) -> tuple[str, str | None]:
    """Split trailing parenthetical refinement note from an inline value."""
    cleaned = raw.strip()
    if "(" in cleaned:
        idx = cleaned.index("(")
        lead = cleaned[:idx].strip()
        note = cleaned[idx:].strip()
    else:
        lead = cleaned
        note = None
    # Strip optional inline markdown emphasis around the status word.
    lead = lead.strip("*` ").strip()
    return lead, note


def _scan_inline_metadata_raw(
    text: str, window: int = 30
) -> tuple[str | None, str | None, str | None, str | None]:
    """Scan up to `window` lines after the first H1 for inline Status/Date bullets.

    Returns `(status_lead, refinement_note, date, raw_status)`.
    If no H1 is found, scans the first `window` lines after frontmatter.
    Ignores fenced code blocks.
    """
    body = _strip_frontmatter(text)
    lines = body.splitlines()
    start_idx = 0
    in_fence = False
    for i, line in enumerate(lines):
        if _FENCE_RE.match(line):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        if _H1_RE.match(line):
            start_idx = i + 1
            break

    status: str | None = None
    raw_status: str | None = None
    refinement: str | None = None
    date: str | None = None
    in_fence = False
    for line in lines[start_idx : start_idx + window]:
        if _FENCE_RE.match(line):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        if status is None:
            sm = _INLINE_STATUS_RE.match(line)
            if sm:
                raw_val = sm.group(1).strip()
                lead, note = _strip_refinement(raw_val)
                if lead:
                    status = lead
                    raw_status = raw_val
                    refinement = note
        if date is None:
            dm = _INLINE_DATE_RE.match(line)
            if dm:
                val = dm.group(1).strip().strip("*` ").strip()
                if val:
                    date = val
        if status is not None and date is not None:
            break
    return status, refinement, date, raw_status


def _scan_inline_metadata(text: str, window: int = 30) -> tuple[str | None, str | None, str | None]:
    """Scan up to `window` lines after the first H1 for inline Status/Date bullets."""
    status, refinement, date, _ = _scan_inline_metadata_raw(text, window=window)
    return status, refinement, date


def extract_status_metadata(
    text: str, fm: dict[str, object]
) -> tuple[str | None, str, bool, str | None, str | None]:
    """Extract `(status, status_format, dual_format, refinement_note, date)`.

    Supports YAML frontmatter (`status:`) and H1-anchored inline bullets
    (`- **Status:** ...`, `* Status: ...`, `+ Status: ...`). Flags
    `dual_format=True` when both carry a status value. Normalizes the status
    value to its leading status keyword (e.g., `"Superseded by ADR-0002"` ->
    `"superseded"`).
    """
    yaml_status = graph._str_or_none(fm.get("status"))
    yaml_date = graph._str_or_none(fm.get("date"))
    inline_status, refinement, inline_date = _scan_inline_metadata(text)

    if yaml_status and inline_status:
        norm_yaml, yaml_note = _strip_refinement(yaml_status)
        return (
            _leading_status_word(norm_yaml),
            "dual-format",
            True,
            yaml_note or refinement,
            yaml_date or inline_date,
        )
    if yaml_status:
        norm_yaml, yaml_note = _strip_refinement(yaml_status)
        return (
            _leading_status_word(norm_yaml),
            "yaml-frontmatter",
            False,
            yaml_note,
            yaml_date or inline_date,
        )
    if inline_status:
        return (
            _leading_status_word(inline_status),
            "inline-bullet",
            False,
            refinement,
            yaml_date or inline_date,
        )
    return None, "none", False, None, yaml_date or inline_date


def _extract_superseded_by(
    text: str,
    fm: dict[str, object],
    status: str | None,
    refinement: str | None,
) -> list[str]:
    """Combine frontmatter `superseded-by` with IDs referenced in a superseded status."""
    refs = list(_as_str_list(fm.get("superseded-by")))
    if _leading_status_word(status) == "superseded":
        yaml_status = graph._str_or_none(fm.get("status"))
        if yaml_status:
            refs.extend(_extract_artifact_refs(yaml_status))
        else:
            _, _, _, raw_inline = _scan_inline_metadata_raw(text)
            refs.extend(_extract_artifact_refs(raw_inline))
        refs.extend(_extract_artifact_refs(refinement))
    return sorted(set(refs))


def _as_str_list(value: object) -> list[str]:
    if value is None:
        return []
    if isinstance(value, list):
        return [str(v).strip() for v in value if str(v).strip()]
    s = str(value).strip()
    return [s] if s else []


def _extract_section(body: str, heading_names: tuple[str, ...]) -> str:
    """Return text under the first matching `## <heading>` until the next `##` or `#`."""
    lines = body.splitlines()
    wanted = {h.lower() for h in heading_names}
    capturing = False
    in_fence = False
    out: list[str] = []
    for line in lines:
        if _FENCE_RE.match(line):
            in_fence = not in_fence
            if capturing:
                out.append(line)
            continue
        if not in_fence:
            h2 = _H2_RE.match(line)
            if h2:
                title = h2.group(1).strip().lower()
                if capturing:
                    break
                if title in wanted:
                    capturing = True
                    continue
            elif capturing and _H1_RE.match(line):
                break
        if capturing:
            out.append(line)
    return "\n".join(out)


def _extract_first_prose(body: str) -> str:
    """Fallback: extract prose paragraphs after the H1 and before any H2."""
    lines = body.splitlines()
    past_h1 = False
    in_fence = False
    out: list[str] = []
    for line in lines:
        if _FENCE_RE.match(line):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        if not past_h1 and _H1_RE.match(line):
            past_h1 = True
            continue
        if _H2_RE.match(line):
            break
        if past_h1:
            if _INLINE_STATUS_RE.match(line) or _INLINE_DATE_RE.match(line):
                continue
            out.append(line)
    return "\n".join(out)


def _line_indent(line: str) -> int:
    expanded = line.expandtabs(4)
    return len(expanded) - len(expanded.lstrip(" "))


def _collect_top_level_list_items(
    lines: list[str], start_idx: int, limit: int = 3
) -> list[str]:
    """Collect up to `limit` top-level list items starting at `start_idx`."""
    items: list[str] = []
    base_indent: int | None = None
    in_fence = False
    for raw in lines[start_idx:]:
        if _FENCE_RE.match(raw):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        stripped = raw.strip()
        if _H3_RE.match(stripped):
            break
        if not stripped:
            continue
        m = _LIST_ITEM_RE.match(raw)
        if not m:
            if items:
                break
            break
        indent = _line_indent(raw)
        if base_indent is None:
            base_indent = indent
        if indent > base_indent:
            continue
        item_text = re.sub(r"\s+", " ", m.group(1)).strip()
        if item_text:
            items.append(item_text)
            if len(items) >= limit:
                break
    return items


def _join_list_items(items: list[str]) -> str:
    """Join list items into clean prose without dangling punctuation."""
    cleaned: list[str] = []
    for item in items:
        s = item.rstrip(" ,;:")
        if not s:
            continue
        cleaned.append(s)
    if not cleaned:
        return ""
    if any(s[-1] in ".!?" for s in cleaned):
        normalized = [s if s[-1] in ".!?" else f"{s}." for s in cleaned]
        return " ".join(normalized)
    return "; ".join(cleaned) + "."


def _clean_section_prose(section: str) -> str:
    """Collect leading prose text from a section, skipping comments, fences, and subheadings.

    Handles bullet-only sections, empty sections before `### `, and colon
    lead-in sentences followed by list items.
    """
    cleaned = _HTML_COMMENT_RE.sub("", section)
    lines = cleaned.splitlines()
    paras: list[str] = []
    buf: list[str] = []
    in_fence = False

    def _finish_with_list(list_start_idx: int) -> str:
        if buf:
            paras.append(" ".join(buf))
            buf.clear()
        if not paras:
            items = _collect_top_level_list_items(lines, list_start_idx, limit=3)
            return _join_list_items(items)
        combined = re.sub(r"\s+", " ", " ".join(paras)).strip()
        if combined.endswith(":"):
            sents = _split_sentences(combined)
            if len(sents) >= 2:
                return " ".join(sents[:-1]).strip()
            items = _collect_top_level_list_items(lines, list_start_idx, limit=3)
            joined = _join_list_items(items)
            if joined:
                return f"{combined} {joined}"
            return combined.rstrip(":")
        return combined

    for idx, raw in enumerate(lines):
        if _FENCE_RE.match(raw):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        stripped = raw.strip()
        if _H3_RE.match(stripped):
            break
        if not stripped:
            if buf:
                paras.append(" ".join(buf))
                buf = []
                if len(paras) >= 2:
                    break
            continue
        if stripped.startswith("|") or stripped.startswith(">"):
            if buf:
                paras.append(" ".join(buf))
                buf = []
            continue
        if _LIST_ITEM_RE.match(raw):
            return _finish_with_list(idx)
        buf.append(stripped)
    if buf:
        paras.append(" ".join(buf))
    text = re.sub(r"\s+", " ", " ".join(paras)).strip()
    if text.endswith(":"):
        sents = _split_sentences(text)
        if len(sents) >= 2:
            text = " ".join(sents[:-1]).strip()
    return text


def _split_sentences(text: str) -> list[str]:
    if not text:
        return []
    parts = _SENTENCE_SPLIT_RE.split(text)
    merged: list[str] = []
    for part in parts:
        part = part.strip()
        if not part:
            continue
        if merged and _NON_BREAKING_ABBREV_RE.search(merged[-1]):
            merged[-1] = f"{merged[-1]} {part}"
        else:
            merged.append(part)
    return merged


def _truncate_words(text: str, max_chars: int) -> str:
    if len(text) <= max_chars:
        return text
    cut = text[:max_chars]
    space = cut.rfind(" ")
    if space > max_chars // 2:
        cut = cut[:space]
    return cut.rstrip(" ,;:-") + "…"


def _summarize(text: str, max_sentences: int = 3, max_chars: int = 420) -> tuple[str, str]:
    """Return `(summary_2_to_3_sentences, one_sentence_key_decision)`."""
    prose = _clean_section_prose(text)
    if not prose:
        return "", ""
    sentences = _split_sentences(prose)
    if not sentences:
        return "", ""
    summary = _truncate_words(" ".join(sentences[:max_sentences]), max_chars)
    first = _truncate_words(sentences[0], 140)
    return summary, first


def _count_spec_structure(body: str) -> tuple[int, int]:
    """Count `### Requirement:` and `#### Scenario:` headings outside code fences."""
    reqs = 0
    scenarios = 0
    in_fence = False
    for line in body.splitlines():
        if _FENCE_RE.match(line):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        if _REQ_RE.match(line):
            reqs += 1
        elif _SCENARIO_RE.match(line):
            scenarios += 1
    return reqs, scenarios


def _count_open_questions(body: str) -> int:
    """Count unresolved top-level list items under `## Open questions` (case-insensitive)."""
    section = _extract_section(body, ("open questions",))
    if not section:
        return 0
    count = 0
    base_indent: int | None = None
    in_fence = False
    for line in section.splitlines():
        if _FENCE_RE.match(line):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        m = _LIST_ITEM_RE.match(line)
        if not m:
            continue
        indent = _line_indent(line)
        if base_indent is None:
            base_indent = indent
        if indent > base_indent:
            continue
        item = m.group(1).strip()
        if not item:
            continue
        if _CHECKED_ITEM_RE.match(item):
            continue
        if item.startswith("~~") and item.endswith("~~"):
            continue
        item_stripped = re.sub(r"^\[ \]\s*", "", item).strip()
        if item_stripped.lower().rstrip(".") in ("none", "n/a", "no open questions"):
            continue
        count += 1
    return count


def _natural_id_key(item: ArtifactSummary) -> tuple[str, int, str]:
    m = _ID_NUM_RE.search(item.id)
    num = int(m.group(1)) if m else 0
    return (item.module or "", num, item.id)


def _display_rel_path(path: Path, root: Path) -> str:
    try:
        return str(path.resolve().relative_to(root.resolve()))
    except ValueError:
        return str(path)


def _clean_title(raw_title: str, artifact_id: str) -> str:
    if not raw_title:
        return artifact_id
    return _TITLE_PREFIX_RE.sub("", raw_title).strip() or raw_title


# ---------------------------------------------------------------------------
# Catalog discovery & rendering
# ---------------------------------------------------------------------------


def _is_inside(child: Path, parent: Path) -> bool:
    try:
        child.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def _find_enclosing_git_root(start: Path) -> Path | None:
    cur = start.resolve()
    while True:
        if (cur / ".git").exists():
            return cur
        parent = cur.parent
        if parent == cur:
            return None
        cur = parent


def _resolve_root_ancestor(root: Path) -> tuple[Path, list[graph.Module], tuple[Path, Path, Path], str | None]:
    """If `root` has no modules or artifact dirs, walk up to the enclosing git root."""
    modules = graph.detect_workspace(root)
    paths = graph._read_module_artifact_paths(root)
    if modules or any(d.is_dir() for d in paths):
        return root, modules, paths, None

    git_root = _find_enclosing_git_root(root)
    if git_root is not None and git_root != root:
        cur = root.parent
        while True:
            cand_modules = graph.detect_workspace(cur)
            cand_paths = graph._read_module_artifact_paths(cur)
            if cand_modules or any(d.is_dir() for d in cand_paths):
                note = (
                    f"No SDD artifact directories found under {root}; "
                    f"resolved ancestor root {cur}."
                )
                return cur, cand_modules, cand_paths, note
            if cur == git_root or cur.parent == cur:
                break
            cur = cur.parent
    return root, modules, paths, None


def _build_module_artifacts(
    root: Path,
    adr_dir: Path | None,
    spec_dir: Path | None,
    prd_dir: Path | None,
    module_name: str | None,
) -> tuple[list[ArtifactSummary], list[str]]:
    artifacts: list[ArtifactSummary] = []
    warnings: list[str] = []
    superseded_by_map: dict[str, set[str]] = {}

    # 1. PRDs
    prd_entries = graph.discover_prds(prd_dir) if prd_dir is not None else []
    for prd_id, path, fm in prd_entries:
        text = graph._read_text(path)
        body = _strip_frontmatter(text)
        status, status_fmt, dual, refinement, date = extract_status_metadata(text, fm)
        raw_title = graph._extract_title(body) or prd_id
        section = _extract_section(body, ("problem", "problem statement", "overview"))
        if not section:
            section = _extract_first_prose(body)
        summary, key_decision = _summarize(section)
        open_q = _count_open_questions(body)
        if dual:
            warnings.append(
                f"Dual-format status in {_display_rel_path(path, root)}: "
                "both YAML frontmatter `status:` and inline status bullet exist."
            )
        artifacts.append(
            ArtifactSummary(
                id=prd_id,
                kind="prd",
                module=module_name,
                title=_clean_title(raw_title, prd_id),
                raw_title=raw_title,
                status=status,
                status_format=status_fmt,
                dual_format=dual,
                refinement_note=refinement,
                date=date,
                superseded_by=_extract_superseded_by(text, fm, status, refinement),
                path=_display_rel_path(path, root),
                summary=summary,
                key_decision=key_decision,
                open_questions=open_q,
            )
        )

    # 2. ADRs
    adr_entries = graph.discover_adrs(adr_dir) if adr_dir is not None else []
    for adr_id, path, fm in adr_entries:
        if path.name in _EXCLUDED_ADR_FILES:
            continue
        text = graph._read_text(path)
        body = _strip_frontmatter(text)
        status, status_fmt, dual, refinement, date = extract_status_metadata(text, fm)
        raw_title = graph._extract_title(body) or adr_id
        section = _extract_section(body, ("decision outcome",))
        if not section:
            section = _extract_section(body, ("context and problem statement", "overview"))
        if not section:
            section = _extract_first_prose(body)
        summary, key_decision = _summarize(section)
        for target in _as_str_list(fm.get("supersedes")):
            superseded_by_map.setdefault(target, set()).add(adr_id)
        if dual:
            warnings.append(
                f"Dual-format status in {_display_rel_path(path, root)}: "
                "both YAML frontmatter `status:` and inline status bullet exist."
            )
        artifacts.append(
            ArtifactSummary(
                id=adr_id,
                kind="adr",
                module=module_name,
                title=_clean_title(raw_title, adr_id),
                raw_title=raw_title,
                status=status,
                status_format=status_fmt,
                dual_format=dual,
                refinement_note=refinement,
                date=date,
                superseded_by=_extract_superseded_by(text, fm, status, refinement),
                path=_display_rel_path(path, root),
                summary=summary,
                key_decision=key_decision,
            )
        )

    # 3. Specs
    spec_entries = graph.discover_specs(spec_dir) if spec_dir is not None else []
    for spec_id, path, fm in spec_entries:
        text = graph._read_text(path)
        body = _strip_frontmatter(text)
        status, status_fmt, dual, refinement, date = extract_status_metadata(text, fm)
        raw_title = graph._extract_title(body) or spec_id
        section = _extract_section(body, ("overview",))
        if not section:
            section = _extract_section(body, ("context",))
        if not section:
            section = _extract_first_prose(body)
        summary, key_decision = _summarize(section)
        reqs, scenarios = _count_spec_structure(body)
        for target in _as_str_list(fm.get("supersedes")):
            superseded_by_map.setdefault(target, set()).add(spec_id)
        if dual:
            warnings.append(
                f"Dual-format status in {_display_rel_path(path, root)}: "
                "both YAML frontmatter `status:` and inline status bullet exist."
            )
        artifacts.append(
            ArtifactSummary(
                id=spec_id,
                kind="spec",
                module=module_name,
                title=_clean_title(raw_title, spec_id),
                raw_title=raw_title,
                status=status,
                status_format=status_fmt,
                dual_format=dual,
                refinement_note=refinement,
                date=date,
                superseded_by=_extract_superseded_by(text, fm, status, refinement),
                path=_display_rel_path(path, root),
                summary=summary,
                key_decision=key_decision,
                requirements=reqs,
                scenarios=scenarios,
            )
        )

    # Merge derived `superseded-by` edges from sibling `supersedes:` declarations.
    for art in artifacts:
        derived = superseded_by_map.get(art.id)
        if derived:
            merged = sorted(set(art.superseded_by) | derived)
            art.superseded_by = merged

    return artifacts, warnings


def _root_non_overlapping_paths(
    root_paths: tuple[Path, Path, Path], modules: list[graph.Module]
) -> tuple[Path | None, Path | None, Path | None]:
    """Return root artifact dirs that do not resolve inside any discovered module dir."""
    filtered: list[Path | None] = []
    for d in root_paths:
        if any(_is_inside(d, mod.root) for mod in modules):
            filtered.append(None)
        else:
            filtered.append(d)
    return (filtered[0], filtered[1], filtered[2])


def build_catalog(root: Path, module_filter: str | None = None) -> CatalogResult:
    root = root.resolve()
    root, modules, root_paths, ancestor_note = _resolve_root_ancestor(root)

    all_artifacts: list[ArtifactSummary] = []
    warnings: list[str] = []
    if ancestor_note:
        warnings.append(ancestor_note)
    module_names: list[str] = []

    if module_filter:
        if not modules:
            raise ValueError(
                f"No workspace modules detected under {root}; omit --module or configure workspace modules."
            )
        matched = [m for m in modules if m.name == module_filter]
        if matched:
            mod = matched[0]
            mode = "module"
            module_names = [mod.name]
            all_artifacts, mod_warns = _build_module_artifacts(
                mod.root, mod.adr_dir, mod.spec_dir, mod.prd_dir, module_name=None
            )
            warnings.extend(mod_warns)
        elif module_filter == "root":
            r_adr, r_spec, r_prd = _root_non_overlapping_paths(root_paths, modules)
            root_arts, root_warns = _build_module_artifacts(
                root, r_adr, r_spec, r_prd, module_name=None
            )
            if not root_arts:
                available = ", ".join(sorted(m.name for m in modules))
                raise ValueError(
                    f"Unknown module {module_filter!r}. Available modules: {available}"
                )
            mode = "module"
            module_names = ["root"]
            all_artifacts = root_arts
            warnings.extend(root_warns)
        else:
            available = ", ".join(sorted(m.name for m in modules))
            r_adr, r_spec, r_prd = _root_non_overlapping_paths(root_paths, modules)
            root_arts, _ = _build_module_artifacts(
                root, r_adr, r_spec, r_prd, module_name="root"
            )
            if root_arts:
                available = f"root, {available}"
            raise ValueError(
                f"Unknown module {module_filter!r}. Available modules: {available}"
            )
    elif modules:
        mode = "workspace"
        r_adr, r_spec, r_prd = _root_non_overlapping_paths(root_paths, modules)
        root_arts, root_warns = _build_module_artifacts(
            root, r_adr, r_spec, r_prd, module_name="root"
        )
        if root_arts:
            module_names.append("root")
            all_artifacts.extend(root_arts)
            warnings.extend(root_warns)
        for mod in sorted(modules, key=lambda m: m.name):
            module_names.append(mod.name)
            arts, warns = _build_module_artifacts(
                root, mod.adr_dir, mod.spec_dir, mod.prd_dir, module_name=mod.name
            )
            all_artifacts.extend(arts)
            warnings.extend(warns)
    else:
        mode = "single"
        adr_dir, spec_dir, prd_dir = root_paths
        if not any(d.is_dir() for d in (adr_dir, spec_dir, prd_dir)):
            warnings.append(
                f"No SDD artifact directories found under {root} "
                f"(checked {adr_dir}, {spec_dir}, {prd_dir}). "
                "Verify --root points to the project root."
            )
        all_artifacts, mod_warns = _build_module_artifacts(
            root, adr_dir, spec_dir, prd_dir, module_name=None
        )
        warnings.extend(mod_warns)

    all_artifacts.sort(key=_natural_id_key)

    auth: dict[str, list[dict[str, object]]] = {"prds": [], "adrs": [], "specs": []}
    non_auth: dict[str, list[dict[str, object]]] = {"prds": [], "adrs": [], "specs": []}
    kind_to_bucket = {"prd": "prds", "adr": "adrs", "spec": "specs"}
    has_status: dict[str, bool] = {"prds": False, "adrs": False, "specs": False}

    for art in all_artifacts:
        bucket = kind_to_bucket[art.kind]
        if art.status:
            has_status[bucket] = True
        lead_word = _leading_status_word(art.status)
        is_non_auth = lead_word in NON_AUTHORITATIVE_STATUSES if lead_word else False
        target = non_auth[bucket] if is_non_auth else auth[bucket]
        target.append(asdict(art))

    counts = {
        k: {
            "authoritative": len(auth[k]),
            "non_authoritative": len(non_auth[k]),
        }
        for k in ("prds", "adrs", "specs")
    }

    return CatalogResult(
        root=str(root),
        mode=mode,
        module=module_filter,
        modules=module_names,
        counts=counts,
        has_status=has_status,
        authoritative=auth,
        non_authoritative=non_auth,
        warnings=warnings,
    )


def _format_status_cell(item: dict[str, object]) -> str:
    status = item.get("status")
    base = str(status) if status else "—"
    if item.get("dual_format"):
        return f"⚠ {base} (dual-format)"
    return base


def _escape_cell(text: object) -> str:
    return str(text or "").replace("|", "\\|").replace("\n", " ").strip()


def _format_prefixed_id(item: dict[str, object]) -> str:
    mod = item.get("module")
    art_id = str(item["id"])
    return f"[{mod}] {art_id}" if mod else art_id


def render_catalog_markdown(catalog: CatalogResult) -> str:
    lines: list[str] = []
    workspace = catalog.mode == "workspace"
    n_prds = catalog.counts["prds"]["authoritative"]
    n_adrs = catalog.counts["adrs"]["authoritative"]
    n_specs = catalog.counts["specs"]["authoritative"]

    summary_parts: list[str] = []
    if n_prds:
        summary_parts.append(f"{n_prds} PRDs")
    summary_parts.append(f"{n_adrs} ADRs")
    summary_parts.append(f"{n_specs} specs")
    header_line = f"Authoritative artifacts: {', '.join(summary_parts)}"
    if workspace:
        header_line += f" across {len(catalog.modules)} modules"
    lines.append(header_line + ".")
    lines.append("")

    # PRDs (omit completely when zero PRDs exist)
    auth_prds = catalog.authoritative["prds"]
    if auth_prds:
        show_status = catalog.has_status["prds"]
        lines.append("### Product Requirements Documents")
        lines.append("")
        cols = (["Module"] if workspace else []) + ["ID", "Title"] + (["Status"] if show_status else []) + ["Date", "Open Questions"]
        lines.append("| " + " | ".join(cols) + " |")
        lines.append("|" + "|".join("---" for _ in cols) + "|")
        for item in auth_prds:
            row = ([f"[{item['module']}]"] if workspace else []) + [
                str(item["id"]),
                _escape_cell(item["title"]),
            ]
            if show_status:
                row.append(_format_status_cell(item))
            row.append(_escape_cell(item.get("date") or "—"))
            row.append(str(item.get("open_questions", 0)))
            lines.append("| " + " | ".join(row) + " |")
        lines.append("")

    # ADRs
    auth_adrs = catalog.authoritative["adrs"]
    if auth_adrs:
        show_status = catalog.has_status["adrs"]
        lines.append("### Architecture Decision Records")
        lines.append("")
        cols = (["Module"] if workspace else []) + ["ID", "Title"] + (["Status"] if show_status else []) + ["Date", "Key Decision"]
        lines.append("| " + " | ".join(cols) + " |")
        lines.append("|" + "|".join("---" for _ in cols) + "|")
        for item in auth_adrs:
            row = ([f"[{item['module']}]"] if workspace else []) + [
                str(item["id"]),
                _escape_cell(item["title"]),
            ]
            if show_status:
                row.append(_format_status_cell(item))
            row.append(_escape_cell(item.get("date") or "—"))
            row.append(_escape_cell(item.get("key_decision") or ""))
            lines.append("| " + " | ".join(row) + " |")
        lines.append("")

    # Specs
    auth_specs = catalog.authoritative["specs"]
    if auth_specs:
        show_status = catalog.has_status["specs"]
        lines.append("### Specifications")
        lines.append("")
        cols = (["Module"] if workspace else []) + ["ID", "Title"] + (["Status"] if show_status else []) + ["Date", "Requirements"]
        lines.append("| " + " | ".join(cols) + " |")
        lines.append("|" + "|".join("---" for _ in cols) + "|")
        for item in auth_specs:
            reqs = item.get("requirements", 0)
            scens = item.get("scenarios", 0)
            row = ([f"[{item['module']}]"] if workspace else []) + [
                str(item["id"]),
                _escape_cell(item["title"]),
            ]
            if show_status:
                row.append(_format_status_cell(item))
            row.append(_escape_cell(item.get("date") or "—"))
            row.append(f"{reqs} requirements, {scens} scenarios")
            lines.append("| " + " | ".join(row) + " |")
        lines.append("")

    # Artifact summaries
    all_auth = auth_prds + auth_adrs + auth_specs
    if all_auth:
        lines.append("### Artifact Summaries")
        lines.append("")
        for item in all_auth:
            prefix_id = _format_prefixed_id(item)
            status = item.get("status")
            status_tag = f" ({status})" if status else ""
            if item.get("dual_format"):
                status_tag = f" (⚠ {status or 'unknown'}, dual-format)"
            lines.append(f"**{prefix_id}: {item['title']}**{status_tag}")
            summary = str(item.get("summary") or "").strip()
            if summary:
                lines.append(summary)
            if item.get("kind") == "spec":
                lines.append(
                    f"({item.get('requirements', 0)} requirements, {item.get('scenarios', 0)} scenarios)"
                )
            elif item.get("kind") == "prd" and item.get("open_questions", 0):
                lines.append(f"({item['open_questions']} open questions)")
            lines.append("")

    # Non-authoritative footer (omit when empty)
    all_non_auth = (
        catalog.non_authoritative["prds"]
        + catalog.non_authoritative["adrs"]
        + catalog.non_authoritative["specs"]
    )
    if all_non_auth:
        lines.append("### Non-Authoritative (excluded)")
        lines.append("")
        for item in all_non_auth:
            prefix_id = _format_prefixed_id(item)
            status = _leading_status_word(str(item.get("status") or ""))
            sup_by = item.get("superseded_by") or []
            if status == "superseded":
                if sup_by:
                    lines.append(
                        f"- {prefix_id}: {item['title']} → superseded by {', '.join(sup_by)}"
                    )
                else:
                    lines.append(
                        f"- {prefix_id}: {item['title']} (superseded — no replacement recorded)"
                    )
            else:
                lines.append(f"- {prefix_id}: {item['title']} ({status})")
        lines.append("")

    # Dual-format corruption warnings (omit when empty)
    if catalog.warnings:
        lines.append("### Warnings")
        lines.append("")
        for w in catalog.warnings:
            lines.append(f"- ⚠ {w}")
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


# ---------------------------------------------------------------------------
# Skills table generation & additive merge
# ---------------------------------------------------------------------------


def _derive_purpose(description: str, max_chars: int = 80) -> str:
    """First sentence of description (split on '. '), capped at 80 chars."""
    desc = re.sub(r"\s+", " ", description).strip()
    if not desc:
        return ""
    first = desc.split(". ", 1)[0].rstrip(".")
    return _truncate_words(first, max_chars)


def _load_index_order(plugin_root: Path) -> tuple[list[str], str]:
    index_path = plugin_root / "skills" / "_index.json"
    if not index_path.is_file():
        return [], "alphabetical"
    try:
        data = json.loads(index_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return [], "alphabetical"
    if not isinstance(data, dict):
        return [], "alphabetical"
    order: list[str] = []
    seen: set[str] = set()
    for group_skills in data.values():
        if not isinstance(group_skills, list):
            continue
        for name in group_skills:
            if isinstance(name, str) and name not in seen:
                order.append(name)
                seen.add(name)
    return order, "_index.json" if order else "alphabetical"


def discover_skills(plugin_root: Path) -> tuple[list[SkillRow], str]:
    """Read `skills/sdd-*/SKILL.md` frontmatter and return ordered rows."""
    skills_dir = plugin_root / "skills"
    if not skills_dir.is_dir():
        raise ValueError(f"Skills directory not found: {skills_dir}")

    found: dict[str, SkillRow] = {}
    for skill_md in sorted(skills_dir.glob("sdd-*/SKILL.md")):
        raw = graph._read_text(skill_md)
        stripped = _LEADING_COMMENTS_RE.sub("", raw)
        fm = graph.parse_frontmatter(stripped)
        name = graph._str_or_none(fm.get("name"))
        desc = graph._str_or_none(fm.get("description"))
        if not name or not desc:
            continue
        found[name] = SkillRow(name=name, purpose=_derive_purpose(desc))

    order, source = _load_index_order(plugin_root)
    ordered: list[SkillRow] = []
    used: set[str] = set()
    for name in order:
        if name in found and name not in used:
            ordered.append(found[name])
            used.add(name)
    for name in sorted(found):
        if name not in used:
            ordered.append(found[name])
    return ordered, source


def _split_gfm_cells(line: str) -> list[str]:
    """Split a pipe-delimited GFM table row into trimmed cells."""
    stripped = line.strip()
    if not (stripped.startswith("|") and stripped.endswith("|")):
        return []
    inner = stripped[1:-1]
    return [c.strip() for c in _UNESCAPED_PIPE_SPLIT_RE.split(inner)]


def _parse_existing_skills_table(memory_text: str) -> ExistingSkillsTable | None:
    """Extract existing header, separator, column count, and rows from `### SDD Skills`."""
    h = _SKILLS_HEADING_RE.search(memory_text)
    if not h:
        return None
    rest = memory_text[h.end() :]
    next_h = _ANY_HEADING_RE.search(rest)
    section = rest[: next_h.start()] if next_h else rest

    header_row: str | None = None
    separator_row: str | None = None
    col_count = 2
    pending_header: tuple[str, int] | None = None
    rows: list[SkillRow] = []

    for line in section.splitlines():
        stripped = line.strip()
        if not stripped.startswith("|"):
            continue
        if _GFM_SEP_RE.match(stripped):
            if pending_header is not None and separator_row is None:
                header_row, col_count = pending_header
                separator_row = stripped
                pending_header = None
            continue
        cells = _split_gfm_cells(stripped)
        if len(cells) < 2:
            continue
        col1 = cells[0]
        col2 = cells[1]
        clean_name = col1.strip("`").strip()
        if separator_row is None and pending_header is None:
            if clean_name.lower() == "skill":
                pending_header = (stripped, len(cells))
                continue
        if clean_name.lower() == "skill" or not clean_name:
            continue
        rows.append(SkillRow(name=clean_name, purpose=col2, raw_row=stripped))

    if header_row is None or separator_row is None:
        if not rows:
            return None
        header_row = "| Skill | Purpose |"
        separator_row = "|-------|---------|"
        col_count = 2

    return ExistingSkillsTable(
        header_row=header_row,
        separator_row=separator_row,
        col_count=col_count,
        rows=rows,
    )


def merge_skills_table(
    generated: list[SkillRow], existing: list[SkillRow]
) -> tuple[list[SkillRow], list[str]]:
    """Merge `generated` into `existing` additively, preserving custom rows."""
    if not existing:
        return list(generated), [r.name for r in generated]

    merged = list(existing)
    present = {r.name for r in merged}
    added: list[str] = []
    last_anchor_name: str | None = None

    for row in generated:
        if row.name in present:
            last_anchor_name = row.name
            continue
        insert_at = len(merged)
        if last_anchor_name is not None:
            for idx, cur in enumerate(merged):
                if cur.name == last_anchor_name:
                    insert_at = idx + 1
                    break
        merged.insert(insert_at, row)
        present.add(row.name)
        added.append(row.name)
        last_anchor_name = row.name

    return merged, added


def render_skills_table(
    rows: list[SkillRow],
    header_row: str = "| Skill | Purpose |",
    separator_row: str = "|-------|---------|",
    col_count: int = 2,
) -> str:
    lines = [header_row, separator_row]
    extra_cells = "  |" * max(0, col_count - 2)
    for row in rows:
        if row.raw_row is not None:
            lines.append(row.raw_row)
        else:
            lines.append(f"| `{row.name}` | {_escape_cell(row.purpose)} |{extra_cells}")
    return "\n".join(lines) + "\n"


def build_skills_table(
    plugin_root: Path, memory_file: Path | None = None
) -> dict[str, object]:
    plugin_root = plugin_root.resolve()
    generated, order_source = discover_skills(plugin_root)
    existing: list[SkillRow] = []
    header_row = "| Skill | Purpose |"
    separator_row = "|-------|---------|"
    col_count = 2
    if memory_file is not None and memory_file.is_file():
        parsed = _parse_existing_skills_table(graph._read_text(memory_file))
        if parsed is not None:
            existing = parsed.rows
            header_row = parsed.header_row
            separator_row = parsed.separator_row
            col_count = parsed.col_count
    merged, added = merge_skills_table(generated, existing)
    table = render_skills_table(
        merged,
        header_row=header_row,
        separator_row=separator_row,
        col_count=col_count,
    )
    return {
        "plugin_root": str(plugin_root),
        "memory_file": str(memory_file) if memory_file is not None else None,
        "order_source": order_source,
        "total": len(merged),
        "generated_count": len(generated),
        "preserved_count": len(existing),
        "added": added,
        "up_to_date": len(added) == 0,
        "skills": [{"name": r.name, "purpose": r.purpose} for r in merged],
        "table": table,
    }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="summary.py",
        description="Fast stdlib metadata, summary, and skills-table helper for agy-sdd.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    cat = sub.add_parser(
        "catalog",
        help="Summarize PRDs, ADRs, and specs with status extraction and partitioning.",
    )
    cat.add_argument("--root", default=".", help="Project or workspace root (default: .)")
    cat.add_argument("--module", default=None, help="Optional workspace module name to scope to.")
    cat.add_argument(
        "--format",
        choices=("markdown", "json"),
        default="markdown",
        help="Output format (default: markdown).",
    )

    st = sub.add_parser(
        "skills-table",
        help="Generate or additively merge the `### SDD Skills` GFM table.",
    )
    st.add_argument(
        "--plugin-root",
        default=str(Path(__file__).resolve().parents[3]),
        help="Plugin repository root containing skills/sdd-*/SKILL.md.",
    )
    st.add_argument(
        "--memory-file",
        default=None,
        help="Optional existing memory file (AGENTS.md/GEMINI.md/CLAUDE.md) for additive merge.",
    )
    st.add_argument(
        "--format",
        choices=("markdown", "json"),
        default="markdown",
        help="Output format (default: markdown).",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "catalog":
            root = Path(args.root)
            if not root.is_dir():
                print(f"error: root directory does not exist: {root}", file=sys.stderr)
                return 2
            result = build_catalog(root, module_filter=args.module)
            for w in result.warnings:
                if w.startswith("No SDD artifact directories found under ") and "Verify --root" in w:
                    print(f"warning: {w}", file=sys.stderr)
            if args.format == "json":
                print(json.dumps(asdict(result), indent=2))
            else:
                print(render_catalog_markdown(result), end="")
            return 0

        if args.command == "skills-table":
            plugin_root = Path(args.plugin_root)
            mem_file = Path(args.memory_file) if args.memory_file else None
            result = build_skills_table(plugin_root, memory_file=mem_file)
            if args.format == "json":
                print(json.dumps(result, indent=2))
            else:
                print(str(result["table"]), end="")
            return 0
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    parser.print_help(sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
