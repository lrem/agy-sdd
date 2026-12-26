#!/usr/bin/env python3
# Governing: ADR-0028 (/loop Autonomous Mode), ADR-0030 (Post-PR Chain Pattern), ADR-0038 (Antigravity-Native Port), SPEC-0020 REQ "Telemetry Schema", SPEC-0020 REQ "Chain Outcome Telemetry"
"""Validate and append canonical .sdd/loop/{skill}.history.jsonl records.

Enforces:
- Canonical `respond_invoked` / `respond_invocation_status` fields (rejects
  deprecated `autofix_pr_invoked` / `autofix_pr_invocation_status`).
- Unavailable token/dollar metrics outside `run_workflow` are recorded as JSON
  `null`, never fake `0`.
- When `chain_invoked == false`, omits `review_outcome`, `respond_invoked`,
  and `respond_invocation_status`.
- When `review_outcome == "errored"`, requires `respond_invoked == false` and
  omits `respond_invocation_status`.
"""

from __future__ import annotations

import argparse
import datetime
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

STALE_KEYS = {"autofix_pr_invoked", "autofix_pr_invocation_status"}
VALID_SKILLS = {"work", "review"}
VALID_REVIEW_OUTCOMES = {"approve", "changes-requested", "needs-human", "errored"}
VALID_RESPOND_STATUSES = {"accepted", "completed", "skipped", "unavailable", "errored"}


def resolve_sdd_root(explicit_root: str | None = None) -> Path:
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


def _iso_utc() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_bool(value: str) -> bool:
    low = value.strip().lower()
    if low in {"true", "1", "yes"}:
        return True
    if low in {"false", "0", "no"}:
        return False
    raise ValueError(f"invalid boolean: {value!r}")


def _parse_opt_int(value: str | None) -> int | None:
    if value is None or value.strip().lower() in {"", "null", "none"}:
        return None
    return int(value)


def _parse_opt_float(value: str | None) -> float | None:
    if value is None or value.strip().lower() in {"", "null", "none"}:
        return None
    return float(value)


def validate_record(record: dict[str, Any]) -> list[str]:
    """Validate one telemetry JSON object; return list of error strings."""
    errors: list[str] = []
    if not isinstance(record, dict):
        return ["record must be a JSON object"]

    stale = sorted(STALE_KEYS.intersection(record.keys()))
    if stale:
        errors.append(f"deprecated field(s) present: {', '.join(stale)}")

    skill = record.get("skill")
    if skill not in VALID_SKILLS:
        errors.append(f"invalid or missing skill: {skill!r} (expected 'work' or 'review')")

    if not record.get("timestamp") and not record.get("started_at"):
        errors.append("missing timestamp (or started_at)")

    for key in ("tokens_in_this_iter", "tokens_out_this_iter", "dollars_this_iter"):
        if key in record and record[key] is not None:
            if isinstance(record[key], bool) or not isinstance(record[key], (int, float)):
                errors.append(f"{key} must be number or null, got {type(record[key]).__name__}")

    if "chain_invoked" in record:
        chain_invoked = record["chain_invoked"]
        if not isinstance(chain_invoked, bool):
            errors.append("chain_invoked must be a boolean")
        elif not chain_invoked:
            for forbidden in ("review_outcome", "respond_invoked", "respond_invocation_status"):
                if forbidden in record:
                    errors.append(f"{forbidden} MUST be omitted when chain_invoked is false")
        else:
            ro = record.get("review_outcome")
            if ro not in VALID_REVIEW_OUTCOMES:
                errors.append(
                    f"invalid review_outcome: {ro!r} (expected one of {sorted(VALID_REVIEW_OUTCOMES)})"
                )
            if "respond_invoked" not in record or not isinstance(record["respond_invoked"], bool):
                errors.append("respond_invoked must be a boolean when chain_invoked is true")
            if ro == "errored":
                if record.get("respond_invoked") is not False:
                    errors.append("respond_invoked MUST be false when review_outcome is 'errored'")
                if "respond_invocation_status" in record:
                    errors.append(
                        "respond_invocation_status MUST be omitted when review_outcome is 'errored'"
                    )
            elif "respond_invocation_status" in record:
                rs = record["respond_invocation_status"]
                if rs not in VALID_RESPOND_STATUSES:
                    errors.append(
                        f"invalid respond_invocation_status: {rs!r} "
                        f"(expected one of {sorted(VALID_RESPOND_STATUSES)})"
                    )

    return errors


def _build_record_from_args(args: argparse.Namespace) -> dict[str, Any]:
    if args.record_json:
        raw = sys.stdin.read() if args.record_json == "-" else args.record_json
        record = json.loads(raw)
        if not isinstance(record, dict):
            raise ValueError("--record-json must decode to a JSON object")
        record.setdefault("skill", args.skill)
        record.setdefault("timestamp", _iso_utc())
        return record

    now = _iso_utc()
    record: dict[str, Any] = {
        "timestamp": now,
        "skill": args.skill,
        "mode": args.mode,
        "outcome": args.outcome,
        "tokens_in_this_iter": _parse_opt_int(args.tokens_in),
        "tokens_out_this_iter": _parse_opt_int(args.tokens_out),
        "dollars_this_iter": _parse_opt_float(args.dollars),
    }
    if args.iteration is not None:
        record["iteration"] = args.iteration
    if args.issue is not None:
        record["issue"] = args.issue
    if args.pr is not None:
        record["pr"] = args.pr
    if args.branch:
        record["branch"] = args.branch
    if args.head_sha:
        record["head_sha"] = args.head_sha

    if args.chain_invoked is not None:
        ci = _parse_bool(args.chain_invoked)
        record["chain_invoked"] = ci
        if ci:
            if args.review_outcome:
                record["review_outcome"] = args.review_outcome
            if args.respond_invoked is not None:
                record["respond_invoked"] = _parse_bool(args.respond_invoked)
            elif args.review_outcome == "errored":
                record["respond_invoked"] = False
            if args.review_outcome != "errored" and args.respond_invocation_status:
                record["respond_invocation_status"] = args.respond_invocation_status

    if args.gates_json:
        record["gates"] = json.loads(args.gates_json)
    if args.stop_conditions is not None:
        record["stop_conditions_fired"] = [
            s.strip() for s in args.stop_conditions.split(",") if s.strip()
        ]
    if args.tracked_prs_json:
        record["tracked_prs"] = json.loads(args.tracked_prs_json)
    if args.active_worktrees_json:
        record["active_worktrees"] = json.loads(args.active_worktrees_json)
    if args.budget_snapshot_json:
        record["budget_snapshot"] = json.loads(args.budget_snapshot_json)

    return record


def cmd_append(args: argparse.Namespace) -> int:
    try:
        record = _build_record_from_args(args)
    except (ValueError, json.JSONDecodeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    errors = validate_record(record)
    if errors:
        for err in errors:
            print(f"error: {err}", file=sys.stderr)
        return 1

    sdd_root = resolve_sdd_root(args.root)
    history_path = sdd_root / ".sdd" / "loop" / f"{args.skill}.history.jsonl"
    history_path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(record, separators=(",", ":"))
    with history_path.open("a", encoding="utf-8") as fh:
        fh.write(line + "\n")
    print(line)
    return 0


def cmd_validate(args: argparse.Namespace) -> int:
    path = Path(args.path)
    if not path.is_file():
        print(f"error: file not found: {path}", file=sys.stderr)
        return 2

    failures = 0
    lines = path.read_text(encoding="utf-8").splitlines()
    for line_no, raw in enumerate(lines, start=1):
        if not raw.strip():
            continue
        try:
            obj = json.loads(raw)
        except json.JSONDecodeError as exc:
            print(f"{path}:{line_no}: invalid JSON: {exc}", file=sys.stderr)
            failures += 1
            continue
        for err in validate_record(obj):
            print(f"{path}:{line_no}: {err}", file=sys.stderr)
            failures += 1

    if failures:
        return 1
    print(f"ok: {path} valid")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Validate and append canonical .sdd/loop/{skill}.history.jsonl telemetry records."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    ap = sub.add_parser("append", help="Validate and append a telemetry record.")
    ap.add_argument("--skill", required=True, choices=sorted(VALID_SKILLS))
    ap.add_argument("--root", help="Repository root override (default: --git-common-dir primary root).")
    ap.add_argument("--record-json", help="Complete JSON object string, or '-' to read from stdin.")
    ap.add_argument("--mode", default="single-shot")
    ap.add_argument("--iteration", type=int)
    ap.add_argument("--outcome", default="ok")
    ap.add_argument("--issue", type=int)
    ap.add_argument("--pr", type=int)
    ap.add_argument("--branch")
    ap.add_argument("--head-sha")
    ap.add_argument("--chain-invoked")
    ap.add_argument("--review-outcome")
    ap.add_argument("--respond-invoked")
    ap.add_argument("--respond-invocation-status")
    ap.add_argument("--tokens-in", help="Integer token count, or omit/'null' when unavailable.")
    ap.add_argument("--tokens-out", help="Integer token count, or omit/'null' when unavailable.")
    ap.add_argument("--dollars", help="Dollar cost estimate, or omit/'null' when unavailable.")
    ap.add_argument("--gates-json")
    ap.add_argument("--stop-conditions")
    ap.add_argument("--tracked-prs-json")
    ap.add_argument("--active-worktrees-json")
    ap.add_argument("--budget-snapshot-json")
    ap.set_defaults(func=cmd_append)

    vp = sub.add_parser("validate", help="Validate every line of a history.jsonl file.")
    vp.add_argument("path", help="Path to history.jsonl file.")
    vp.set_defaults(func=cmd_validate)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
