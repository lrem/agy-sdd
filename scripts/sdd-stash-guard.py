#!/usr/bin/env python3
# Governing: ADR-0017 (Parallel Agent Coordination), ADR-0038 (Antigravity-Native Port), SPEC-0015
"""Opt-in PreToolUse guardrail blocking bare `git stash` / `git stash pop` in linked worktrees.

The git stash stack is shared across the main checkout and every linked
worktree. This helper exits 0 everywhere outside linked worktrees and for all
safe stash operations (`push -m ...`, `apply`, `list`, `drop`, etc.), and
exits 2 inside a linked worktree when bare `git stash`, untagged `git stash
push`, or `git stash pop` is detected.
"""

from __future__ import annotations

import argparse
import json
import shlex
import subprocess
import sys
from pathlib import Path

STASH_SUBCOMMANDS = {
    "list",
    "show",
    "drop",
    "pop",
    "apply",
    "branch",
    "push",
    "store",
    "create",
    "clear",
    "save",
}


def is_linked_worktree(cwd: str | None = None) -> bool:
    """Return True when cwd is inside a linked git worktree (not the main checkout)."""
    base = cwd or str(Path.cwd())
    gd = subprocess.run(
        ["git", "-C", base, "rev-parse", "--path-format=absolute", "--git-dir"],
        capture_output=True,
        text=True,
        check=False,
    )
    gcd = subprocess.run(
        ["git", "-C", base, "rev-parse", "--path-format=absolute", "--git-common-dir"],
        capture_output=True,
        text=True,
        check=False,
    )
    if gd.returncode != 0 or gcd.returncode != 0:
        return False
    return Path(gd.stdout.strip()).resolve() != Path(gcd.stdout.strip()).resolve()


def _split_shell_segments(command: str) -> list[str]:
    """Split a shell command string on unquoted &&, ||, ;, and | separators."""
    segments: list[str] = []
    current: list[str] = []
    quote: str | None = None
    i = 0
    while i < len(command):
        ch = command[i]
        if quote:
            current.append(ch)
            if ch == quote and (i == 0 or command[i - 1] != "\\"):
                quote = None
            i += 1
        elif ch in ("'", '"'):
            quote = ch
            current.append(ch)
            i += 1
        elif command[i : i + 2] in ("&&", "||"):
            segments.append("".join(current))
            current = []
            i += 2
        elif ch in (";", "|", "\n"):
            segments.append("".join(current))
            current = []
            i += 1
        else:
            current.append(ch)
            i += 1
    if current:
        segments.append("".join(current))
    return segments


def check_command(command: str) -> str | None:
    """Return a refusal message if command runs an unsafe git stash op, else None."""
    for seg in _split_shell_segments(command):
        seg = seg.strip()
        if not seg:
            continue
        try:
            tokens = shlex.split(seg)
        except ValueError:
            continue
        if not tokens:
            continue

        # Locate `git` allowing leading VAR=VAL env assignments
        idx = 0
        while idx < len(tokens) and "=" in tokens[idx] and not tokens[idx].startswith("-"):
            idx += 1
        if idx >= len(tokens) or Path(tokens[idx]).name != "git":
            continue

        # Walk past global git flags (e.g., -C <path>, -c <k=v>, --git-dir <dir>)
        i = idx + 1
        while i < len(tokens) and tokens[i].startswith("-"):
            if tokens[i] in {"-C", "-c", "--git-dir", "--work-tree", "--namespace"}:
                i += 2
            else:
                i += 1
        if i >= len(tokens) or tokens[i] != "stash":
            continue

        args = tokens[i + 1 :]
        if not args:
            return (
                "Blocked bare `git stash` inside a linked worktree (stash stack is shared). "
                "Use a temporary WIP commit (`git commit -m 'WIP #N'`) or a tagged stash "
                "(`git stash push -u -m 'sdd-N-tag'`) restored with `git stash apply <sha>`."
            )

        sub = args[0]
        if sub == "pop":
            return (
                "Blocked `git stash pop` inside a linked worktree (may pop another worktree's entry). "
                "Restore with `git stash apply <stash-sha>` and drop only after verifying."
            )
        if sub == "push" or sub not in STASH_SUBCOMMANDS:
            # Treat `git stash -u` / `git stash push` without `-m`/`--message` as untagged push.
            has_message = any(
                a == "-m" or a.startswith("-m") or a == "--message" or a.startswith("--message=")
                for a in args
            )
            if not has_message:
                return (
                    "Blocked untagged `git stash push` inside a linked worktree. "
                    "Prefer a WIP commit or pass `-m 'sdd-N-tag'`."
                )
    return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Opt-in guardrail blocking bare git stash / stash pop in linked worktrees."
    )
    parser.add_argument("--command", help="Shell command string to inspect (else read JSON from stdin).")
    parser.add_argument("--cwd", help="Directory used to test linked-worktree status.")
    parser.add_argument(
        "--assume-worktree",
        action="store_true",
        help="Skip git detection and assume cwd is a linked worktree (for tests/hooks).",
    )
    args = parser.parse_args(argv)

    command = args.command
    if command is None:
        raw = sys.stdin.read().strip()
        if not raw:
            return 0
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            command = raw
        else:
            if isinstance(payload, dict):
                command = (
                    payload.get("command")
                    or (payload.get("tool_input") or {}).get("command")
                    or (payload.get("tool_input") or {}).get("CommandLine")
                    or ""
                )
            else:
                command = ""

    if not command:
        return 0

    if not args.assume_worktree and not is_linked_worktree(args.cwd):
        return 0

    reason = check_command(command)
    if reason:
        print(reason, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
