#!/usr/bin/env python3
# Governing: ADR-0039, SPEC-0009
"""Prefix-matchable Stage 2 Adversarial Bug Catcher wrapper for sdd-review.

Governing: ADR-0039 (Two-Stage PR Review — Cheap SDD Ritual Gate and Iterative
Cold-Context Bug Catcher), SPEC-0009 REQ "Stage 2 — Cold-Context Adversarial
Bug Catcher Protocol", SPEC-0009 REQ "Bug Catcher Backend Selection and
Fallback Policy".

Runs headless `claude -p` in an isolated session (`start_new_session=True`),
tracks and unconditionally reaps all descendant/env-marked processes before
checking repository integrity, enforces non-destructive pre/post 3-SHA and
`status --porcelain -unormal` checks, classifies expected vs unexpected
`permission_denials`, validates the structured JSON verdict, and extracts or
conservatively charges `total_cost_usd`.

Python 3 stdlib only.
"""

from __future__ import annotations

import argparse
import ctypes
import fnmatch
import json
import math
import os
import re
import shutil
import signal
import struct
import subprocess
import sys
import threading
import time
import uuid
from typing import Any

# Canonical system-scope Stage 2 prompt (verbatim from SPEC-0009).
CANONICAL_PROMPT_TEMPLATE = """You are a cold-context adversarial bug catcher. The pull request branch is checked out at {pr-worktree-path} (current working directory when invoked via CLI; target {pr-worktree-path} or pass -C {pr-worktree-path} if your tools start in a parent workspace).

## Scope
Start from the diff: `git diff --name-only {base-ref}...HEAD`, then `git diff {base-ref}...HEAD`.

Judge the system that results from the change, not only the changed lines:
1. List the rules, states, fields, flags, paths and functions that the diff adds or changes — including aliases or variables a changed resource can resolve to (if `A` can equal `B`, check uses of `A` under `B`'s invariants) and destructive operations (`reset --hard`, `clean`, `rm`, `--force`, overwrites) whose safety the change restricts.
2. For each one, search for its name in the rest of the repository, for example:
   `git grep -nF -- '<name>' | cut -c1-300`
   Lines can be very long, so keep the trim. Open the surrounding section only where a match looks relevant. Do not read whole files or specs from start to finish.
3. Unchanged lines are in scope when they conflict with this change, or defeat its purpose. Report these at the unchanged line and name the changed line they conflict with.

Leave out older problems that have nothing to do with this change.

## What to look for
- Logic, control-flow, state-machine, data-handling and concurrency bugs.
- Wrong assumptions about external contracts: CLI flags, tool schemas, API and exit-status behavior. Check with `--help` or a small probe where practical.
- Failure, empty-input, malformed-input and numeric-boundary behavior.
- Shell, OS and git portability, including linked worktrees, detached HEADs and macOS Bash 3.2.
- Tests that pass although the real behavior is broken.
- Data loss, and states with no way out.

When the diff changes specs or instructions, treat them as the program. Walk through each new rule as the operator would: the normal case, a failure, a retry, and something else changing state halfway through. Two rules that cannot both be followed are a defect.

## What counts as a defect
Report a finding only if you can describe a concrete situation that real use can reach, and what goes wrong in it. Give that situation in `evidence`.
Do not report style, naming, formatting, speculative refactors, or hardening against input that no real caller or writer produces.

## Focus hints (starting points, not limits)
{focus}

## Declined items
{digest}
Do not report these again unless you have new evidence. Audit everything else from scratch.

## Limits
Read and probe only. Do not edit tracked files, commit, push, or run git commands that change the repository. Do not call live tracker APIs. Put test fixtures in `/tmp`.

Return structured JSON matching the schema:
{{"verdict": "CLEAN" | "BUGS_FOUND", "findings": [{{"file": "...", "line": 123, "title": "...", "evidence": "...", "fix_guidance": "..."}}]}}"""

VERDICT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["verdict", "findings"],
    "additionalProperties": False,
    "properties": {
        "verdict": {"type": "string", "enum": ["CLEAN", "BUGS_FOUND"]},
        "findings": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["file", "line", "title", "evidence", "fix_guidance"],
                "additionalProperties": False,
                "properties": {
                    "file": {"type": "string"},
                    "line": {"type": "integer"},
                    "title": {"type": "string"},
                    "evidence": {"type": "string"},
                    "fix_guidance": {"type": "string"},
                },
            },
        },
    },
}

VERDICT_SCHEMA_JSON = json.dumps(VERDICT_SCHEMA, separators=(",", ":"))

ALLOWED_TOOLS = "Read,Grep,Glob,Bash"

DISALLOWED_TOOLS_LIST: tuple[str, ...] = (
    "Edit",
    "Write",
    "NotebookEdit",
    "WebFetch",
    "WebSearch",
    "Bash(git push)",
    "Bash(git push *)",
    "Bash(git commit)",
    "Bash(git commit *)",
    "Bash(git reset)",
    "Bash(git reset *)",
    "Bash(git checkout *)",
    "Bash(git switch *)",
    "Bash(git merge *)",
    "Bash(git rebase *)",
    "Bash(git cherry-pick *)",
    "Bash(git revert *)",
    "Bash(git tag *)",
    "Bash(git branch -d *)",
    "Bash(git branch -D *)",
    "Bash(git branch -f *)",
    "Bash(git branch -m *)",
    "Bash(git branch -M *)",
    "Bash(git stash)",
    "Bash(git stash *)",
    "Bash(git clean *)",
    "Bash(git worktree add *)",
    "Bash(git worktree remove *)",
    "Bash(git worktree prune *)",
    "Bash(git worktree move *)",
    "Bash(git am *)",
    "Bash(git apply *)",
    "Bash(git pull)",
    "Bash(git pull *)",
    "Bash(git fetch *)",
    "Bash(git remote *)",
    "Bash(git update-ref *)",
    "Bash(git config --global *)",
    "Bash(git config --system *)",
    "Bash(gh)",
    "Bash(gh *)",
    "Bash(glab)",
    "Bash(glab *)",
    "Bash(tea)",
    "Bash(tea *)",
)

DISALLOWED_TOOLS = ",".join(DISALLOWED_TOOLS_LIST)

_EXACT_TOOL_DENIES: frozenset[str] = frozenset(
    rule for rule in DISALLOWED_TOOLS_LIST if not rule.startswith("Bash(")
)
_BASH_DENY_PATTERNS: tuple[str, ...] = tuple(
    rule[len("Bash(") : -1]
    for rule in DISALLOWED_TOOLS_LIST
    if rule.startswith("Bash(") and rule.endswith(")")
)

RUN_ID_ENV_KEY = "SDD_BUG_CATCHER_RUN_ID"
POLL_INTERVAL_SECONDS = 0.05
SIGTERM_WAIT_SECONDS = 2.0
IO_JOIN_TIMEOUT_SECONDS = 2.0
BUDGET_QUANTUM_SCALE = 1_000_000  # 6 decimal places (micro-USD)

# Exit codes
EXIT_OK = 0
EXIT_RUNTIME_ERROR = 2
EXIT_INTEGRITY_ERROR = 3
EXIT_CLAUDE_ABSENT = 4
EXIT_TIMEOUT = 5
EXIT_MAX_BUDGET = 6

_SHA_RE = re.compile(r"^[0-9a-fA-F]{40,64}$")
_ENV_ASSIGN_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=(?:\"[^\"]*\"|'[^']*'|[^\s]*)\s+")
_POSIX_KEYWORD_RE = re.compile(r"^(?:if|then|elif|else|do|while|until|time|!)\s+")
_COMMAND_PREFIX_RE = re.compile(r"^command(?:\s+(?:-p|--))*\s+")
_ENV_PREFIX_RE = re.compile(r"^env(?:\s+(?:-i|--|-u\s+\S+))*\s+")
_WRAPPER_SIMPLE_RE = re.compile(r"^(?:builtin|noglob|nohup)\s+")
_NICE_PREFIX_RE = re.compile(r"^nice(?:\s+(?:-n\s*-?\d+|-\d+|--adjustment=\S+))*\s+")
_TIMEOUT_PREFIX_RE = re.compile(
    r"^timeout(?:\s+(?:--preserve-status|--foreground|-v|--verbose|-k\s+\S+|--kill-after=\S+|-s\s+\S+|--signal=\S+))*\s+\S+\s+"
)
_STDBUF_PREFIX_RE = re.compile(
    r"^stdbuf(?:\s+(?:-[ioe]\s*\S+|--(?:input|output|error)=\S+))+\s+"
)
_TRAILING_REDIR_RE = re.compile(
    r"\s*(?:[0-9]*>&[0-9-]+|[0-9]*<&[0-9-]+|&>>?\s*\S+|[0-9]*>>?\s*\S+)$"
)

# macOS libSystem constants for sandbox-safe process/env inspection
_DARWIN_PROC_PIDTBSDINFO = 3
_DARWIN_BSDINFO_SIZE = 136
_DARWIN_SZOMB = 5
_DARWIN_CTL_KERN = 1
_DARWIN_KERN_PROCARGS2 = 49

_DARWIN_LIBSYSTEM: Any = None
_DARWIN_LIBSYSTEM_INIT = False


def _get_darwin_libsystem() -> Any:
    global _DARWIN_LIBSYSTEM, _DARWIN_LIBSYSTEM_INIT
    if _DARWIN_LIBSYSTEM_INIT:
        return _DARWIN_LIBSYSTEM
    _DARWIN_LIBSYSTEM_INIT = True
    if sys.platform != "darwin":
        return None
    try:
        lib = ctypes.CDLL("/usr/lib/libSystem.B.dylib")
        # Configure explicit ctypes signatures for 64-bit arm64/x86_64 safety.
        lib.proc_listallpids.argtypes = [ctypes.c_void_p, ctypes.c_int]
        lib.proc_listallpids.restype = ctypes.c_int
        lib.proc_pidinfo.argtypes = [
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_uint64,
            ctypes.c_void_p,
            ctypes.c_int,
        ]
        lib.proc_pidinfo.restype = ctypes.c_int
        lib.sysctl.argtypes = [
            ctypes.POINTER(ctypes.c_int),
            ctypes.c_uint,
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_size_t),
            ctypes.c_void_p,
            ctypes.c_size_t,
        ]
        lib.sysctl.restype = ctypes.c_int
        _DARWIN_LIBSYSTEM = lib
    except (OSError, AttributeError):
        _DARWIN_LIBSYSTEM = None
    return _DARWIN_LIBSYSTEM


def render_prompt(
    pr_worktree_path: str,
    base_ref: str,
    focus: str | None = None,
    digest: str | None = None,
) -> str:
    focus_text = (focus or "").strip() or "None."
    digest_text = (digest or "").strip() or "None."
    return CANONICAL_PROMPT_TEMPLATE.format(
        **{
            "pr-worktree-path": pr_worktree_path,
            "base-ref": base_ref,
            "focus": focus_text,
            "digest": digest_text,
        }
    )


def _read_optional_file(path: str | None) -> str:
    if not path:
        return "None."
    with open(path, encoding="utf-8") as fh:
        text = fh.read().strip()
    return text or "None."


def _scan_ansi_c_quote(command: str, start: int) -> int:
    """Scan a $'...' ANSI-C single-quoted string starting at '$'; return index after closing ' (or len)."""
    n = len(command)
    j = start + 2
    ansi_esc = False
    while j < n:
        c = command[j]
        if ansi_esc:
            ansi_esc = False
        elif c == "\\":
            ansi_esc = True
        elif c == "'":
            return j + 1
        j += 1
    return n


def _scan_balanced_paren(command: str, open_idx: int) -> int | None:
    """Return the index of the ')' matching command[open_idx] == '(', or None."""
    n = len(command)
    depth = 1
    j = open_idx + 1
    s_in = False
    d_in = False
    esc = False
    tok_start = True
    while j < n and depth > 0:
        c2 = command[j]
        if esc:
            esc = False
            tok_start = False
        elif c2 == "\\" and not s_in:
            esc = True
            tok_start = False
        elif c2 == "'" and not d_in:
            s_in = not s_in
            tok_start = False
        elif c2 == '"' and not s_in:
            d_in = not d_in
            tok_start = False
        elif not s_in and not d_in:
            if c2 == "$" and j + 1 < n and command[j + 1] == "'":
                j = _scan_ansi_c_quote(command, j)
                tok_start = False
                continue
            if c2 == "#" and tok_start:
                while j < n and command[j] != "\n":
                    j += 1
                tok_start = True
                continue
            if c2 == "(":
                depth += 1
                tok_start = True
            elif c2 == ")":
                depth -= 1
                if depth == 0:
                    return j
                tok_start = False
            elif c2 in (" ", "\t", "\n", ";", "&", "|"):
                tok_start = True
            else:
                tok_start = False
        j += 1
    return None


def _extract_heredoc_substitutions(body: str, _depth: int) -> list[str]:
    """Extract $(...) and backtick substitutions from an unquoted heredoc body."""
    if _depth > 8 or not body:
        return []
    extra: list[str] = []
    i = 0
    n = len(body)
    while i < n:
        ch = body[i]
        if ch == "\\":
            i += 2
            continue
        if ch == "$" and i + 1 < n and body[i + 1] == "(":
            close_idx = _scan_balanced_paren(body, i + 1)
            if close_idx is not None:
                inner = body[i + 2 : close_idx]
                extra.extend(_split_shell_subcommands(inner, _depth + 1))
                i = close_idx + 1
                continue
        if ch == "`":
            j = i + 1
            esc = False
            while j < n:
                c2 = body[j]
                if esc:
                    esc = False
                elif c2 == "\\":
                    esc = True
                elif c2 == "`":
                    break
                j += 1
            if j < n and body[j] == "`":
                inner = re.sub(r'\\([\\"$`])', r"\1", body[i + 1 : j])
                extra.extend(_split_shell_subcommands(inner, _depth + 1))
                i = j + 1
                continue
        i += 1
    return extra


def _parse_heredoc_delim(command: str, start: int) -> tuple[str, bool, int]:
    """Parse a heredoc delimiter token starting at start. Returns (delim, quoted, end_idx)."""
    n = len(command)
    k = start
    while k < n and command[k] in (" ", "\t"):
        k += 1
    delim_chars: list[str] = []
    quoted = False
    s_in = False
    d_in = False
    esc = False
    while k < n:
        c = command[k]
        if esc:
            delim_chars.append(c)
            esc = False
            k += 1
            continue
        if c == "\\" and not s_in:
            quoted = True
            esc = True
            k += 1
            continue
        if c == "'" and not d_in:
            quoted = True
            s_in = not s_in
            k += 1
            continue
        if c == '"' and not s_in:
            quoted = True
            d_in = not d_in
            k += 1
            continue
        if not s_in and not d_in and c in (" ", "\t", "\n", ";", "&", "|", "<", ">", "(", ")"):
            break
        delim_chars.append(c)
        k += 1
    return "".join(delim_chars), quoted, k


def _split_shell_subcommands(command: str, _depth: int = 0) -> list[str]:
    """Split a shell command on unquoted &&, ||, ;, |, &, newlines; skip # comments/heredocs; extract substitutions."""
    if _depth > 8:
        return [command]
    parts: list[str] = []
    extra_subs: list[str] = []
    pending_heredocs: list[tuple[str, bool, bool]] = []
    buf: list[str] = []
    in_single = False
    in_double = False
    escaped = False
    at_token_start = True
    i = 0
    n = len(command)
    while i < n:
        ch = command[i]
        if escaped:
            buf.append(ch)
            escaped = False
            at_token_start = False
            i += 1
            continue
        if ch == "\\" and not in_single:
            buf.append(ch)
            escaped = True
            at_token_start = False
            i += 1
            continue
        if ch == "'" and not in_double:
            in_single = not in_single
            buf.append(ch)
            at_token_start = False
            i += 1
            continue
        if ch == '"' and not in_single:
            in_double = not in_double
            buf.append(ch)
            at_token_start = False
            i += 1
            continue
        if not in_single:
            # Extract $(...) command substitutions (active both unquoted and double-quoted).
            if ch == "$" and i + 1 < n and command[i + 1] == "(":
                close_idx = _scan_balanced_paren(command, i + 1)
                if close_idx is not None:
                    inner = command[i + 2 : close_idx]
                    extra_subs.extend(_split_shell_subcommands(inner, _depth + 1))
                    buf.append(command[i : close_idx + 1])
                    i = close_idx + 1
                    at_token_start = False
                    continue
            # Extract backtick command substitutions (active both unquoted and double-quoted).
            if ch == "`":
                j = i + 1
                esc = False
                while j < n:
                    c2 = command[j]
                    if esc:
                        esc = False
                    elif c2 == "\\":
                        esc = True
                    elif c2 == "`":
                        break
                    j += 1
                if j < n and command[j] == "`":
                    inner = command[i + 1 : j]
                    if in_double:
                        inner = re.sub(r'\\([\\"$`])', r"\1", inner)
                    extra_subs.extend(_split_shell_subcommands(inner, _depth + 1))
                    buf.append(command[i : j + 1])
                    i = j + 1
                    at_token_start = False
                    continue
        if not in_single and not in_double:
            # Handle $'...' ANSI-C single-quoted strings with backslash escapes.
            if ch == "$" and i + 1 < n and command[i + 1] == "'":
                end_q = _scan_ansi_c_quote(command, i)
                buf.append(command[i:end_q])
                i = end_q
                at_token_start = False
                continue
            # Extract <(...) and >(...) process substitutions.
            if ch in ("<", ">") and i + 1 < n and command[i + 1] == "(":
                close_idx = _scan_balanced_paren(command, i + 1)
                if close_idx is not None:
                    inner = command[i + 2 : close_idx]
                    extra_subs.extend(_split_shell_subcommands(inner, _depth + 1))
                    buf.append(command[i : close_idx + 1])
                    i = close_idx + 1
                    at_token_start = False
                    continue
            # Recognize unquoted << / <<- heredocs (excluding <<< here-strings).
            if (
                ch == "<"
                and i + 1 < n
                and command[i + 1] == "<"
                and not (i + 2 < n and command[i + 2] == "<")
            ):
                k = i + 2
                strip_tabs = False
                if k < n and command[k] == "-":
                    strip_tabs = True
                    k += 1
                delim, quoted, end_k = _parse_heredoc_delim(command, k)
                if delim:
                    pending_heredocs.append((delim, strip_tabs, quoted))
                buf.append(command[i:end_k])
                i = end_k
                at_token_start = False
                continue
            # Skip unquoted `#` comments to end of line.
            if ch == "#" and at_token_start:
                while i < n and command[i] != "\n":
                    i += 1
                continue
            if ch == "\n":
                parts.append("".join(buf))
                buf = []
                at_token_start = True
                i += 1
                if pending_heredocs:
                    for delim, strip_tabs, quoted in pending_heredocs:
                        body_lines: list[str] = []
                        while i < n:
                            nl = command.find("\n", i)
                            if nl == -1:
                                line = command[i:]
                                i = n
                            else:
                                line = command[i:nl]
                                i = nl + 1
                            cmp_line = line.lstrip("\t") if strip_tabs else line
                            if cmp_line == delim:
                                break
                            body_lines.append(line)
                        if not quoted and body_lines:
                            extra_subs.extend(
                                _extract_heredoc_substitutions(
                                    "\n".join(body_lines), _depth + 1
                                )
                            )
                    pending_heredocs.clear()
                continue
            if ch == ";":
                parts.append("".join(buf))
                buf = []
                at_token_start = True
                i += 1
                continue
            if ch == "&":
                # Keep & inside fd redirections (>&, <&, &>, &>>) attached to the command.
                if i > 0 and command[i - 1] in (">", "<"):
                    buf.append(ch)
                    at_token_start = False
                    i += 1
                    continue
                if i + 1 < n and command[i + 1] == ">":
                    end_r = i + 3 if (i + 2 < n and command[i + 2] == ">") else i + 2
                    buf.append(command[i:end_r])
                    at_token_start = False
                    i = end_r
                    continue
                parts.append("".join(buf))
                buf = []
                at_token_start = True
                if i + 1 < n and command[i + 1] == "&":
                    i += 2
                else:
                    i += 1
                continue
            if ch == "|":
                parts.append("".join(buf))
                buf = []
                at_token_start = True
                if i + 1 < n and command[i + 1] == "|":
                    i += 2
                else:
                    i += 1
                continue
            if ch in (" ", "\t", "("):
                at_token_start = True
            else:
                at_token_start = False
        buf.append(ch)
        i += 1
    if buf:
        parts.append("".join(buf))
    parts.extend(extra_subs)
    return parts


def _normalize_subcommand(sub: str) -> str:
    s = re.sub(r"\\\r?\n", "", sub).strip()
    while True:
        prev = s
        # Strip wrapping subshell/group delimiters.
        while s and s[0] in ("(", "{"):
            s = s[1:].lstrip()
        # Strip trailing fd/output redirections before closing ) / }.
        s = _TRAILING_REDIR_RE.sub("", s).rstrip()
        while s and s[-1] in (")", "}"):
            s = s[:-1].rstrip()
        # Strip leading POSIX control keywords (if, then, elif, else, do, while, until, !, time).
        m = _POSIX_KEYWORD_RE.match(s)
        if m:
            s = s[m.end() :].lstrip()
        # Strip leading NAME=VALUE environment assignments (e.g. GH_PAGER=cat).
        m = _ENV_ASSIGN_RE.match(s)
        if m:
            s = s[m.end() :].lstrip()
        # Strip leading `command` / `env` and execution wrappers.
        for wrapper_re in (
            _COMMAND_PREFIX_RE,
            _ENV_PREFIX_RE,
            _WRAPPER_SIMPLE_RE,
            _NICE_PREFIX_RE,
            _TIMEOUT_PREFIX_RE,
            _STDBUF_PREFIX_RE,
        ):
            m = wrapper_re.match(s)
            if m:
                s = s[m.end() :].lstrip()
        if s == prev:
            break
    return s


def _matches_single_bash_deny(command: str) -> bool:
    cmd = re.sub(r"[ \t]+", " ", re.sub(r"\\\r?\n", "", command)).strip()
    if not cmd:
        return False
    for pattern in _BASH_DENY_PATTERNS:
        if pattern.endswith(" *"):
            prefix = pattern[:-2]
            if cmd == prefix or cmd.startswith(prefix + " "):
                return True
        elif fnmatch.fnmatchcase(cmd, pattern):
            return True
    return False


def _matches_bash_deny(command: str) -> bool:
    cmd = command.strip()
    if not cmd:
        return False
    if _matches_single_bash_deny(cmd):
        return True
    for raw_sub in _split_shell_subcommands(cmd):
        if _matches_single_bash_deny(raw_sub):
            return True
        norm = _normalize_subcommand(raw_sub)
        if norm and _matches_single_bash_deny(norm):
            return True
    return False


def classify_permission_denials(
    denials: Any,
) -> tuple[list[Any], list[Any]]:
    """Split permission_denials into (expected, unexpected) using DISALLOWED_TOOLS_LIST."""
    if not denials:
        return [], []
    if not isinstance(denials, list):
        return [], [denials]

    expected: list[Any] = []
    unexpected: list[Any] = []
    for item in denials:
        if isinstance(item, str):
            stripped = item.strip()
            if stripped in _EXACT_TOOL_DENIES:
                expected.append(item)
            elif stripped.startswith("Bash(") and stripped.endswith(")"):
                inner = stripped[len("Bash(") : -1]
                if _matches_bash_deny(inner):
                    expected.append(item)
                else:
                    unexpected.append(item)
            elif _matches_bash_deny(stripped):
                expected.append(item)
            else:
                unexpected.append(item)
            continue

        if isinstance(item, dict):
            tool_name = str(item.get("tool_name") or item.get("tool") or "").strip()
            if tool_name in _EXACT_TOOL_DENIES:
                expected.append(item)
                continue
            if tool_name == "Bash":
                tool_input = item.get("tool_input")
                cmd = ""
                if isinstance(tool_input, dict):
                    cmd = str(tool_input.get("command") or "")
                elif isinstance(item.get("command"), str):
                    cmd = item["command"]
                if _matches_bash_deny(cmd):
                    expected.append(item)
                else:
                    unexpected.append(item)
                continue

        unexpected.append(item)

    return expected, unexpected


def validate_verdict_payload(payload: Any) -> tuple[bool, str | None]:
    """Validate Stage 2 structured JSON output invariants."""
    if not isinstance(payload, dict):
        return False, "structured_output is missing or not a JSON object"
    extra_keys = set(payload.keys()) - {"verdict", "findings"}
    if extra_keys:
        return False, f"unexpected top-level keys: {sorted(extra_keys)}"
    verdict = payload.get("verdict")
    findings = payload.get("findings")
    if verdict not in {"CLEAN", "BUGS_FOUND"}:
        return False, f"invalid verdict: {verdict!r}"
    if not isinstance(findings, list):
        return False, "findings must be a list"
    if verdict == "CLEAN" and len(findings) != 0:
        return False, "verdict CLEAN must have empty findings list"
    if verdict == "BUGS_FOUND" and len(findings) < 1:
        return False, "verdict BUGS_FOUND must have at least one finding"
    required = {"file", "line", "title", "evidence", "fix_guidance"}
    for idx, finding in enumerate(findings):
        if not isinstance(finding, dict):
            return False, f"findings[{idx}] must be an object"
        missing = required - set(finding.keys())
        if missing:
            return False, f"findings[{idx}] missing keys: {sorted(missing)}"
        extra = set(finding.keys()) - required
        if extra:
            return False, f"findings[{idx}] unexpected keys: {sorted(extra)}"
        for str_key in ("file", "title", "evidence", "fix_guidance"):
            val = finding.get(str_key)
            if not isinstance(val, str) or not val.strip():
                return False, f"findings[{idx}].{str_key} must be a non-empty string"
        line = finding.get("line")
        if not isinstance(line, int) or isinstance(line, bool):
            return False, f"findings[{idx}].line must be an integer"
    return True, None


def _run_git(worktree: str, args: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", worktree, *args],
        text=True,
        capture_output=True,
        check=False,
    )


def _git_realpath(path: str, *args: str) -> str | None:
    proc = _run_git(path, list(args))
    if proc.returncode != 0:
        return None
    out = proc.stdout.strip()
    if not out:
        return None
    return os.path.realpath(out)


def _can_clean_probe_residue(worktree: str, lead_workspace: str) -> bool:
    """Positively authorize Cases 2-4 cleanup ONLY for a linked worktree of lead_workspace."""
    wt_gitdir = _git_realpath(worktree, "rev-parse", "--path-format=absolute", "--git-dir")
    wt_common = _git_realpath(worktree, "rev-parse", "--path-format=absolute", "--git-common-dir")
    lead_gitdir = _git_realpath(lead_workspace, "rev-parse", "--path-format=absolute", "--git-dir")
    lead_common = _git_realpath(
        lead_workspace, "rev-parse", "--path-format=absolute", "--git-common-dir"
    )
    if not (wt_gitdir and wt_common and lead_gitdir and lead_common):
        return False
    # Must share lead_workspace's common dir, be a linked worktree (not primary/submodule),
    # and NOT be the lead_workspace worktree itself.
    return (
        wt_common == lead_common
        and wt_gitdir != wt_common
        and wt_gitdir != lead_gitdir
    )


def _read_remote_head_sha(worktree: str, remote: str, branch: str) -> tuple[str | None, str | None]:
    """Return (sha, error). Parses bare first-field SHA of exact refs/heads/<branch>."""
    full_ref = f"refs/heads/{branch}"
    proc = _run_git(worktree, ["ls-remote", "--heads", remote, full_ref])
    if proc.returncode != 0:
        return None, f"ls-remote failed (rc={proc.returncode}): {proc.stderr.strip()}"
    matches: list[str] = []
    for line in proc.stdout.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[1] == full_ref:
            matches.append(parts[0])
    if len(matches) != 1:
        return None, f"expected 1 ls-remote match for {full_ref}, got {len(matches)}"
    sha = matches[0]
    if not _SHA_RE.match(sha):
        return None, f"invalid SHA from ls-remote: {sha!r}"
    return sha, None


def _read_shas(
    worktree: str,
    remote: str,
    branch: str,
) -> tuple[dict[str, str | None], list[str]]:
    errors: list[str] = []

    head_proc = _run_git(worktree, ["rev-parse", "HEAD"])
    local_head = head_proc.stdout.strip() if head_proc.returncode == 0 else None
    if not local_head:
        errors.append(f"failed to read HEAD: {head_proc.stderr.strip()}")

    branch_ref = f"refs/heads/{branch}"
    ref_proc = _run_git(worktree, ["show-ref", "--hash", "--verify", branch_ref])
    branch_ref_sha = ref_proc.stdout.strip() if ref_proc.returncode == 0 else None

    remote_sha, remote_err = _read_remote_head_sha(worktree, remote, branch)
    if remote_err:
        errors.append(remote_err)

    return (
        {
            "local_head_sha": local_head,
            "branch_ref_sha": branch_ref_sha,
            "remote_head_sha": remote_sha,
        },
        errors,
    )


def _check_status_clean(worktree: str) -> tuple[int, str, str]:
    proc = _run_git(worktree, ["status", "--porcelain", "-unormal"])
    return proc.returncode, proc.stdout, proc.stderr


def _read_symbolic_head(worktree: str) -> tuple[str | None, str | None]:
    """Return (symbolic_ref_or_None_if_detached, error_message_or_None)."""
    proc = _run_git(worktree, ["symbolic-ref", "-q", "HEAD"])
    if proc.returncode == 0:
        return proc.stdout.strip() or None, None
    if proc.returncode == 1 and not proc.stderr.strip():
        return None, None
    return None, f"failed to read symbolic HEAD (rc={proc.returncode}): {proc.stderr.strip()}"


class _TerminationSignal(BaseException):
    """Raised on SIGTERM/SIGHUP so the wrapper reaps children before exiting."""

    def __init__(self, signum: int) -> None:
        super().__init__(f"terminated by signal {signum}")
        self.signum = signum


def _verify_base_ref(worktree: str, base_ref: str) -> tuple[str | None, str | None]:
    proc = _run_git(worktree, ["rev-parse", "--verify", "--quiet", f"{base_ref}^{{commit}}"])
    sha = proc.stdout.strip() if proc.returncode == 0 else ""
    if proc.returncode == 0 and _SHA_RE.match(sha):
        return sha, None
    err = proc.stderr.strip() or "does not resolve to a commit"
    return None, f"invalid or missing --base-ref {base_ref!r}: {err}"


def _read_all_refs(worktree: str) -> tuple[dict[str, str], str | None]:
    proc = _run_git(worktree, ["for-each-ref", "--format=%(refname) %(objectname)"])
    if proc.returncode != 0:
        return {}, f"failed to snapshot local refs (rc={proc.returncode}): {proc.stderr.strip()}"
    refs: dict[str, str] = {}
    for line in proc.stdout.splitlines():
        if not line.strip():
            continue
        refname, oid = line.rsplit(" ", 1)
        refs[refname] = oid
    return refs, None


def _resolve_claude_bin(claude_bin: str) -> str | None:
    if os.sep in claude_bin or (os.altsep and os.altsep in claude_bin):
        if os.path.isfile(claude_bin) and os.access(claude_bin, os.X_OK):
            return os.path.abspath(claude_bin)
        return None
    found = shutil.which(claude_bin)
    return os.path.abspath(found) if found else None


def _extract_cost_and_usage(
    envelope: dict[str, Any] | None,
    max_budget_usd: float | None,
) -> tuple[float | None, bool, Any]:
    usage = envelope.get("usage") if isinstance(envelope, dict) else None
    raw_cost = envelope.get("total_cost_usd") if isinstance(envelope, dict) else None
    if (
        isinstance(raw_cost, (int, float))
        and not isinstance(raw_cost, bool)
        and math.isfinite(float(raw_cost))
    ):
        return float(raw_cost), False, usage
    if max_budget_usd is not None and max_budget_usd > 0:
        return float(max_budget_usd), True, usage
    return None, False, usage


def _parse_envelope(stdout_text: str) -> dict[str, Any] | None:
    text = (stdout_text or "").strip()
    if not text:
        return None
    try:
        parsed = json.loads(text)
    except ValueError:
        return None
    return parsed if isinstance(parsed, dict) else None


def _get_sid(pid: int) -> int | None:
    try:
        return os.getsid(pid)
    except (AttributeError, OSError):
        return None


def _list_own_processes_darwin(uid: int) -> dict[int, tuple[int, int, str, str]] | None:
    """List own-UID processes via libSystem proc_listallpids/proc_pidinfo (Seatbelt-safe)."""
    lib = _get_darwin_libsystem()
    if lib is None:
        return None
    try:
        count = lib.proc_listallpids(None, 0)
        if count <= 0:
            return None
        cap = count + 64
        pids = None
        npids = 0
        for _ in range(3):
            pids = (ctypes.c_int * cap)()
            # NOTE: libSystem proc_listallpids returns a PID COUNT, NOT a byte count!
            ret = lib.proc_listallpids(pids, ctypes.sizeof(pids))
            if ret <= 0:
                return None
            if ret < cap:
                npids = ret
                break
            cap = ret * 2
        else:
            npids = len(pids) if pids is not None else 0
        if pids is None:
            return None
        procs: dict[int, tuple[int, int, str, str]] = {}
        info = ctypes.create_string_buffer(_DARWIN_BSDINFO_SIZE)
        for i in range(npids):
            pid = int(pids[i])
            if pid <= 0:
                continue
            ret = lib.proc_pidinfo(pid, _DARWIN_PROC_PIDTBSDINFO, 0, info, _DARWIN_BSDINFO_SIZE)
            if ret != _DARWIN_BSDINFO_SIZE:
                continue
            _flags, status, _xstatus, pbi_pid, pbi_ppid, pbi_uid = struct.unpack_from(
                "<6I", info, 0
            )
            if pbi_uid != uid:
                continue
            pbi_pgid = struct.unpack_from("<I", info, 100)[0]
            tvsec, tvusec = struct.unpack_from("<2Q", info, 120)
            state = "Z" if status == _DARWIN_SZOMB else "R"
            lstart = f"{tvsec}.{tvusec}"
            procs[int(pbi_pid)] = (int(pbi_ppid), int(pbi_pgid), state, lstart)
        return procs
    except (OSError, ValueError, struct.error, ctypes.ArgumentError):
        return None


def _find_env_marked_pids_darwin(
    run_id: str,
    own_pids: dict[int, tuple[int, int, str, str]],
) -> set[int] | None:
    """Find own-UID processes carrying SDD_BUG_CATCHER_RUN_ID via KERN_PROCARGS2."""
    lib = _get_darwin_libsystem()
    if lib is None:
        return None
    target = f"{RUN_ID_ENV_KEY}={run_id}".encode("utf-8")
    found: set[int] = set()
    for pid, (_ppid, _pgid, state, _lstart) in own_pids.items():
        if state.startswith("Z"):
            continue
        try:
            mib = (ctypes.c_int * 3)(_DARWIN_CTL_KERN, _DARWIN_KERN_PROCARGS2, pid)
            size = ctypes.c_size_t(0)
            if lib.sysctl(mib, 3, None, ctypes.byref(size), None, 0) != 0 or size.value < 4:
                continue
            buf_len = size.value + 4096
            buf = ctypes.create_string_buffer(buf_len)
            size2 = ctypes.c_size_t(buf_len)
            if lib.sysctl(mib, 3, buf, ctypes.byref(size2), None, 0) != 0 or size2.value < 4:
                continue
            raw = buf.raw[: size2.value]
            argc = struct.unpack_from("<i", raw, 0)[0]
            if argc < 0:
                continue
            idx = 4
            raw_len = len(raw)
            # Skip exec_path NUL-terminated string.
            nul = raw.find(b"\x00", idx)
            if nul == -1:
                continue
            idx = nul
            # Skip NUL padding between exec_path and argv/env region.
            while idx < raw_len and raw[idx] == 0:
                idx += 1
            # Do NOT skip `argc` NUL-terminated entries: Node.js/libuv `process.title`
            # mutations overwrite interior NULs, shifting envp earlier. Searching all
            # NUL-delimited tokens after exec_path is safe because RUN_ID is a random
            # per-run UUID and _collect_live_matches excludes ancestor PIDs.
            if idx < raw_len and target in raw[idx:].split(b"\x00"):
                found.add(pid)
        except (OSError, ValueError, struct.error, ctypes.ArgumentError):
            continue
    return found


def _list_own_processes_procfs(uid: int) -> dict[int, tuple[int, int, str, str]]:
    """Return {pid: (ppid, pgid, state, lstart)} for own-UID processes on Linux."""
    procs: dict[int, tuple[int, int, str, str]] = {}
    if not os.path.isdir("/proc"):
        return procs
    try:
        entries = os.listdir("/proc")
    except OSError:
        return procs
    for entry in entries:
        if not entry.isdigit():
            continue
        pid = int(entry)
        try:
            st = os.stat(f"/proc/{pid}")
            if st.st_uid != uid:
                continue
            with open(f"/proc/{pid}/stat", encoding="utf-8", errors="replace") as fh:
                stat_text = fh.read()
            rparen = stat_text.rfind(")")
            if rparen == -1:
                continue
            fields = stat_text[rparen + 2 :].split()
            if len(fields) < 20:
                continue
            state = fields[0]
            ppid = int(fields[1])
            pgid = int(fields[2])
            lstart = fields[19]  # starttime jiffies — immutable per process lifetime
            procs[pid] = (ppid, pgid, state, lstart)
        except (OSError, ValueError):
            continue
    return procs


def _list_own_processes_ps(uid: int) -> dict[int, tuple[int, int, str, str]]:
    """Return {pid: (ppid, pgid, state, lstart)} for own-UID processes via ps."""
    try:
        res = subprocess.run(
            ["ps", "-u", str(uid), "-o", "pid=,ppid=,pgid=,state=,lstart="],
            text=True,
            errors="replace",
            capture_output=True,
            check=False,
        )
    except OSError:
        return {}
    procs: dict[int, tuple[int, int, str, str]] = {}
    if res.returncode != 0:
        return procs
    for line in res.stdout.splitlines():
        parts = line.split()
        if len(parts) < 5:
            continue
        try:
            pid = int(parts[0])
            ppid = int(parts[1])
            pgid = int(parts[2])
        except ValueError:
            continue
        state = parts[3]
        lstart = " ".join(parts[4:])
        procs[pid] = (ppid, pgid, state, lstart)
    return procs


def _list_own_processes(uid: int) -> dict[int, tuple[int, int, str, str]]:
    if os.path.isdir("/proc"):
        return _list_own_processes_procfs(uid)
    if sys.platform == "darwin":
        darwin_procs = _list_own_processes_darwin(uid)
        if darwin_procs is not None:
            return darwin_procs
    return _list_own_processes_ps(uid)


def _find_env_marked_pids(
    uid: int,
    run_id: str,
    own_pids: dict[int, tuple[int, int, str, str]] | None = None,
) -> set[int]:
    """Find live own-UID processes carrying SDD_BUG_CATCHER_RUN_ID=<run_id>."""
    needle = f"{RUN_ID_ENV_KEY}={run_id}"
    found: set[int] = set()
    if os.path.isdir("/proc"):
        target = needle.encode("utf-8")
        try:
            entries = os.listdir("/proc")
        except OSError:
            return found
        for entry in entries:
            if not entry.isdigit():
                continue
            pid = int(entry)
            try:
                if os.stat(f"/proc/{pid}").st_uid != uid:
                    continue
                with open(f"/proc/{pid}/environ", "rb") as fh:
                    blob = fh.read()
                if target in blob.split(b"\0"):
                    found.add(pid)
            except OSError:
                continue
        return found

    if sys.platform == "darwin":
        procs = own_pids if own_pids is not None else (_list_own_processes_darwin(uid) or {})
        darwin_found = _find_env_marked_pids_darwin(run_id, procs)
        if darwin_found is not None:
            return darwin_found

    # macOS / BSD fallback: `ps -ww -E -u <uid>` exposes env on non-SIP binaries
    # (mixing bare `eww` with `-u <uid> -o` fails on Darwin with illegal argument -o).
    token_re = re.compile(rf"(?:^|\s){re.escape(needle)}(?:\s|$)")
    try:
        res = subprocess.run(
            ["ps", "-ww", "-E", "-u", str(uid), "-o", "pid=,pgid=,state=,command="],
            text=True,
            errors="replace",
            capture_output=True,
            check=False,
        )
    except OSError:
        return found
    if res.returncode != 0:
        return found
    for line in res.stdout.splitlines():
        parts = line.split(None, 3)
        if len(parts) < 4:
            continue
        try:
            pid = int(parts[0])
        except ValueError:
            continue
        state = parts[2]
        if state.startswith("Z"):
            continue
        if token_re.search(parts[3]):
            found.add(pid)
    return found


def _build_children_map(
    procs: dict[int, tuple[int, int, str, str]],
) -> dict[int, list[int]]:
    children: dict[int, list[int]] = {}
    for pid, (ppid, _pgid, _state, _lstart) in procs.items():
        children.setdefault(ppid, []).append(pid)
    return children


def _collect_descendants(
    roots: set[int],
    children_map: dict[int, list[int]],
) -> set[int]:
    seen: set[int] = set()
    stack = list(roots)
    while stack:
        cur = stack.pop()
        if cur in seen:
            continue
        seen.add(cur)
        for child in children_map.get(cur, ()):
            if child not in seen:
                stack.append(child)
    return seen


def _ancestor_pids(
    start_pid: int,
    procs: dict[int, tuple[int, int, str, str]],
) -> set[int]:
    ancestors: set[int] = set()
    cur = start_pid
    for _ in range(128):
        if cur in ancestors or cur <= 1:
            break
        ancestors.add(cur)
        info = procs.get(cur)
        if info is None:
            break
        cur = info[0]
    return ancestors


def _pid_exists(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


class _ProcessTracker:
    """Polls own-UID process table to record descendants, pgids, and sids."""

    def __init__(
        self,
        proc: subprocess.Popen[bytes],
        run_id: str,
        start_new_session: bool = True,
    ) -> None:
        self._proc = proc
        self.root_pid = proc.pid
        self.run_id = run_id
        self.uid = os.getuid()
        self.own_pid = os.getpid()
        self.own_pgid = os.getpgrp()
        self.own_sid = _get_sid(0)
        self._root_sid: int | None = None
        self._lock = threading.Lock()
        self.recorded_pids: dict[int, str] = {}
        self.recorded_pgids: set[int] = set()
        self.recorded_sids: set[int] = set()
        if self.root_pid != self.own_pid:
            self.recorded_pgids.add(self.root_pid)
            root_sid = _get_sid(self.root_pid)
            if root_sid is None and start_new_session:
                root_sid = self.root_pid
            if root_sid is not None and root_sid != self.own_sid:
                self._root_sid = root_sid
                self.recorded_sids.add(root_sid)
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, daemon=True)

    def start(self) -> None:
        self.snapshot()
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=1.0)

    def snapshot(self) -> None:
        # Read returncode without calling poll() from the background thread.
        root_alive = self._proc.returncode is None
        procs = _list_own_processes(self.uid)
        children_map = _build_children_map(procs)
        ancestors = _ancestor_pids(self.own_pid, procs)
        with self._lock:
            # Prune dead PIDs, PGIDs, and SIDs to prevent PID-reuse adoption.
            if procs:
                live_pgids = {
                    pgid
                    for pid, (_ppid, pgid, state, _lstart) in procs.items()
                    if pid not in ancestors and not state.startswith("Z")
                }
                live_sids = {
                    sid
                    for pid, (_ppid, _pgid, state, _lstart) in procs.items()
                    if pid not in ancestors
                    and not state.startswith("Z")
                    and (sid := _get_sid(pid)) is not None
                }
                self.recorded_pids = {
                    pid: lstart
                    for pid, lstart in self.recorded_pids.items()
                    if (info := procs.get(pid)) is not None and info[3] == lstart
                }
                self.recorded_pgids = {
                    pgid
                    for pgid in self.recorded_pgids
                    if pgid in live_pgids or (root_alive and pgid == self.root_pid)
                }
                self.recorded_sids = {
                    sid
                    for sid in self.recorded_sids
                    if sid in live_sids or (root_alive and sid == self._root_sid)
                }

            roots: set[int] = set()
            if root_alive:
                roots.add(self.root_pid)
            for pid, lstart in list(self.recorded_pids.items()):
                info = procs.get(pid)
                if info is not None and info[3] == lstart:
                    roots.add(pid)
            for pid, (_ppid, pgid, state, _lstart) in procs.items():
                if pid in ancestors or state.startswith("Z"):
                    continue
                if pgid in self.recorded_pgids:
                    roots.add(pid)
                    continue
                sid = _get_sid(pid)
                if sid is not None and sid in self.recorded_sids:
                    roots.add(pid)
            desc = _collect_descendants(roots, children_map)
            for pid in desc:
                if pid in ancestors:
                    continue
                info = procs.get(pid)
                if info is None:
                    continue
                _ppid, pgid, state, lstart = info
                if state.startswith("Z"):
                    continue
                self.recorded_pids[pid] = lstart
                if pgid != self.own_pgid and pgid > 1:
                    self.recorded_pgids.add(pgid)
                sid = _get_sid(pid)
                if sid is not None and sid != self.own_sid and sid > 1:
                    self.recorded_sids.add(sid)

    def _collect_live_matches(
        self, proc: subprocess.Popen[bytes]
    ) -> tuple[set[int], set[int]]:
        root_alive = proc.poll() is None
        procs = _list_own_processes(self.uid)
        children_map = _build_children_map(procs)
        ancestors = _ancestor_pids(self.own_pid, procs)
        env_pids = _find_env_marked_pids(self.uid, self.run_id, own_pids=procs)
        with self._lock:
            rec_pids = dict(self.recorded_pids)
            rec_pgids = set(self.recorded_pgids)
            rec_sids = set(self.recorded_sids)

        roots: set[int] = set()
        for pid, (_ppid, pgid, state, lstart) in procs.items():
            if pid in ancestors or state.startswith("Z"):
                continue
            matched = False
            if pid in env_pids:
                matched = True
            elif pgid in rec_pgids:
                matched = True
            else:
                sid = _get_sid(pid)
                if sid is not None and sid in rec_sids:
                    matched = True
            if not matched and rec_pids.get(pid) == lstart:
                matched = True
            if matched:
                roots.add(pid)

        all_targets = {
            pid
            for pid in _collect_descendants(roots, children_map)
            if pid not in ancestors
            and pid in procs
            and not procs[pid][2].startswith("Z")
        }

        target_pgids: set[int] = set()
        # Fallback when process table listing is empty/unavailable: keep root_pid
        # and recorded PIDs alive-probed via os.kill(pid, 0) so SIGTERM grace runs.
        if not procs:
            if root_alive and self.root_pid not in ancestors:
                all_targets.add(self.root_pid)
                if self.root_pid != self.own_pgid and self.root_pid > 1:
                    target_pgids.add(self.root_pid)
            for pid in rec_pids:
                if pid not in ancestors and _pid_exists(pid):
                    all_targets.add(pid)
        else:
            if root_alive and self.root_pid not in ancestors:
                root_info = procs.get(self.root_pid)
                if root_info is None or not root_info[2].startswith("Z"):
                    all_targets.add(self.root_pid)
            # Derive target_pgids strictly from currently matched live processes.
            for pid in all_targets:
                info = procs.get(pid)
                if info is not None and info[1] != self.own_pgid and info[1] > 1:
                    target_pgids.add(info[1])
        return all_targets, target_pgids

    def _signal_targets(
        self,
        pids: set[int],
        pgids: set[int],
        sig: int,
    ) -> None:
        for pgid in pgids:
            try:
                os.killpg(pgid, sig)
            except OSError:
                pass
        for pid in pids:
            try:
                os.kill(pid, sig)
            except OSError:
                pass

    def reap_all(self, proc: subprocess.Popen[bytes]) -> list[int]:
        """Unconditionally terminate and reap all matched processes. Returns surviving PIDs."""
        pids, pgids = self._collect_live_matches(proc)
        if pids:
            self._signal_targets(pids, pgids, signal.SIGTERM)
            deadline = time.monotonic() + SIGTERM_WAIT_SECONDS
            while time.monotonic() < deadline:
                proc.poll()
                pids, pgids = self._collect_live_matches(proc)
                if not pids:
                    break
                time.sleep(POLL_INTERVAL_SECONDS)
            if pids:
                self._signal_targets(pids, pgids, signal.SIGKILL)
                kill_deadline = time.monotonic() + 1.0
                while time.monotonic() < kill_deadline:
                    proc.poll()
                    pids, _pgids = self._collect_live_matches(proc)
                    if not pids:
                        break
                    time.sleep(POLL_INTERVAL_SECONDS)

        try:
            proc.wait(timeout=1.0)
        except subprocess.TimeoutExpired:
            try:
                proc.kill()
                proc.wait(timeout=1.0)
            except OSError:
                pass
        except OSError:
            pass

        survivors, _ = self._collect_live_matches(proc)
        return sorted(survivors)

    def _loop(self) -> None:
        while not self._stop.is_set():
            self.snapshot()
            self._stop.wait(POLL_INTERVAL_SECONDS)


def _emit(payload: dict[str, Any], exit_code: int) -> int:
    sys.stdout.write(json.dumps(payload) + "\n")
    sys.stdout.flush()
    return exit_code


def _floor_budget_usd(value: float) -> float:
    """Floor positive budget to 6 decimal places (never round up past share)."""
    return math.floor(value * BUDGET_QUANTUM_SCALE) / BUDGET_QUANTUM_SCALE


def _format_budget_usd(value: float) -> str:
    floored = _floor_budget_usd(value)
    if floored <= 0.0:
        return "0"
    formatted = f"{floored:.6f}".rstrip("0").rstrip(".")
    return formatted if formatted else "0"


def _pump_stdin(pipe: Any, text: str) -> None:
    try:
        pipe.write(text.encode("utf-8"))
        pipe.flush()
    except OSError:
        pass
    finally:
        try:
            pipe.close()
        except OSError:
            pass


def _drain_stream(pipe: Any, chunks: list[bytes]) -> None:
    fd = pipe.fileno()
    try:
        while True:
            data = os.read(fd, 65536)
            if not data:
                break
            chunks.append(data)
    except OSError:
        pass


def cmd_run(args: argparse.Namespace) -> int:
    worktree = os.path.abspath(args.worktree)
    lead_workspace = os.path.abspath(args.lead_workspace)
    canonical_wt = os.path.realpath(worktree)
    canonical_lead = os.path.realpath(lead_workspace)

    if args.timeout_minutes <= 0:
        return _emit(
            {
                "status": "runtime_error",
                "error": "--timeout-minutes must be > 0",
                "total_cost_usd": 0.0,
                "cost_estimated_from_max_budget": False,
            },
            EXIT_RUNTIME_ERROR,
        )

    max_budget_usd: float | None = None
    sub_quantum_budget = False
    if args.max_budget_usd is not None:
        if args.max_budget_usd <= 0:
            return _emit(
                {
                    "status": "runtime_error",
                    "error": "--max-budget-usd must be > 0 when passed",
                    "total_cost_usd": 0.0,
                    "cost_estimated_from_max_budget": False,
                },
                EXIT_RUNTIME_ERROR,
            )
        floored_budget = _floor_budget_usd(float(args.max_budget_usd))
        if floored_budget <= 0.0:
            sub_quantum_budget = True
        else:
            max_budget_usd = floored_budget

    # 1. Verify worktree is itself a git worktree root (prevents parent-repo walk-up).
    wt_toplevel = _git_realpath(worktree, "rev-parse", "--show-toplevel")
    if wt_toplevel is None or wt_toplevel != canonical_wt:
        return _emit(
            {
                "status": "integrity_error",
                "phase": "pre_run",
                "review_outcome": "needs-human",
                "error": (
                    f"worktree path is not a git worktree root: {canonical_wt} "
                    f"(resolved toplevel: {wt_toplevel})"
                ),
                "total_cost_usd": 0.0,
                "cost_estimated_from_max_budget": False,
                "usage": None,
            },
            EXIT_INTEGRITY_ERROR,
        )

    can_clean_residue = _can_clean_probe_residue(worktree, lead_workspace)

    # 2. Mandatory pre-run cleanliness & 3-SHA verification (BEFORE launching claude).
    st_rc, st_out, st_err = _check_status_clean(worktree)
    if st_rc != 0 or st_out.strip() != "":
        return _emit(
            {
                "status": "integrity_error",
                "phase": "pre_run",
                "review_outcome": "needs-human",
                "error": (
                    f"pre-run status --porcelain -unormal failed (rc={st_rc}): {st_err.strip()}"
                    if st_rc != 0
                    else "pre-run worktree is dirty"
                ),
                "dirty_files": [line for line in st_out.splitlines() if line],
                "total_cost_usd": 0.0,
                "cost_estimated_from_max_budget": False,
                "usage": None,
            },
            EXIT_INTEGRITY_ERROR,
        )

    pre_shas, pre_sha_errors = _read_shas(worktree, args.remote, args.branch)
    pre_symbolic_head, pre_sym_err = _read_symbolic_head(worktree)
    _base_ref_sha, base_ref_err = _verify_base_ref(worktree, args.base_ref)
    pre_refs, pre_refs_err = _read_all_refs(worktree)
    expected_ref = f"refs/heads/{args.branch}"
    wrong_branch = pre_symbolic_head is not None and pre_symbolic_head != expected_ref
    attached = pre_symbolic_head == expected_ref
    if (
        base_ref_err
        or pre_refs_err
        or pre_sym_err
        or wrong_branch
        or pre_sha_errors
        or not pre_shas["remote_head_sha"]
        or pre_shas["local_head_sha"] != pre_shas["remote_head_sha"]
        or pre_shas["local_head_sha"] != args.expected_head_sha
        or (attached and pre_shas["branch_ref_sha"] != args.expected_head_sha)
    ):
        err_parts: list[str] = []
        if base_ref_err:
            err_parts.append(base_ref_err)
        if pre_refs_err:
            err_parts.append(pre_refs_err)
        if pre_sym_err:
            err_parts.append(pre_sym_err)
        if wrong_branch:
            err_parts.append(
                f"pre-run HEAD attached to unexpected branch: {pre_symbolic_head} (expected {expected_ref} or detached)"
            )
        err_parts.extend(pre_sha_errors)
        err_payload: dict[str, Any] = {
            "status": "integrity_error",
            "phase": "pre_run",
            "review_outcome": "needs-human",
            "error": "; ".join(err_parts) or "pre-run SHA mismatch",
            "expected_head_sha": args.expected_head_sha,
            "pre_shas": pre_shas,
            "pre_symbolic_head": pre_symbolic_head,
            "attached": attached,
            "total_cost_usd": 0.0,
            "cost_estimated_from_max_budget": False,
            "usage": None,
        }
        if base_ref_err:
            err_payload["base_ref"] = args.base_ref
        return _emit(err_payload, EXIT_INTEGRITY_ERROR)

    # 2b. Refuse sub-quantum budgets ONLY after pre-run integrity checks pass.
    if sub_quantum_budget:
        return _emit(
            {
                "status": "error_max_budget_usd",
                "subtype": "error_max_budget_usd",
                "error": "remaining budget is below minimum dispatchable quantum (0.000001 USD)",
                "total_cost_usd": 0.0,
                "cost_estimated_from_max_budget": False,
                "usage": None,
            },
            EXIT_MAX_BUDGET,
        )

    # 3. Check claude CLI presence ($0, no launch).
    claude_path = _resolve_claude_bin(args.claude_bin)
    if not claude_path:
        return _emit(
            {
                "status": "claude_cli_absent",
                "fallback_reason": "claude-cli-absent",
                "error": f"claude binary not found: {args.claude_bin}",
                "total_cost_usd": 0.0,
                "cost_estimated_from_max_budget": False,
                "usage": None,
            },
            EXIT_CLAUDE_ABSENT,
        )

    # 4. Render prompt & launch isolated claude -p subprocess.
    try:
        focus = _read_optional_file(args.focus_file)
        digest = _read_optional_file(args.digest_file)
    except (OSError, UnicodeDecodeError) as exc:
        return _emit(
            {
                "status": "runtime_error",
                "error": f"failed to read focus/digest file: {exc}",
                "total_cost_usd": 0.0,
                "cost_estimated_from_max_budget": False,
                "usage": None,
            },
            EXIT_RUNTIME_ERROR,
        )
    prompt = render_prompt(canonical_wt, args.base_ref, focus=focus, digest=digest)

    cmd = [
        claude_path,
        "-p",
        "--model",
        args.model,
        "--effort",
        args.effort,
        "--output-format",
        "json",
        "--json-schema",
        VERDICT_SCHEMA_JSON,
        "--no-session-persistence",
        "--safe-mode",
        "--allowedTools",
        ALLOWED_TOOLS,
        "--disallowedTools",
        DISALLOWED_TOOLS,
    ]
    if max_budget_usd is not None:
        cmd.extend(["--max-budget-usd", _format_budget_usd(max_budget_usd)])

    run_id = str(uuid.uuid4())
    env = dict(os.environ)
    env[RUN_ID_ENV_KEY] = run_id

    timeout_seconds = float(args.timeout_minutes) * 60.0
    timed_out = False
    stdout_chunks: list[bytes] = []
    stderr_chunks: list[bytes] = []
    returncode: int | None = None
    unreaped_pids: list[int] = []
    proc: subprocess.Popen[bytes] | None = None
    tracker: _ProcessTracker | None = None
    stdin_thread: threading.Thread | None = None
    stdout_thread: threading.Thread | None = None
    stderr_thread: threading.Thread | None = None
    terminated_by_signal: int | None = None
    reaping = False
    prev_handlers: dict[int, Any] = {}
    popen_error: OSError | None = None

    def _handle_term_signal(signum: int, _frame: Any) -> None:
        nonlocal terminated_by_signal
        if terminated_by_signal is None:
            terminated_by_signal = signum
        if not reaping:
            raise _TerminationSignal(signum)

    if threading.current_thread() is threading.main_thread():
        sig_nums = [signal.SIGTERM]
        if hasattr(signal, "SIGHUP"):
            sig_nums.append(signal.SIGHUP)
        for sig_num in sig_nums:
            prev_handlers[sig_num] = signal.getsignal(sig_num)
            signal.signal(sig_num, _handle_term_signal)

    try:
        try:
            proc = subprocess.Popen(
                cmd,
                cwd=worktree,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=False,
                bufsize=0,
                env=env,
                start_new_session=True,
            )
        except OSError as exc:
            popen_error = exc
        else:
            tracker = _ProcessTracker(proc, run_id)
            tracker.start()
            stdin_thread = threading.Thread(
                target=_pump_stdin, args=(proc.stdin, prompt), daemon=True
            )
            stdout_thread = threading.Thread(
                target=_drain_stream, args=(proc.stdout, stdout_chunks), daemon=True
            )
            stderr_thread = threading.Thread(
                target=_drain_stream, args=(proc.stderr, stderr_chunks), daemon=True
            )
            stdin_thread.start()
            stdout_thread.start()
            stderr_thread.start()
            try:
                returncode = proc.wait(timeout=timeout_seconds)
            except subprocess.TimeoutExpired:
                timed_out = True
    except _TerminationSignal as exc:
        if terminated_by_signal is None:
            terminated_by_signal = exc.signum
    finally:
        reaping = True
        if proc is not None:
            if tracker is not None:
                tracker.stop()
                unreaped_pids = tracker.reap_all(proc)
            else:
                try:
                    fallback_tracker = _ProcessTracker(proc, run_id)
                    unreaped_pids = fallback_tracker.reap_all(proc)
                except Exception:
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                    except OSError:
                        pass
                    try:
                        proc.kill()
                        proc.wait(timeout=1.0)
                    except OSError:
                        pass
            if stdin_thread is not None:
                stdin_thread.join(timeout=IO_JOIN_TIMEOUT_SECONDS)
            # Only close stdout/stderr if their reader threads finished, preventing deadlocks
            # when an unkillable/SIP descendant still holds an inherited pipe FD open.
            for thread, pipe in ((stdout_thread, proc.stdout), (stderr_thread, proc.stderr)):
                if thread is not None:
                    thread.join(timeout=IO_JOIN_TIMEOUT_SECONDS)
                if pipe is not None and (thread is None or not thread.is_alive()):
                    try:
                        pipe.close()
                    except OSError:
                        pass
        for sig_num, prev_handler in prev_handlers.items():
            signal.signal(sig_num, prev_handler)

    if terminated_by_signal is not None:
        stdout_text = b"".join(stdout_chunks).decode("utf-8", errors="replace")
        envelope = _parse_envelope(stdout_text)
        effective_cost, cost_estimated, usage = _extract_cost_and_usage(envelope, max_budget_usd)
        try:
            sig_name = signal.Signals(terminated_by_signal).name
        except ValueError:
            sig_name = f"SIG{terminated_by_signal}"
        return _emit(
            {
                "status": "runtime_error",
                "error": f"wrapper terminated by {sig_name} (signal {terminated_by_signal})",
                "terminated_by_signal": terminated_by_signal,
                "signal_name": sig_name,
                "unreaped_pids": unreaped_pids,
                "total_cost_usd": effective_cost,
                "cost_estimated_from_max_budget": cost_estimated,
                "usage": usage,
            },
            128 + terminated_by_signal,
        )

    if popen_error is not None or proc is None:
        return _emit(
            {
                "status": "runtime_error",
                "error": f"failed to launch claude binary ({claude_path}): {popen_error}",
                "total_cost_usd": 0.0,
                "cost_estimated_from_max_budget": False,
                "usage": None,
            },
            EXIT_RUNTIME_ERROR,
        )

    if returncode is None:
        returncode = proc.returncode

    stdout_text = b"".join(stdout_chunks).decode("utf-8", errors="replace")
    stderr_text = b"".join(stderr_chunks).decode("utf-8", errors="replace")
    envelope = _parse_envelope(stdout_text)
    effective_cost, cost_estimated, usage = _extract_cost_and_usage(envelope, max_budget_usd)

    # 5. Mandatory post-run 3-SHA + symbolic HEAD + all-refs check (BEFORE unreaped/dirty/subtype classification).
    post_shas, post_sha_errors = _read_shas(worktree, args.remote, args.branch)
    post_symbolic_head, post_sym_err = _read_symbolic_head(worktree)
    post_refs, post_refs_err = _read_all_refs(worktree)
    added_refs = sorted(set(post_refs) - set(pre_refs)) if not post_refs_err else []
    removed_refs = sorted(set(pre_refs) - set(post_refs)) if not post_refs_err else []
    changed_refs = (
        sorted(k for k in (set(pre_refs) & set(post_refs)) if pre_refs[k] != post_refs[k])
        if not post_refs_err
        else []
    )
    sha_mismatch = (
        bool(post_sha_errors)
        or not post_shas["remote_head_sha"]
        or post_shas["local_head_sha"] != pre_shas["local_head_sha"]
        or post_shas["branch_ref_sha"] != pre_shas["branch_ref_sha"]
        or post_shas["remote_head_sha"] != pre_shas["remote_head_sha"]
    )
    sym_mismatch = bool(post_sym_err) or post_symbolic_head != pre_symbolic_head
    refs_mismatch = bool(post_refs_err) or bool(added_refs) or bool(removed_refs) or bool(changed_refs)
    if sha_mismatch or sym_mismatch or refs_mismatch:
        # Non-destructive: NEVER reset, move refs, delete tags/branches, force-push, or clean.
        err_parts = list(post_sha_errors)
        if post_sym_err:
            err_parts.append(post_sym_err)
        elif post_symbolic_head != pre_symbolic_head:
            err_parts.append(
                f"post-run symbolic HEAD changed: {pre_symbolic_head!r} -> {post_symbolic_head!r}"
            )
        if post_refs_err:
            err_parts.append(post_refs_err)
        elif added_refs or removed_refs or changed_refs:
            err_parts.append(
                f"post-run local ref drift detected (added={added_refs}, removed={removed_refs}, changed={changed_refs})"
            )
        return _emit(
            {
                "status": "integrity_error",
                "phase": "post_run",
                "review_outcome": "needs-human",
                "error": "; ".join(err_parts) or "post-run SHA mismatch detected",
                "pre_shas": pre_shas,
                "post_shas": post_shas,
                "pre_symbolic_head": pre_symbolic_head,
                "post_symbolic_head": post_symbolic_head,
                "ref_drift": {
                    "added": added_refs,
                    "removed": removed_refs,
                    "changed": changed_refs,
                },
                "timed_out": timed_out,
                "unreaped_pids": unreaped_pids,
                "total_cost_usd": effective_cost,
                "cost_estimated_from_max_budget": cost_estimated,
                "usage": usage,
            },
            EXIT_INTEGRITY_ERROR,
        )

    # 6. Reject any surviving unreaped descendant before cleanup or accepting verdict.
    if unreaped_pids:
        return _emit(
            {
                "status": "integrity_error",
                "phase": "post_run_reap",
                "review_outcome": "needs-human",
                "error": f"surviving unreaped processes after Stage 2 exit: {unreaped_pids}",
                "pre_shas": pre_shas,
                "post_shas": post_shas,
                "timed_out": timed_out,
                "unreaped_pids": unreaped_pids,
                "total_cost_usd": effective_cost,
                "cost_estimated_from_max_budget": cost_estimated,
                "usage": usage,
            },
            EXIT_INTEGRITY_ERROR,
        )

    probe_residue_cleaned = False
    post_st_rc, post_st_out, post_st_err = _check_status_clean(worktree)
    if post_st_rc != 0 or post_st_out.strip() != "":
        if not can_clean_residue or post_st_rc != 0:
            # Not a verified Cases 2-4 linked worktree of lead_workspace (e.g. Case 1,
            # primary checkout, submodule, or failed status check): preserve untouched.
            return _emit(
                {
                    "status": "integrity_error",
                    "phase": "post_run",
                    "review_outcome": "needs-human",
                    "error": (
                        f"post-run status --porcelain -unormal failed (rc={post_st_rc}): {post_st_err.strip()}"
                        if post_st_rc != 0
                        else "post-run non-linked/lead workspace is dirty (preserved untouched)"
                    ),
                    "dirty_files": [line for line in post_st_out.splitlines() if line],
                    "pre_shas": pre_shas,
                    "post_shas": post_shas,
                    "timed_out": timed_out,
                    "unreaped_pids": unreaped_pids,
                    "total_cost_usd": effective_cost,
                    "cost_estimated_from_max_budget": cost_estimated,
                    "usage": usage,
                },
                EXIT_INTEGRITY_ERROR,
            )

        # Cases 2-4 isolated plugin-managed worktree: revert probe residue (NEVER -x).
        reset_proc = _run_git(worktree, ["reset", "--hard", pre_shas["local_head_sha"] or "HEAD"])
        clean_proc = _run_git(worktree, ["clean", "-ffd"])
        verify_rc, verify_out, verify_err = _check_status_clean(worktree)
        if (
            reset_proc.returncode != 0
            or clean_proc.returncode != 0
            or verify_rc != 0
            or verify_out.strip() != ""
        ):
            return _emit(
                {
                    "status": "integrity_error",
                    "phase": "post_run_cleanup",
                    "review_outcome": "needs-human",
                    "error": (
                        f"probe residue cleanup failed (reset_rc={reset_proc.returncode}, "
                        f"clean_rc={clean_proc.returncode}, verify_rc={verify_rc}): "
                        f"{(reset_proc.stderr + ' ' + clean_proc.stderr + ' ' + verify_err).strip()}"
                    ),
                    "dirty_files": [line for line in verify_out.splitlines() if line],
                    "pre_shas": pre_shas,
                    "post_shas": post_shas,
                    "timed_out": timed_out,
                    "unreaped_pids": unreaped_pids,
                    "total_cost_usd": effective_cost,
                    "cost_estimated_from_max_budget": cost_estimated,
                    "usage": usage,
                },
                EXIT_INTEGRITY_ERROR,
            )
        probe_residue_cleaned = True

    # 7. Classify timeout and envelope (only after post-run integrity passed).
    if timed_out:
        return _emit(
            {
                "status": "timeout",
                "error": f"claude -p timed out after {args.timeout_minutes} minute(s)",
                "probe_residue_cleaned": probe_residue_cleaned,
                "unreaped_pids": unreaped_pids,
                "total_cost_usd": effective_cost,
                "cost_estimated_from_max_budget": cost_estimated,
                "usage": usage,
            },
            EXIT_TIMEOUT,
        )

    if envelope is None:
        return _emit(
            {
                "status": "runtime_error",
                "error": f"claude -p returned non-JSON output (rc={returncode}): {stderr_text.strip()[:500]}",
                "returncode": returncode,
                "probe_residue_cleaned": probe_residue_cleaned,
                "unreaped_pids": unreaped_pids,
                "total_cost_usd": effective_cost,
                "cost_estimated_from_max_budget": cost_estimated,
                "usage": usage,
            },
            EXIT_RUNTIME_ERROR,
        )

    subtype = envelope.get("subtype")
    if subtype == "error_max_budget_usd":
        return _emit(
            {
                "status": "error_max_budget_usd",
                "subtype": subtype,
                "probe_residue_cleaned": probe_residue_cleaned,
                "unreaped_pids": unreaped_pids,
                "total_cost_usd": effective_cost,
                "cost_estimated_from_max_budget": cost_estimated,
                "usage": usage,
            },
            EXIT_MAX_BUDGET,
        )

    expected_denials, unexpected_denials = classify_permission_denials(
        envelope.get("permission_denials")
    )
    structured_output = envelope.get("structured_output")
    valid_schema, schema_err = validate_verdict_payload(structured_output)

    errors: list[str] = []
    if returncode != 0:
        errors.append(f"non-zero exit code {returncode}")
    if envelope.get("is_error") is True:
        errors.append("envelope is_error is true")
    if subtype != "success":
        errors.append(f"unexpected subtype: {subtype!r}")
    if unexpected_denials:
        errors.append(f"unexpected permission_denials: {unexpected_denials!r}")
    if not valid_schema:
        errors.append(schema_err or "invalid structured_output")

    if errors:
        return _emit(
            {
                "status": "runtime_error",
                "error": "; ".join(errors),
                "returncode": returncode,
                "subtype": subtype,
                "expected_permission_denials": expected_denials,
                "unexpected_permission_denials": unexpected_denials,
                "probe_residue_cleaned": probe_residue_cleaned,
                "unreaped_pids": unreaped_pids,
                "total_cost_usd": effective_cost,
                "cost_estimated_from_max_budget": cost_estimated,
                "usage": usage,
                "stderr": stderr_text.strip()[:500],
            },
            EXIT_RUNTIME_ERROR,
        )

    return _emit(
        {
            "status": "ok",
            "verdict": structured_output["verdict"],
            "findings": structured_output["findings"],
            "expected_permission_denials": expected_denials,
            "unexpected_permission_denials": [],
            "probe_residue_cleaned": probe_residue_cleaned,
            "unreaped_pids": unreaped_pids,
            "total_cost_usd": effective_cost,
            "cost_estimated_from_max_budget": cost_estimated,
            "usage": usage,
            "pre_shas": pre_shas,
            "post_shas": post_shas,
        },
        EXIT_OK,
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="sdd-bug-catcher.py",
        description="Prefix-matchable Stage 2 Adversarial Bug Catcher wrapper.",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    run_p = sub.add_parser("run", help="Run one cold-context Stage 2 Claude Code round.")
    run_p.add_argument("--worktree", required=True, help="Resolved PR worktree path.")
    run_p.add_argument("--lead-workspace", required=True, help="Canonical lead workspace path.")
    run_p.add_argument("--branch", required=True, help="PR head branch name.")
    run_p.add_argument("--base-ref", required=True, help="Base ref (e.g., refs/sdd/review-base/42).")
    run_p.add_argument("--expected-head-sha", required=True, help="Expected HEAD commit SHA.")
    run_p.add_argument("--focus-file", default=None, help="Optional file containing <=3-line focus hints.")
    run_p.add_argument("--digest-file", default=None, help="Optional file containing declined-item digest.")
    run_p.add_argument("--model", default="opus", help="Model passed to claude -p --model.")
    run_p.add_argument("--effort", default="high", help="Effort passed to claude -p --effort.")
    run_p.add_argument("--timeout-minutes", type=float, default=15.0, help="Wall-clock timeout in minutes.")
    run_p.add_argument("--max-budget-usd", type=float, default=None, help="Optional per-round budget cap.")
    run_p.add_argument("--claude-bin", default="claude", help="Claude CLI binary name or path.")
    run_p.add_argument("--remote", default="origin", help="Git remote name (default: origin).")
    run_p.set_defaults(func=cmd_run)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
