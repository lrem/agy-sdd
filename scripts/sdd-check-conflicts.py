#!/usr/bin/env python3
# Governing: ADR-0017 (Parallel Agent Coordination), SPEC-0015 REQ "Conflict-Marker CI Gate"
"""Deterministically scan unified diffs or files for merge conflict markers.

Rules (SPEC-0015 REQ "Conflict-Marker CI Gate"):
- Any line beginning with `<<<<<<<` or `>>>>>>>` always flags.
- `=======` (seven equals signs + optional trailing whitespace) flags ONLY
  when appearing between an open `<<<<<<<` and closing `>>>>>>>` in the same
  file (standalone `=======` lines such as Markdown setext H1 underlines are
  legitimate content and MUST NOT trigger a false positive).

Exit codes:
- 0: clean (no conflict markers found)
- 1: conflict markers detected
- 2: usage, I/O, or empty/non-diff input error
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Iterable

HUNK_RE = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@")
SEP_RE = re.compile(r"^=======\s*$")


def _scan_indexed_lines(file_path: str, lines: Iterable[tuple[int, str]]) -> list[dict]:
    """Scan (line_number, content) pairs for a single file."""
    findings: list[dict] = []
    in_conflict = False
    pending_sep: int | None = None

    for line_no, text in lines:
        if text.startswith("<<<<<<<"):
            in_conflict = True
            pending_sep = None
            findings.append({"file": file_path, "line": line_no, "marker": "<<<<<<<"})
        elif SEP_RE.match(text):
            if in_conflict:
                pending_sep = line_no
        elif text.startswith(">>>>>>>"):
            if pending_sep is not None:
                findings.append({"file": file_path, "line": pending_sep, "marker": "======="})
                pending_sep = None
            in_conflict = False
            findings.append({"file": file_path, "line": line_no, "marker": ">>>>>>>"})

    return findings


def has_diff_headers(diff_text: str) -> bool:
    """Return True when diff_text contains unified diff headers."""
    has_old = False
    has_new = False
    for raw in diff_text.splitlines():
        if raw.startswith("diff --git "):
            return True
        if raw.startswith("--- "):
            has_old = True
        elif raw.startswith("+++ "):
            has_new = True
        if has_old and has_new:
            return True
    return False


def scan_diff_text(diff_text: str) -> list[dict]:
    """Scan unified git diff text (added lines only, tracking hunk line numbers)."""
    findings: list[dict] = []
    current_file: str | None = None
    current_line = 0
    current_entries: list[tuple[int, str]] = []

    def flush() -> None:
        if current_file is not None and current_entries:
            findings.extend(_scan_indexed_lines(current_file, current_entries))

    for raw in diff_text.splitlines():
        if raw.startswith("diff --git "):
            flush()
            current_file = None
            current_line = 0
            current_entries = []
        elif raw.startswith("+++ "):
            flush()
            current_entries = []
            target = raw[4:].strip()
            if target == "/dev/null":
                current_file = None
            elif target.startswith("b/"):
                current_file = target[2:]
            else:
                current_file = target
        elif raw.startswith("@@ "):
            m = HUNK_RE.match(raw)
            if m:
                current_line = int(m.group(1))
        elif current_file is None:
            continue
        elif raw.startswith("+"):
            current_entries.append((current_line, raw[1:]))
            current_line += 1
        elif raw.startswith(" "):
            # Context lines advance new-file line number and preserve block pairing
            # so a conflict closing marker visible in context still pairs with an open marker.
            current_line += 1
        # Removed lines ('-') do not advance new-file line numbers.

    flush()
    return findings


def scan_file(path: Path) -> list[dict]:
    """Scan a single file on disk."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        raise RuntimeError(f"cannot read {path}: {exc}") from exc
    return _scan_indexed_lines(str(path), enumerate(text.splitlines(), start=1))


def format_markdown_table(findings: list[dict]) -> str:
    """Group findings per file and render the SPEC-0015 Markdown table."""
    grouped: dict[str, list[int]] = {}
    for item in findings:
        grouped.setdefault(item["file"], []).append(item["line"])

    rows = ["| File | Line(s) |", "|------|---------|"]
    for file_path in sorted(grouped):
        line_str = ", ".join(str(n) for n in sorted(set(grouped[file_path])))
        rows.append(f"| {file_path} | {line_str} |")
    return "\n".join(rows)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Scan a unified diff or files for unresolved merge conflict markers."
    )
    parser.add_argument(
        "--diff",
        help="Path to a unified diff file, or '-' to read from stdin.",
    )
    parser.add_argument(
        "--git-diff",
        help="Git diff range to inspect (e.g., origin/main..HEAD).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit machine-readable JSON output.",
    )
    parser.add_argument(
        "files",
        nargs="*",
        help="File paths to scan directly when --diff/--git-diff are not provided.",
    )
    args = parser.parse_args(argv)

    modes = sum(bool(x) for x in (args.diff, args.git_diff, args.files))
    if modes != 1:
        print(
            "error: specify exactly one of --diff, --git-diff, or positional file paths",
            file=sys.stderr,
        )
        return 2

    try:
        if args.diff:
            diff_text = (
                sys.stdin.read()
                if args.diff == "-"
                else Path(args.diff).read_text(encoding="utf-8", errors="replace")
            )
            if not has_diff_headers(diff_text):
                print("error: input does not contain a unified diff", file=sys.stderr)
                return 2
            findings = scan_diff_text(diff_text)
        elif args.git_diff:
            proc = subprocess.run(
                ["git", "diff", args.git_diff],
                capture_output=True,
                text=True,
                check=False,
            )
            if proc.returncode != 0:
                print(f"error: git diff failed: {proc.stderr.strip()}", file=sys.stderr)
                return 2
            if not has_diff_headers(proc.stdout):
                print("error: input does not contain a unified diff", file=sys.stderr)
                return 2
            findings = scan_diff_text(proc.stdout)
        else:
            findings = []
            for f in args.files:
                findings.extend(scan_file(Path(f)))
    except (OSError, RuntimeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps({"clean": len(findings) == 0, "findings": findings}, indent=2))
    elif findings:
        print(format_markdown_table(findings))
    else:
        print("No conflict markers detected.")

    return 1 if findings else 0


if __name__ == "__main__":
    raise SystemExit(main())
