#!/usr/bin/env python3
# Governing: ADR-0025 (Tracker Issues as Fourth qmd Collection), ADR-0026 (Tiered Index Freshness), SPEC-0019 REQ "Tracker Sync Layer"
"""Normalize tracker issue JSON into shared .sdd/issues/{id}.md and _meta.json.

Resolves the cache root against the primary worktree via `--git-dir` /
`--git-common-dir` (using `core.worktree` when inside a linked worktree of a
git submodule, or `--show-toplevel` when not in a linked worktree) so linked
git worktrees share one Tier 4 cache without placing `.sdd/` inside
`.git/modules/...` for git submodules.
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

SPEC_RE = re.compile(r"\bSPEC-\d{4}\b")
ADR_RE = re.compile(r"\bADR-\d{4}\b")
BLOCKS_RE = re.compile(r"(?im)^\s*(?:[-*]\s*)?blocks\s*:\s*(.+)$")
BLOCKED_BY_RE = re.compile(
    r"(?im)^\s*(?:[-*]\s*)?(?:blocked\s+by|depends\s+on)\s*:?\s*(.+)$"
)
ISSUE_REF_RE = re.compile(r"#\d+")


def resolve_sdd_root(explicit_root: str | None = None) -> Path:
    """Resolve primary worktree root shared across linked worktrees (submodule-safe)."""
    if explicit_root:
        return Path(explicit_root).resolve()

    gd = subprocess.run(
        ["git", "rev-parse", "--path-format=absolute", "--git-dir"],
        capture_output=True,
        text=True,
        check=False,
    )
    gcd = subprocess.run(
        ["git", "rev-parse", "--path-format=absolute", "--git-common-dir"],
        capture_output=True,
        text=True,
        check=False,
    )
    if gd.returncode == 0 and gcd.returncode == 0 and gd.stdout.strip() and gcd.stdout.strip():
        git_dir = Path(gd.stdout.strip()).resolve()
        common_dir = Path(gcd.stdout.strip()).resolve()
        if git_dir != common_dir:
            if common_dir.name == ".git":
                return common_dir.parent.resolve()
            cw = subprocess.run(
                ["git", "config", "--get", "core.worktree"],
                capture_output=True,
                text=True,
                check=False,
            )
            if cw.returncode == 0 and cw.stdout.strip():
                cw_path = Path(cw.stdout.strip())
                return cw_path.resolve() if cw_path.is_absolute() else (common_dir / cw_path).resolve()

    top = subprocess.run(
        ["git", "rev-parse", "--show-toplevel"],
        capture_output=True,
        text=True,
        check=False,
    )
    if top.returncode == 0 and top.stdout.strip():
        return Path(top.stdout.strip()).resolve()

    return Path.cwd().resolve()


def _utc_now() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc)


def _iso_utc(dt: datetime.datetime | None = None) -> str:
    value = dt or _utc_now()
    return value.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_iso(ts: str) -> datetime.datetime:
    if ts.endswith("Z"):
        ts = ts[:-1] + "+00:00"
    dt = datetime.datetime.fromisoformat(ts)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.timezone.utc)
    return dt.astimezone(datetime.timezone.utc)


def _atomic_write_text(target: Path, content: str) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{target.name}.", suffix=".tmp", dir=str(target.parent)
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, target)
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise


def _yaml_scalar(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    text = str(value).replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")
    return f'"{text}"'


def _yaml_list(items: list[str]) -> str:
    if not items:
        return "[]"
    # Keep simple tokens unquoted to match tracker-sync.md example style.
    encoded = []
    for item in items:
        s = str(item).strip()
        if re.fullmatch(r"[A-Za-z0-9._/#-]+", s):
            encoded.append(s)
        else:
            encoded.append(_yaml_scalar(s))
    return "[" + ", ".join(encoded) + "]"


def _unwrap_nodes(raw: Any) -> Any:
    if isinstance(raw, dict) and isinstance(raw.get("nodes"), list):
        return raw["nodes"]
    return raw


def _extract_labels(raw: Any) -> list[str]:
    items = _unwrap_nodes(raw)
    out: list[str] = []
    for item in items or []:
        if isinstance(item, dict):
            name = item.get("name") or item.get("title")
            if name:
                out.append(str(name))
        elif item:
            out.append(str(item))
    return out


def _extract_login_from_obj(obj: Any) -> str:
    if isinstance(obj, dict):
        return str(
            obj.get("login")
            or obj.get("username")
            or obj.get("displayName")
            or obj.get("name")
            or obj.get("email")
            or ""
        )
    return str(obj or "")


def _extract_logins(raw: Any) -> list[str]:
    items = _unwrap_nodes(raw)
    if items is None:
        return []
    if not isinstance(items, list):
        items = [items]
    out: list[str] = []
    for item in items:
        login = _extract_login_from_obj(item)
        if login:
            out.append(login)
    return out


def _extract_adf_text(node: Any) -> str:
    """Recursively extract plain text from a Jira Atlassian Document Format (ADF) dict."""
    if isinstance(node, str):
        return node
    if isinstance(node, list):
        return "".join(_extract_adf_text(child) for child in node)
    if isinstance(node, dict):
        node_type = node.get("type")
        if node_type == "text":
            return str(node.get("text") or "")
        if node_type == "hardBreak":
            return "\n"
        content = node.get("content")
        inner = _extract_adf_text(content) if content is not None else ""
        if node_type in {"paragraph", "heading", "listItem", "codeBlock", "blockquote"}:
            return inner + "\n"
        return inner
    return ""


def _normalize_status_string(raw: str) -> str:
    low = raw.strip().lower()
    if low in {"merged", "draft"}:
        return low
    if low in {
        "open",
        "opened",
        "todo",
        "to do",
        "in_progress",
        "in progress",
        "in review",
        "in-progress",
        "blocked",
        "backlog",
        "unstarted",
        "started",
    }:
        return "open"
    if low in {"closed", "done", "resolved", "completed", "canceled", "cancelled"}:
        return "closed"
    return low or "open"


def _normalize_status(issue: dict[str, Any], fields: dict[str, Any]) -> str:
    # Linear workflow state dict: {"type": "backlog|unstarted|started|completed|canceled", "name": ...}
    state = issue.get("state")
    if isinstance(state, dict):
        state_type = state.get("type")
        if isinstance(state_type, str) and state_type.strip():
            return _normalize_status_string(state_type)
        state_name = state.get("name")
        if isinstance(state_name, str) and state_name.strip():
            return _normalize_status_string(state_name)
    elif isinstance(state, str) and state.strip():
        return _normalize_status_string(state)

    # Jira status dict (top-level or inside fields): statusCategory.key or name
    status_obj = issue.get("status") if issue.get("status") is not None else fields.get("status")
    if isinstance(status_obj, dict):
        cat = status_obj.get("statusCategory")
        if isinstance(cat, dict):
            cat_key = str(cat.get("key") or "").strip().lower()
            if cat_key == "done":
                return "closed"
            if cat_key in {"new", "indeterminate"}:
                return "open"
        status_name = status_obj.get("name")
        if isinstance(status_name, str) and status_name.strip():
            return _normalize_status_string(status_name)
    elif isinstance(status_obj, str) and status_obj.strip():
        return _normalize_status_string(status_obj)

    return "open"


def _dedupe(items: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        if item not in seen:
            seen.add(item)
            result.append(item)
    return result


def _resolve_issue_id(issue: dict[str, Any]) -> str:
    for field in ("key", "identifier", "iid", "number", "id"):
        val = issue.get(field)
        if val is not None and str(val).strip() != "":
            issue_id = str(val).strip()
            if "/" in issue_id or ".." in issue_id:
                raise ValueError(f"unsafe issue id {issue_id!r}")
            return issue_id
    raise ValueError(f"issue missing key/identifier/iid/number/id: {issue!r}")


def _resolve_url(issue: dict[str, Any], issue_id: str) -> str:
    url = issue.get("url") or issue.get("html_url") or issue.get("web_url")
    if url:
        return str(url)
    self_url = issue.get("self")
    if isinstance(self_url, str) and self_url.strip():
        parsed = urlparse(self_url)
        if parsed.scheme and parsed.netloc and issue.get("key"):
            return f"{parsed.scheme}://{parsed.netloc}/browse/{issue_id}"
        return self_url
    return ""


def normalize_issue(issue: dict[str, Any], tracker: str) -> tuple[str, str]:
    """Return (issue_id, normalized_markdown) matching references/tracker-sync.md."""
    fields = issue.get("fields") if isinstance(issue.get("fields"), dict) else {}
    issue_id = _resolve_issue_id(issue)

    title = str(
        issue.get("title") or issue.get("summary") or fields.get("summary") or ""
    ).strip()

    raw_body = (
        issue.get("body")
        if issue.get("body") is not None
        else issue.get("description")
        if issue.get("description") is not None
        else fields.get("description")
    )
    if isinstance(raw_body, dict):
        body = _extract_adf_text(raw_body).rstrip()
    else:
        body = str(raw_body or "")

    status = _normalize_status(issue, fields)
    labels = _extract_labels(
        issue.get("labels") if issue.get("labels") is not None else fields.get("labels")
    )

    assignees_raw = issue.get("assignees")
    if assignees_raw is None:
        assignees_raw = issue.get("assignee")
    if assignees_raw is None:
        assignees_raw = fields.get("assignee")
    assignees = _extract_logins(assignees_raw)

    author_raw = (
        issue.get("author")
        or issue.get("user")
        or issue.get("creator")
        or issue.get("reporter")
        or fields.get("reporter")
    )
    author = _extract_login_from_obj(author_raw)

    created = str(
        issue.get("createdAt")
        or issue.get("created_at")
        or issue.get("created")
        or fields.get("created")
        or _iso_utc()
    )
    updated = str(
        issue.get("updatedAt")
        or issue.get("updated_at")
        or issue.get("updated")
        or fields.get("updated")
        or created
    )
    closed_raw = (
        issue.get("closedAt")
        or issue.get("closed_at")
        or issue.get("closed")
        or fields.get("resolutiondate")
        or issue.get("completedAt")
        or issue.get("canceledAt")
    )
    closed = str(closed_raw) if closed_raw else None
    url = _resolve_url(issue, issue_id)

    combined = f"{title}\n{body}"
    specs = _dedupe(SPEC_RE.findall(combined))
    adrs = _dedupe(ADR_RE.findall(combined))

    blocks: list[str] = []
    for m in BLOCKS_RE.finditer(body):
        blocks.extend(ISSUE_REF_RE.findall(m.group(1)))
    blocked_by: list[str] = []
    for m in BLOCKED_BY_RE.finditer(body):
        blocked_by.extend(ISSUE_REF_RE.findall(m.group(1)))

    # Merge explicit native references if provided
    refs = issue.get("references") or {}
    if isinstance(refs, dict):
        blocks.extend(str(x) for x in refs.get("blocks") or [])
        blocked_by.extend(str(x) for x in refs.get("blocked_by") or [])

    if issue_id.isdigit():
        id_yaml = issue_id
    elif re.fullmatch(r"[A-Za-z0-9._-]+", issue_id):
        id_yaml = issue_id
    else:
        id_yaml = _yaml_scalar(issue_id)
    frontmatter_lines = [
        "---",
        f"id: {id_yaml}",
        f"title: {_yaml_scalar(title)}",
        f"status: {status}",
        f"labels: {_yaml_list(labels)}",
        f"assignees: {_yaml_list(assignees)}",
        f"author: {_yaml_scalar(author) if not re.fullmatch(r'[A-Za-z0-9._-]+', author) else author}",
        f"created: {created}",
        f"updated: {updated}",
        f"closed: {'null' if closed is None else closed}",
        f"url: {url}",
        f"tracker: {tracker}",
        "references:",
        f"  specs: {_yaml_list(specs)}",
        f"  adrs: {_yaml_list(adrs)}",
        f"  blocks: {_yaml_list(_dedupe(blocks))}",
        f"  blocked_by: {_yaml_list(_dedupe(blocked_by))}",
        "---",
    ]

    parts = ["\n".join(frontmatter_lines), "", f"# {title}"]
    if body.strip():
        parts.extend(["", body.rstrip()])

    pr = issue.get("associated_pr")
    if isinstance(pr, dict) and pr.get("number") is not None:
        files = pr.get("files") or []
        files_str = ", ".join(f"`{f}`" for f in files) if files else "(none)"
        parts.extend(
            [
                "",
                "## Associated PR",
                "",
                f"- **PR**: #{pr['number']}",
                f"- **Branch**: `{pr.get('branch', '')}`",
                f"- **Status**: {pr.get('status', 'open')}",
                f"- **Files modified**: {files_str}",
                f"- **Last updated**: {pr.get('updated', updated)}",
            ]
        )

    return issue_id, "\n".join(parts) + "\n"


def check_freshness(issues_dir: Path, ttl_seconds: int) -> tuple[bool, str]:
    meta_path = issues_dir / "_meta.json"
    if not meta_path.is_file():
        return False, "stale: _meta.json missing"
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        last_sync = meta.get("last_sync")
        if not last_sync:
            return False, "stale: last_sync missing"
        age = (_utc_now() - _parse_iso(str(last_sync))).total_seconds()
    except (OSError, ValueError, TypeError) as exc:
        return False, f"stale: invalid _meta.json ({exc})"
    if age < ttl_seconds:
        return True, f"fresh: synced {int(age)}s ago (ttl {ttl_seconds}s)"
    return False, f"stale: synced {int(age)}s ago (ttl {ttl_seconds}s)"


def _pick_newer_cursor(existing: str | None, candidate: str) -> str:
    if not existing:
        return candidate
    try:
        return candidate if _parse_iso(candidate) >= _parse_iso(existing) else existing
    except ValueError:
        return candidate if candidate >= existing else existing


def sync_issues(
    issues: list[dict[str, Any]], issues_dir: Path, tracker: str
) -> dict[str, Any]:
    issues_dir.mkdir(parents=True, exist_ok=True)
    added = 0
    updated = 0
    max_updated: str | None = None

    for issue in issues:
        issue_id, md = normalize_issue(issue, tracker)
        target = issues_dir / f"{issue_id}.md"
        if target.exists():
            updated += 1
        else:
            added += 1
        _atomic_write_text(target, md)

        fields = issue.get("fields") if isinstance(issue.get("fields"), dict) else {}
        upd = (
            issue.get("updatedAt")
            or issue.get("updated_at")
            or issue.get("updated")
            or fields.get("updated")
        )
        if upd:
            upd_s = str(upd)
            max_updated = _pick_newer_cursor(max_updated, upd_s)

    total_issue_count = sum(
        1 for p in issues_dir.iterdir() if p.is_file() and p.suffix == ".md"
    )

    meta_path = issues_dir / "_meta.json"
    existing_cursor: dict[str, Any] = {}
    if meta_path.is_file():
        try:
            old_meta = json.loads(meta_path.read_text(encoding="utf-8"))
            if isinstance(old_meta.get("cursor"), dict):
                existing_cursor = dict(old_meta["cursor"])
        except (OSError, ValueError):
            existing_cursor = {}

    now_iso = _iso_utc()
    if max_updated is not None:
        prev = existing_cursor.get(tracker)
        existing_cursor[tracker] = _pick_newer_cursor(
            str(prev) if prev else None, max_updated
        )
    # On an empty batch (max_updated is None), preserve existing_cursor[tracker]
    # unchanged rather than advancing it to now and risking skipped updates.

    meta = {
        "schema_version": 1,
        "tracker": tracker,
        "last_sync": now_iso,
        "issue_count": total_issue_count,
        "sync_counts": {
            "added": added,
            "updated": updated,
            "removed": 0,
        },
        "cursor": existing_cursor,
    }
    _atomic_write_text(meta_path, json.dumps(meta, indent=2) + "\n")
    return meta


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Normalize tracker issue JSON into shared .sdd/issues/ markdown files."
    )
    parser.add_argument(
        "--root",
        help="Repository root override (default: primary non-bare worktree root).",
    )
    parser.add_argument(
        "--tracker",
        default="github",
        choices=("github", "gitea", "gitlab", "jira", "linear", "beads", "tasks-md"),
        help="Tracker name written into frontmatter and cursor metadata.",
    )
    parser.add_argument(
        "--input",
        help="Path to tracker JSON array file, or '-' to read from stdin.",
    )
    parser.add_argument(
        "--check-freshness",
        action="store_true",
        help="Check whether .sdd/issues/_meta.json is within --ttl-seconds (exit 0=fresh, 1=stale).",
    )
    parser.add_argument(
        "--ttl-seconds",
        type=int,
        default=300,
        help="Freshness TTL in seconds (default: 300).",
    )
    args = parser.parse_args(argv)

    sdd_root = resolve_sdd_root(args.root)
    issues_dir = sdd_root / ".sdd" / "issues"

    if args.check_freshness:
        fresh, message = check_freshness(issues_dir, args.ttl_seconds)
        print(message)
        return 0 if fresh else 1

    if not args.input:
        print("error: provide --input <path-or-dash> or --check-freshness", file=sys.stderr)
        return 2

    try:
        raw_text = (
            sys.stdin.read()
            if args.input == "-"
            else Path(args.input).read_text(encoding="utf-8")
        )
        payload = json.loads(raw_text)
        if not isinstance(payload, list):
            raise ValueError("input JSON must be an array of issue objects")
        meta = sync_issues(payload, issues_dir, args.tracker)
    except (OSError, ValueError, TypeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    print(
        json.dumps(
            {
                "issues_dir": str(issues_dir),
                "tracker": meta["tracker"],
                "issue_count": meta["issue_count"],
                "synced_count": meta["sync_counts"]["added"] + meta["sync_counts"]["updated"],
                "last_sync": meta["last_sync"],
            }
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
