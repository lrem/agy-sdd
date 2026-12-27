#!/usr/bin/env python3
# Governing: ADR-0017 (Parallel Agent Coordination), ADR-0038 (Antigravity-Native Port), SPEC-0015
"""Opt-in PreToolUse guardrail blocking unsafe `git stash` ops in linked worktrees.

The git stash stack is shared across the main checkout and every linked
worktree. Inside a linked worktree (including via `git -C <worktree>` or
`cd <worktree> && git stash ...`), this helper blocks:
- bare `git stash`
- `git stash pop`
- `git stash clear`
- `git stash drop`
- untagged `git stash save` (no message)
- untagged `git stash push` (no `-m` / `--message`)

Safe operations (`push -m ...`, `save <msg>`, `apply`, `list`, `show`,
`branch`, `create`, `store`) and commands targeting non-linked checkouts are
allowed.

Antigravity `PreToolUse` hook contract (`hooks.json`):
- Input (stdin): JSON containing `toolCall.args.CommandLine` and `cwd`
  (legacy `tool_input.CommandLine` / `tool_input.command` / `command` are also
  accepted as fallbacks).
- Output (stdout): `{"decision": "deny", "reason": "..."}` or
  `{"decision": "allow"}` with exit code `0` (non-zero exits fail open for
  user/workspace hooks in Antigravity).

Standalone CLI mode (`--command` without `--hook-json`):
- Prints the refusal message to stderr and exits `2` when blocked; exits `0`
  when allowed.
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

SAVE_FLAGS = {
    "-u",
    "--include-untracked",
    "-a",
    "--all",
    "-k",
    "--keep-index",
    "--no-keep-index",
    "-p",
    "--patch",
    "-q",
    "--quiet",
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
    """Split a shell command string on unquoted &&, ||, ;, |, and newlines."""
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


def _has_non_empty_push_message(args: list[str]) -> bool:
    """Return True if git stash push args contain a non-empty -m/--message."""
    i = 0
    while i < len(args):
        tok = args[i]
        if tok == "--":
            break
        if tok in ("-m", "--message"):
            return i + 1 < len(args) and bool(args[i + 1].strip())
        if tok.startswith("--message="):
            return bool(tok.split("=", 1)[1].strip())
        if tok.startswith("-m") and len(tok) > 2:
            return bool(tok[2:].strip())
        i += 1
    return False


def _has_non_empty_save_message(args: list[str]) -> bool:
    """Return True if git stash save args include a non-empty positional message."""
    positional: list[str] = []
    after_dd = False
    for tok in args:
        if after_dd:
            positional.append(tok)
        elif tok == "--":
            after_dd = True
        elif tok in SAVE_FLAGS:
            continue
        elif tok.startswith("-"):
            # Combined short flags like -qu / -uk
            if len(tok) > 2 and not tok.startswith("--") and all(ch in "uakpq" for ch in tok[1:]):
                continue
            positional.append(tok)
        else:
            positional.append(tok)
    return any(p.strip() for p in positional)


def _check_stash_args(args: list[str]) -> str | None:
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
    if sub == "clear":
        return (
            "Blocked `git stash clear` inside a linked worktree (stash stack is shared across "
            "all worktrees and clearing destroys entries from other worktrees)."
        )
    if sub == "drop":
        return (
            "Blocked `git stash drop` inside a linked worktree (stash stack is shared; "
            "index shifts can drop another worktree's entry)."
        )
    if sub == "save":
        if not _has_non_empty_save_message(args[1:]):
            return (
                "Blocked untagged `git stash save` inside a linked worktree. "
                "Prefer a WIP commit or pass a descriptive message (or `git stash push -m 'sdd-N-tag'`)."
            )
        return None
    if sub == "push" or sub not in STASH_SUBCOMMANDS:
        if not _has_non_empty_push_message(args):
            return (
                "Blocked untagged `git stash push` inside a linked worktree. "
                "Prefer a WIP commit or pass `-m 'sdd-N-tag'`."
            )
    return None


def _resolve_dir(base: Path, target: str) -> Path:
    p = Path(target).expanduser()
    return p.resolve() if p.is_absolute() else (base / p).resolve()


def _extract_command_and_cwd(payload: object) -> tuple[str, str | None]:
    if not isinstance(payload, dict):
        return "", None

    command = ""
    tool_call = payload.get("toolCall")
    if isinstance(tool_call, dict):
        tc_args = tool_call.get("args")
        if isinstance(tc_args, dict):
            val = (
                tc_args.get("CommandLine")
                or tc_args.get("commandLine")
                or tc_args.get("command")
            )
            if isinstance(val, str):
                command = val

    if not command:
        tool_input = payload.get("tool_input")
        if isinstance(tool_input, dict):
            val = tool_input.get("CommandLine") or tool_input.get("command")
            if isinstance(val, str):
                command = val

    if not command and isinstance(payload.get("command"), str):
        command = payload["command"]

    raw_cwd = payload.get("cwd")
    cwd = raw_cwd if isinstance(raw_cwd, str) and raw_cwd.strip() else None
    return command, cwd


def check_command(
    command: str,
    base_cwd: str | None = None,
    assume_worktree: bool = False,
) -> str | None:
    """Return a refusal message if command runs an unsafe git stash op in a linked worktree."""
    current_cwd = Path(base_cwd).resolve() if base_cwd else Path.cwd().resolve()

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

        # Track simple `cd <dir>` transitions across chained commands.
        if tokens[0] == "cd" and len(tokens) == 2 and not tokens[1].startswith("-") and tokens[1] != "-":
            current_cwd = _resolve_dir(current_cwd, tokens[1])
            continue

        # Locate `git` allowing leading VAR=VAL env assignments.
        idx = 0
        while idx < len(tokens) and "=" in tokens[idx] and not tokens[idx].startswith("-"):
            idx += 1
        if idx >= len(tokens) or Path(tokens[idx]).name != "git":
            continue

        # Walk past global git flags and resolve -C <path> left-to-right.
        target_dir = current_cwd
        explicit_git_dir: str | None = None
        i = idx + 1
        while i < len(tokens) and tokens[i].startswith("-"):
            tok = tokens[i]
            if tok == "-C" and i + 1 < len(tokens):
                target_dir = _resolve_dir(target_dir, tokens[i + 1])
                i += 2
            elif tok.startswith("-C") and len(tok) > 2:
                target_dir = _resolve_dir(target_dir, tok[2:])
                i += 1
            elif tok == "--git-dir" and i + 1 < len(tokens):
                explicit_git_dir = tokens[i + 1]
                i += 2
            elif tok.startswith("--git-dir="):
                explicit_git_dir = tok.split("=", 1)[1]
                i += 1
            elif tok in {"-c", "--work-tree", "--namespace"}:
                i += 2
            else:
                i += 1

        if i >= len(tokens) or tokens[i] != "stash":
            continue

        reason = _check_stash_args(tokens[i + 1 :])
        if not reason:
            continue

        if assume_worktree:
            return reason

        check_dir = target_dir
        if explicit_git_dir:
            gd_path = _resolve_dir(target_dir, explicit_git_dir)
            # When --git-dir points at <wt>/.git file's parent or dir, probe it directly via git.
            gd = subprocess.run(
                ["git", f"--git-dir={gd_path}", "rev-parse", "--path-format=absolute", "--git-dir"],
                capture_output=True,
                text=True,
                check=False,
            )
            gcd = subprocess.run(
                ["git", f"--git-dir={gd_path}", "rev-parse", "--path-format=absolute", "--git-common-dir"],
                capture_output=True,
                text=True,
                check=False,
            )
            if gd.returncode == 0 and gcd.returncode == 0:
                if Path(gd.stdout.strip()).resolve() != Path(gcd.stdout.strip()).resolve():
                    return reason
                continue

        if is_linked_worktree(str(check_dir)):
            return reason

    return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Opt-in PreToolUse guardrail blocking unsafe git stash ops in linked worktrees."
    )
    parser.add_argument(
        "--command",
        help="Shell command string to inspect directly (CLI mode; exits 2 on block).",
    )
    parser.add_argument("--cwd", help="Working directory override for linked-worktree detection.")
    parser.add_argument(
        "--assume-worktree",
        action="store_true",
        help="Skip git detection and assume linked worktree (for tests/hooks).",
    )
    parser.add_argument(
        "--hook-json",
        action="store_true",
        help="Emit Antigravity PreToolUse JSON decision with exit 0 even when --command is set.",
    )
    args = parser.parse_args(argv)

    hook_mode = args.hook_json or args.command is None
    command = args.command
    payload_cwd: str | None = None

    if command is None:
        raw = sys.stdin.read().strip()
        if not raw:
            if hook_mode:
                print(json.dumps({"decision": "allow"}))
            return 0
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            command = raw
        else:
            command, payload_cwd = _extract_command_and_cwd(payload)

    effective_cwd = args.cwd or payload_cwd or str(Path.cwd())
    reason = (
        check_command(command, base_cwd=effective_cwd, assume_worktree=args.assume_worktree)
        if command
        else None
    )

    if hook_mode:
        if reason:
            print(json.dumps({"decision": "deny", "reason": reason}))
        else:
            print(json.dumps({"decision": "allow"}))
        return 0

    if reason:
        print(reason, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
