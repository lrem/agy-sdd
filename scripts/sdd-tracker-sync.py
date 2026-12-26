#!/usr/bin/env python3
# Governing: ADR-0025 (Tracker Issues as Fourth qmd Collection), ADR-0026 (Tiered Index Freshness), SPEC-0019 REQ "Tracker Sync Layer"
"""Normalize tracker issue JSON into shared .sdd/issues/{id}.md and _meta.json.

Resolves the cache root against the primary repository root via
`git rev-parse --path-format=absolute --git-common-dir`/.. (falling back to
`--show-toplevel` or cwd) so linked worktrees share one Tier 4 cache.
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

SPEC_RE = re.compile(r"\bSPEC-\d{4}\b")
ADR_RE = re.compile(r"\bADR-\d{4}\b")
BLOCKS_RE = re.compile(r"(?im)^\s*(?:[-*]\s*)?blocks\s*:\s*(.+)$")
BLOCKED_BY_RE = re.compile(
    r"(?im)^\s*(?:[-*]\s*)?(?:blocked\s+by|depends\s+on)\s*:?\s*(.+)$"
)
ISSUE_REF_RE = re.compile(r"#\d+")


def resolve_sdd_root(explicit_root: str | None = None) -> Path:
    """Resolve primary repo root shared across linked git worktrees."""
    if explicit_root:
        return Path(explicit_root).resolve()

    proc = subprocess.run(
        ["git", "rev-parse", "--path-format=absolute", "--git-common-dir"],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode == 0 and proc.stdout.strip():
        return Path(proc.stdout.strip()).parent.resolve()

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


def _extract_labels(raw: Any) -> list[str]:
    out: list[str] = []
    for item in raw or []:
        if isinstance(item, dict):
            name = item.get("name") or item.get("title")
            if name:
                out.append(str(name))
        elif item:
            out.append(str(item))
    return out


def _extract_logins(raw: Any) -> list[str]:
    out: list[str] = []
    for item in raw or []:
        if isinstance(item, dict):
            login = item.get("login") or item.get("username") or item.get("name")
            if login:
                out.append(str(login))
        elif item:
            out.append(str(item))
    return out


def _normalize_status(issue: dict[str, Any]) -> str:
    raw = str(issue.get("state") or issue.get("status") or "open").lower()
    if raw in {"merged", "draft", "open", "closed"}:
        return raw
    if raw in {"opened", "todo", "in_progress"}:
        return "open"
    return raw


def _dedupe(items: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        if item not in seen:
            seen.add(item)
            result.append(item)
    return result


def normalize_issue(issue: dict[str, Any], tracker: str) -> tuple[str, str]:
    """Return (issue_id, normalized_markdown) matching references/tracker-sync.md."""
    raw_id = issue.get("number")
    if raw_id is None:
        raw_id = issue.get("iid")
    if raw_id is None:
        raw_id = issue.get("id")
    if raw_id is None:
        raise ValueError(f"issue missing id/number/iid: {issue!r}")
    issue_id = str(raw_id)

    title = str(issue.get("title") or "").strip()
    body = str(issue.get("body") if issue.get("body") is not None else issue.get("description") or "")
    status = _normalize_status(issue)
    labels = _extract_labels(issue.get("labels"))
    assignees = _extract_logins(issue.get("assignees"))

    author_raw = issue.get("author") or issue.get("user")
    if isinstance(author_raw, dict):
        author = str(author_raw.get("login") or author_raw.get("username") or author_raw.get("name") or "")
    else:
        author = str(author_raw or "")

    created = str(issue.get("createdAt") or issue.get("created_at") or issue.get("created") or _iso_utc())
    updated = str(issue.get("updatedAt") or issue.get("updated_at") or issue.get("updated") or created)
    closed_raw = issue.get("closedAt") or issue.get("closed_at") or issue.get("closed")
    closed = str(closed_raw) if closed_raw else None
    url = str(issue.get("url") or issue.get("html_url") or issue.get("web_url") or "")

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

    id_yaml = int(issue_id) if issue_id.isdigit() else _yaml_scalar(issue_id)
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


def sync_issues(
    issues: list[dict[str, Any]], issues_dir: Path, tracker: str
) -> dict[str, Any]:
    issues_dir.mkdir(parents=True, exist_ok=True)
    max_updated: str | None = None
    for issue in issues:
        issue_id, md = normalize_issue(issue, tracker)
        _atomic_write_text(issues_dir / f"{issue_id}.md", md)
        upd = issue.get("updatedAt") or issue.get("updated_at") or issue.get("updated")
        if upd:
            upd_s = str(upd)
            if max_updated is None or upd_s > max_updated:
                max_updated = upd_s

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
    existing_cursor[tracker] = max_updated or now_iso
    meta = {
        "schema_version": 1,
        "tracker": tracker,
        "last_sync": now_iso,
        "issue_count": len(issues),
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
        help="Repository root override (default: primary repo root via --git-common-dir).",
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
                "last_sync": meta["last_sync"],
            }
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
