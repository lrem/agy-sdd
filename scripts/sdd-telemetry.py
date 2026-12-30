#!/usr/bin/env python3
# Governing: ADR-0010 (Parallel PR Review and Response Skill), ADR-0028 (/loop Autonomous Mode), ADR-0030 (Post-PR Chain Pattern), ADR-0038 (Antigravity-Native Port), ADR-0039 (Two-Stage PR Review Ritual and Bug Catcher), SPEC-0020 REQ "Telemetry Schema", SPEC-0020 REQ "Chain Outcome Telemetry"
"""Validate and append canonical .sdd/loop/{skill}.history.jsonl records.

Enforces:
- Canonical `respond_invoked` / `respond_invocation_status` fields (rejects
  deprecated `autofix_pr_invoked` / `autofix_pr_invocation_status`).
- Allowed `outcome` (`ok`, `halted`, `skipped_lock`, `errored`) and `mode`
  (`loop`, `single-shot`) values.
- Required core fields (`started_at`, `ended_at`, `skill`, `outcome`) and
  loop-mode required fields (`iteration`, `gates`, `stop_conditions_fired`,
  `tracked_prs`, `active_worktrees`).
- Skill consistency against `--skill` (on `append`) or filename / `--skill`
  (on `validate`).
- Unavailable token/dollar metrics outside `run_workflow` are recorded as JSON
  `null`, never fake `0`.
- When `chain_invoked == false`, omits top-level `review_outcome`,
  `respond_invoked`, and `respond_invocation_status` (carried-forward
  ADR-0039 fields inside `tracked_prs[]` remain permitted on an all-or-none
  basis per entry).
- When `chain_invoked == true` on a single-PR (or empty / pre-ADR-0039
  legacy-bare) line:
  - When `review_outcome == "errored"`, requires `respond_invoked == false`
    and omits `respond_invocation_status`.
  - When `review_outcome` is `"needs-human"` or `"interrupted"`, requires
    `respond_invoked == false` and `respond_invocation_status == "skipped"`.
  - When `len(tracked_prs) == 1`, requires top-level `review_outcome` to
    match `tracked_prs[0].review_outcome` (when present) and top-level
    `respond_invoked` / `respond_invocation_status` to match
    `tracked_prs[0]` (when `respond_invoked` is present).
- When `chain_invoked == true` on an ADR-0039 multi-PR line
  (`len(tracked_prs) > 1` with any ADR-0039/respond field):
  - Entries processed this tick MUST include `respond_invoked` (plus all
    six ADR-0039 fields); carried-forward entries MUST omit
    `respond_invoked` and `respond_invocation_status`. At least one
    processed entry is required.
  - Top-level `review_outcome` MUST equal the worst `review_outcome` among
    the processed entries (`errored` > `interrupted` > `needs-human` >
    `blocked-ci` > `changes-requested` > `approve`).
  - Top-level `respond_invoked` MUST be `true` iff at least one processed
    entry has `respond_invoked == true`.
  - When top-level `respond_invoked` is `false`, `respond_invocation_status`
    MUST be omitted if `review_outcome == "errored"` else `"skipped"`;
    when `true`, it MUST equal the worst non-`"skipped"` status among
    responded entries (`errored` > `unavailable` > `accepted` >
    `completed`).
- Per-PR `respond_invoked` / `respond_invocation_status` inside
  `tracked_prs[]` are forbidden unless `skill == "work"` and
  `chain_invoked == true`.
- Validates `tracked_prs[]` (enforcing all-or-none for the six ADR-0039
  fields, plus optional per-PR `respond_invoked` /
  `respond_invocation_status`), `active_worktrees[]`, `gates[]` (enforcing
  non-halting `answer` on hold-only gates), and
  `budget_snapshot.rate_table_source`.
"""

from __future__ import annotations

import argparse
import datetime
import json
import math
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

STALE_KEYS = {"autofix_pr_invoked", "autofix_pr_invocation_status"}
VALID_SKILLS = {"work", "review"}
VALID_OUTCOMES = {"ok", "halted", "skipped_lock", "errored"}
VALID_MODES = {"loop", "single-shot"}
VALID_REVIEW_OUTCOMES = {
    "approve",
    "changes-requested",
    "needs-human",
    "blocked-ci",
    "interrupted",
    "errored",
}
VALID_RESPOND_STATUSES = {"accepted", "completed", "skipped", "unavailable", "errored"}
VALID_BUG_CATCHER_BACKENDS = {
    "carbon-then-claude-code",
    "claude-code-opus-high",
    "claude-code",
    "gemini-carbon-high",
    "inherit",
    "skipped",
}
VALID_PR_STATES = {"open", "merged", "closed"}
VALID_GATE_NAMES = {
    "backlog-drift",
    "ambiguous-criteria",
    "budget-escalation",
    "post-feedback-merge",
    "force-unlock",
    "repeated-failure",
    "resume-divergence",
    "max-rounds-reached",
    "bug-catcher-runtime-error",
}
HOLD_ONLY_GATE_NAMES = {"max-rounds-reached", "bug-catcher-runtime-error"}
RESPOND_HOLD_OUTCOMES = {"needs-human", "interrupted"}
RESPOND_ELIGIBLE_OUTCOMES = {"approve", "changes-requested", "blocked-ci"}
REVIEW_OUTCOME_PRECEDENCE = {
    "approve": 0,
    "changes-requested": 1,
    "blocked-ci": 2,
    "needs-human": 3,
    "interrupted": 4,
    "errored": 5,
}
RESPOND_STATUS_PRECEDENCE = {
    "completed": 1,
    "accepted": 2,
    "unavailable": 3,
    "errored": 4,
}
ADR0039_TRACKED_PR_KEYS = (
    "review_outcome",
    "ritual_rounds",
    "bug_catcher_rounds",
    "bug_catcher_backend",
    "fallback_reason",
    "post_stage2_ripple_checked",
)
PER_PR_RESPOND_KEYS = ("respond_invoked", "respond_invocation_status")
NON_CHAIN_OUTCOME_KEYS = ("review_outcome", *PER_PR_RESPOND_KEYS)
CHAIN_OUTCOME_KEYS = ("chain_invoked", *NON_CHAIN_OUTCOME_KEYS)


def _in_enum(value: Any, allowed: set[str]) -> bool:
    return isinstance(value, str) and value in allowed


def _reject_json_constant(token: str) -> Any:
    raise ValueError(f"non-standard JSON numeric constant not allowed: {token!r}")


def _parse_strict_float(token: str) -> float:
    val = float(token)
    if not math.isfinite(val):
        raise ValueError(f"non-finite JSON float: {token!r}")
    return val


MAX_JSON_DEPTH = 64


def _check_json_depth(value: Any, max_depth: int = MAX_JSON_DEPTH) -> None:
    stack: list[tuple[Any, int]] = [(value, 1)]
    while stack:
        node, depth = stack.pop()
        if isinstance(node, dict):
            if depth > max_depth:
                raise ValueError("JSON nesting too deep")
            for v in node.values():
                if isinstance(v, (dict, list)):
                    stack.append((v, depth + 1))
        elif isinstance(node, list):
            if depth > max_depth:
                raise ValueError("JSON nesting too deep")
            for item in node:
                if isinstance(item, (dict, list)):
                    stack.append((item, depth + 1))


def _loads_strict_json(raw: str) -> Any:
    try:
        parsed = json.loads(raw, parse_constant=_reject_json_constant, parse_float=_parse_strict_float)
    except RecursionError as exc:
        raise ValueError("JSON nesting too deep") from exc
    _check_json_depth(parsed)
    return parsed


def _read_repo_config(common_dir: Path, key: str, *, bool_mode: bool = False) -> str | None:
    base_cfg = common_dir / "config"
    wt_cfg = common_dir / "config.worktree"
    ext = subprocess.run(
        ["git", "config", "--file", str(base_cfg), "--bool", "--get", "extensions.worktreeConfig"],
        capture_output=True,
        text=True,
        check=False,
    )
    cfg_files: list[Path] = []
    if ext.returncode == 0 and ext.stdout.strip().lower() == "true" and wt_cfg.is_file():
        cfg_files.append(wt_cfg)
    cfg_files.append(base_cfg)
    for cfg in cfg_files:
        cmd = ["git", "config", "--file", str(cfg)]
        if bool_mode:
            cmd.append("--bool")
        cmd.extend(["--get", key])
        res = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if res.returncode == 0 and res.stdout.strip():
            return res.stdout.strip()
    return None


def _is_bare_repo(common_dir: Path) -> bool:
    val = _read_repo_config(common_dir, "core.bare", bool_mode=True)
    return val is not None and val.lower() == "true"


def _first_non_bare_worktree(common_dir: Path) -> Path | None:
    wt_list = subprocess.run(
        ["git", "--git-dir", str(common_dir), "worktree", "list", "--porcelain"],
        capture_output=True,
        text=True,
        check=False,
    )
    if wt_list.returncode != 0:
        return None
    candidates: list[tuple[Path, str | None]] = []
    current_wt: str | None = None
    is_bare = False
    is_prunable = False
    branch: str | None = None
    for line in wt_list.stdout.split("\n") + [""]:
        entry = line.rstrip("\r")
        if entry.startswith("worktree "):
            current_wt = entry[len("worktree "):].strip()
            is_bare = False
            is_prunable = False
            branch = None
        elif entry.strip() == "bare":
            is_bare = True
        elif entry.startswith("prunable"):
            is_prunable = True
        elif entry.startswith("branch "):
            branch = entry[len("branch "):].strip()
        elif not entry.strip() and current_wt is not None:
            resolved_wt = Path(current_wt).resolve()
            if not is_bare and not is_prunable and resolved_wt != common_dir and resolved_wt.is_dir():
                candidates.append((resolved_wt, branch))
            current_wt = None
            is_bare = False
            is_prunable = False
            branch = None
    if not candidates:
        return None

    # Exclude worktrees nested inside another candidate's .sdd/worktrees/ directory.
    nested_bases = [wt_path / ".sdd" / "worktrees" for wt_path, _ in candidates]
    candidates = [
        (wt_path, wt_branch)
        for wt_path, wt_branch in candidates
        if not any(wt_path.is_relative_to(base) for base in nested_bases)
    ]
    if not candidates:
        return None

    default_branch: str | None = None
    head_ref = subprocess.run(
        ["git", "--git-dir", str(common_dir), "symbolic-ref", "--quiet", "HEAD"],
        capture_output=True,
        text=True,
        check=False,
    )
    if head_ref.returncode == 0 and head_ref.stdout.strip():
        default_branch = head_ref.stdout.strip()

    def _pick(tier: list[tuple[Path, str | None]]) -> Path | None:
        if not tier:
            return None
        if default_branch is not None:
            for wt_path, wt_branch in tier:
                if wt_branch == default_branch:
                    return wt_path
        return tier[0][0]

    loop_tier = [(p, b) for p, b in candidates if (p / ".sdd" / "loop").is_dir()]
    picked = _pick(loop_tier)
    if picked is not None:
        return picked
    sdd_tier = [(p, b) for p, b in candidates if (p / ".sdd").exists()]
    picked = _pick(sdd_tier)
    if picked is not None:
        return picked
    return _pick(candidates)


def resolve_sdd_root(explicit_root: str | None = None) -> Path:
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
        if _is_bare_repo(common_dir):
            first_wt = _first_non_bare_worktree(common_dir)
            if first_wt is not None:
                return first_wt
        elif git_dir != common_dir:
            if common_dir.name == ".git":
                return common_dir.parent.resolve()
            cw_val = _read_repo_config(common_dir, "core.worktree")
            if cw_val:
                cw_path = Path(cw_val)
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


def _iso_utc() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


_ISO_DATETIME_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}[Tt ](?:[01]\d|2[0-3]):[0-5]\d(?::[0-5]\d(?:\.\d+)?)?(?:[Zz]|[+-]\d{2}:?\d{2})$"
)
_FRAC_SECONDS_RE = re.compile(r"\.(\d+)(?=[+-]\d{2}:?\d{2}$|$)")
_COMPACT_TZ_RE = re.compile(r"([+-]\d{2})(\d{2})$")


def _parse_iso_utc(value: Any) -> datetime.datetime | None:
    if not isinstance(value, str):
        return None
    candidate = value.strip()
    if not _ISO_DATETIME_RE.fullmatch(candidate):
        return None
    if candidate[10] == "t":
        candidate = candidate[:10] + "T" + candidate[11:]
    if candidate.endswith(("Z", "z")):
        candidate = candidate[:-1] + "+00:00"
    candidate = _COMPACT_TZ_RE.sub(r"\1:\2", candidate)
    candidate = _FRAC_SECONDS_RE.sub(
        lambda m: "." + m.group(1)[:6].ljust(6, "0"),
        candidate,
    )
    try:
        dt = datetime.datetime.fromisoformat(candidate)
        if dt.tzinfo is None:
            return None
        return dt.astimezone(datetime.timezone.utc)
    except (ValueError, OverflowError):
        return None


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
    parsed = float(value)
    if not math.isfinite(parsed):
        raise ValueError(f"float value must be finite, got {value!r}")
    return parsed


def _is_finite_non_negative_number(value: Any) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(value) and value >= 0
    except OverflowError:
        return False


def _is_non_empty_str(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _is_non_negative_int(value: Any) -> bool:
    return not isinstance(value, bool) and isinstance(value, int) and value >= 0


def _is_positive_int(value: Any) -> bool:
    return not isinstance(value, bool) and isinstance(value, int) and value >= 1


def _is_valid_rate_table_source(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    if value in {"none", "claude-cli-json"}:
        return True
    for suffix in (" SDD config + claude-cli-json", " SDD config"):
        if value.endswith(suffix):
            return bool(value[: -len(suffix)].strip())
    return False


def _infer_skill_from_path(path: Path) -> str | None:
    if path.name == "work.history.jsonl":
        return "work"
    if path.name == "review.history.jsonl":
        return "review"
    return None


def validate_record(record: dict[str, Any], expected_skill: str | None = None) -> list[str]:
    """Validate one telemetry JSON object; return list of error strings."""
    errors: list[str] = []
    if not isinstance(record, dict):
        return ["record must be a JSON object"]

    stale = sorted(STALE_KEYS.intersection(record.keys()))
    if stale:
        errors.append(f"deprecated field(s) present: {', '.join(stale)}")

    skill = record.get("skill")
    if not _in_enum(skill, VALID_SKILLS):
        errors.append(f"invalid or missing skill: {skill!r} (expected 'work' or 'review')")
    elif expected_skill is not None and skill != expected_skill:
        errors.append(f"skill mismatch: record has {skill!r}, expected {expected_skill!r}")

    if "mode" in record and not _in_enum(record["mode"], VALID_MODES):
        errors.append(
            f"invalid mode: {record['mode']!r} (expected one of {sorted(VALID_MODES)})"
        )

    started_dt = _parse_iso_utc(record.get("started_at"))
    ended_dt = _parse_iso_utc(record.get("ended_at"))
    if started_dt is None:
        errors.append(f"missing or invalid ISO-8601 started_at: {record.get('started_at')!r}")
    if ended_dt is None:
        errors.append(f"missing or invalid ISO-8601 ended_at: {record.get('ended_at')!r}")
    if started_dt is not None and ended_dt is not None and ended_dt < started_dt:
        errors.append(
            f"ended_at ({record.get('ended_at')!r}) must be >= started_at ({record.get('started_at')!r})"
        )

    outcome = record.get("outcome")
    if not _in_enum(outcome, VALID_OUTCOMES):
        errors.append(
            f"invalid or missing outcome: {outcome!r} (expected one of {sorted(VALID_OUTCOMES)})"
        )

    if record.get("mode") != "single-shot":
        iteration = record.get("iteration")
        if isinstance(iteration, bool) or not isinstance(iteration, int) or iteration < 1:
            errors.append(f"loop record requires integer iteration >= 1, got {iteration!r}")
        for list_field in ("gates", "stop_conditions_fired", "tracked_prs", "active_worktrees"):
            if not isinstance(record.get(list_field), list):
                errors.append(f"loop record requires list field {list_field!r}")

    if "prs_touched_this_iter" in record:
        pti = record["prs_touched_this_iter"]
        if not isinstance(pti, list) or not all(_is_non_empty_str(el) for el in pti):
            errors.append("prs_touched_this_iter must be a list of non-empty strings")

    if "agents_dispatched_this_iter" in record:
        if not _is_non_negative_int(record["agents_dispatched_this_iter"]):
            errors.append("agents_dispatched_this_iter must be an integer >= 0")

    if "stop_conditions_fired" in record:
        scf = record["stop_conditions_fired"]
        if isinstance(scf, list):
            if not all(_is_non_empty_str(el) for el in scf):
                errors.append("stop_conditions_fired elements must be non-empty strings")
        elif record.get("mode") == "single-shot":
            errors.append("stop_conditions_fired must be a list when present")

    for key in ("tokens_in_this_iter", "tokens_out_this_iter"):
        if key in record and record[key] is not None and not _is_non_negative_int(record[key]):
            errors.append(f"{key} must be an integer >= 0 or null, got {record[key]!r}")

    if "dollars_this_iter" in record and record["dollars_this_iter"] is not None:
        if not _is_finite_non_negative_number(record["dollars_this_iter"]):
            errors.append(
                f"dollars_this_iter must be a finite number >= 0 or null, got {record['dollars_this_iter']!r}"
            )

    if skill == "review":
        for forbidden in CHAIN_OUTCOME_KEYS:
            if forbidden in record:
                errors.append(f"{forbidden} is forbidden on skill='review' records")
    elif outcome == "skipped_lock":
        for forbidden in CHAIN_OUTCOME_KEYS:
            if forbidden in record:
                errors.append(f"{forbidden} is forbidden on outcome='skipped_lock' records")
    elif "chain_invoked" in record:
        chain_invoked = record["chain_invoked"]
        if not isinstance(chain_invoked, bool):
            errors.append("chain_invoked must be a boolean")
        elif not chain_invoked:
            for forbidden in NON_CHAIN_OUTCOME_KEYS:
                if forbidden in record:
                    errors.append(f"{forbidden} MUST be omitted when chain_invoked is false")
        else:
            ro = record.get("review_outcome")
            if not _in_enum(ro, VALID_REVIEW_OUTCOMES):
                errors.append(
                    f"invalid review_outcome: {ro!r} (expected one of {sorted(VALID_REVIEW_OUTCOMES)})"
                )
            if "respond_invoked" not in record or not isinstance(record["respond_invoked"], bool):
                errors.append("respond_invoked must be a boolean when chain_invoked is true")
            ri = record.get("respond_invoked")
            tracked_prs_val = record.get("tracked_prs")
            is_dict_list = isinstance(tracked_prs_val, list) and all(
                isinstance(e, dict) for e in tracked_prs_val
            )
            all_legacy_bare = is_dict_list and all(
                not any(k in e for k in (*ADR0039_TRACKED_PR_KEYS, *PER_PR_RESPOND_KEYS))
                for e in tracked_prs_val
            )
            if not is_dict_list or len(tracked_prs_val) <= 1 or all_legacy_bare:
                if ro == "errored":
                    if ri is not False:
                        errors.append("respond_invoked MUST be false when review_outcome is 'errored'")
                    if "respond_invocation_status" in record:
                        errors.append(
                            "respond_invocation_status MUST be omitted when review_outcome is 'errored'"
                        )
                else:
                    if _in_enum(ro, RESPOND_HOLD_OUTCOMES) and ri is not False:
                        errors.append(
                            f"respond_invoked MUST be false when review_outcome is {ro!r}"
                        )
                    if "respond_invocation_status" not in record:
                        errors.append(
                            "respond_invocation_status is required when chain_invoked is true "
                            "and review_outcome is not 'errored' (or respond_invoked is true)"
                        )
                    else:
                        rs = record["respond_invocation_status"]
                        if _in_enum(ro, RESPOND_HOLD_OUTCOMES) and rs != "skipped":
                            errors.append(
                                f"respond_invocation_status MUST be 'skipped' when review_outcome is {ro!r}"
                            )
                        elif not _in_enum(rs, VALID_RESPOND_STATUSES):
                            errors.append(
                                f"invalid respond_invocation_status: {rs!r} "
                                f"(expected one of {sorted(VALID_RESPOND_STATUSES)})"
                            )
                        elif ri is True and rs == "skipped":
                            errors.append(
                                "respond_invocation_status MUST NOT be 'skipped' when respond_invoked is true"
                            )
                        elif ri is False and rs != "skipped":
                            errors.append(
                                f"respond_invocation_status MUST be 'skipped' when respond_invoked is false (got {rs!r})"
                            )
                if is_dict_list and len(tracked_prs_val) == 1:
                    entry0 = tracked_prs_val[0]
                    if (
                        "review_outcome" in entry0
                        and _in_enum(ro, VALID_REVIEW_OUTCOMES)
                        and _in_enum(entry0["review_outcome"], VALID_REVIEW_OUTCOMES)
                        and ro != entry0["review_outcome"]
                    ):
                        errors.append(
                            f"review_outcome ({ro!r}) must match tracked_prs[0].review_outcome "
                            f"({entry0['review_outcome']!r})"
                        )
                    if (
                        "respond_invoked" in entry0
                        and isinstance(ri, bool)
                        and isinstance(entry0["respond_invoked"], bool)
                    ):
                        if ri != entry0["respond_invoked"]:
                            errors.append(
                                f"respond_invoked ({ri!r}) must match tracked_prs[0].respond_invoked "
                                f"({entry0['respond_invoked']!r})"
                            )
                        if (
                            "respond_invocation_status" in record
                            or "respond_invocation_status" in entry0
                        ) and record.get("respond_invocation_status") != entry0.get(
                            "respond_invocation_status"
                        ):
                            errors.append(
                                f"respond_invocation_status ({record.get('respond_invocation_status')!r}) "
                                "must match tracked_prs[0].respond_invocation_status "
                                f"({entry0.get('respond_invocation_status')!r})"
                            )
            else:
                processed_entries = [
                    e for e in tracked_prs_val if any(k in e for k in PER_PR_RESPOND_KEYS)
                ]
                if not processed_entries:
                    errors.append(
                        "multi-PR record with chain_invoked=true requires at least one "
                        "processed tracked_prs entry carrying respond_invoked"
                    )
                if ri is False:
                    if ro == "errored":
                        if "respond_invocation_status" in record:
                            errors.append(
                                "respond_invocation_status MUST be omitted when review_outcome is 'errored' "
                                "and respond_invoked is false"
                            )
                    else:
                        if "respond_invocation_status" not in record:
                            errors.append(
                                "respond_invocation_status is required when chain_invoked is true "
                                "and review_outcome is not 'errored'"
                            )
                        elif record["respond_invocation_status"] != "skipped":
                            errors.append(
                                "respond_invocation_status MUST be 'skipped' when respond_invoked is false "
                                f"(got {record['respond_invocation_status']!r})"
                            )
                elif ri is True:
                    if "respond_invocation_status" not in record:
                        errors.append(
                            "respond_invocation_status is required when chain_invoked is true "
                            "and respond_invoked is true"
                        )
                    else:
                        rs = record["respond_invocation_status"]
                        if not _in_enum(rs, VALID_RESPOND_STATUSES):
                            errors.append(
                                f"invalid respond_invocation_status: {rs!r} "
                                f"(expected one of {sorted(VALID_RESPOND_STATUSES)})"
                            )
                        elif rs == "skipped":
                            errors.append(
                                "respond_invocation_status MUST NOT be 'skipped' when respond_invoked is true"
                            )
                if processed_entries:
                    if _in_enum(ro, VALID_REVIEW_OUTCOMES) and all(
                        _in_enum(e.get("review_outcome"), VALID_REVIEW_OUTCOMES)
                        for e in processed_entries
                    ):
                        expected_ro = max(
                            (e["review_outcome"] for e in processed_entries),
                            key=lambda x: REVIEW_OUTCOME_PRECEDENCE[x],
                        )
                        if ro != expected_ro:
                            errors.append(
                                f"review_outcome ({ro!r}) must equal worst outcome among "
                                f"processed tracked_prs ({expected_ro!r})"
                            )
                    if isinstance(ri, bool) and all(
                        isinstance(e.get("respond_invoked"), bool) for e in processed_entries
                    ):
                        expected_ri = any(e["respond_invoked"] is True for e in processed_entries)
                        if ri != expected_ri:
                            if expected_ri is False:
                                errors.append(
                                    "respond_invoked MUST be false when no processed tracked_prs "
                                    "entry has respond_invoked=true"
                                )
                            else:
                                errors.append(
                                    "respond_invoked MUST be true when at least one processed "
                                    "tracked_prs entry has respond_invoked=true"
                                )
                        non_skipped = VALID_RESPOND_STATUSES - {"skipped"}
                        if (
                            ri is True
                            and expected_ri is True
                            and _in_enum(record.get("respond_invocation_status"), non_skipped)
                        ):
                            responded_statuses = [
                                e.get("respond_invocation_status")
                                for e in processed_entries
                                if e.get("respond_invoked") is True
                            ]
                            if responded_statuses and all(
                                _in_enum(s, non_skipped) for s in responded_statuses
                            ):
                                expected_rs = max(
                                    responded_statuses,
                                    key=lambda s: RESPOND_STATUS_PRECEDENCE[s],
                                )
                                if record["respond_invocation_status"] != expected_rs:
                                    errors.append(
                                        f"respond_invocation_status ({record['respond_invocation_status']!r}) "
                                        "must equal worst status among responded tracked_prs "
                                        f"({expected_rs!r})"
                                    )
    else:
        for forbidden in NON_CHAIN_OUTCOME_KEYS:
            if forbidden in record:
                errors.append(f"{forbidden} MUST be omitted unless chain_invoked is true")

    if "tracked_prs" in record:
        tracked_prs = record["tracked_prs"]
        if isinstance(tracked_prs, list):
            for idx, entry in enumerate(tracked_prs):
                prefix = f"tracked_prs[{idx}]"
                if not isinstance(entry, dict):
                    errors.append(f"{prefix} must be an object")
                    continue
                if not _is_positive_int(entry.get("number")):
                    errors.append(f"{prefix}.number must be an integer >= 1")
                for str_field in ("branch", "head_sha_at_iteration_start", "head_sha_at_iteration_end"):
                    if not _is_non_empty_str(entry.get(str_field)):
                        errors.append(f"{prefix}.{str_field} must be a non-empty string")
                state = entry.get("state_at_end")
                if not _in_enum(state, VALID_PR_STATES):
                    errors.append(
                        f"{prefix}.state_at_end must be one of {sorted(VALID_PR_STATES)}, got {state!r}"
                    )
                present_adr0039 = [k for k in ADR0039_TRACKED_PR_KEYS if k in entry]
                present_respond = [k for k in PER_PR_RESPOND_KEYS if k in entry]
                if present_adr0039 or present_respond:
                    missing = [k for k in ADR0039_TRACKED_PR_KEYS if k not in entry]
                    if missing:
                        errors.append(
                            f"{prefix} missing required ADR-0039 review field(s): {', '.join(missing)}"
                        )
                    if "review_outcome" in entry and not _in_enum(
                        entry["review_outcome"], VALID_REVIEW_OUTCOMES
                    ):
                        errors.append(
                            f"{prefix}.review_outcome must be one of "
                            f"{sorted(VALID_REVIEW_OUTCOMES)}, got {entry['review_outcome']!r}"
                        )
                    for rnd_field in ("ritual_rounds", "bug_catcher_rounds"):
                        if rnd_field in entry and not _is_non_negative_int(entry[rnd_field]):
                            errors.append(f"{prefix}.{rnd_field} must be an integer >= 0")
                    if "bug_catcher_backend" in entry and not _in_enum(
                        entry["bug_catcher_backend"], VALID_BUG_CATCHER_BACKENDS
                    ):
                        errors.append(
                            f"{prefix}.bug_catcher_backend must be one of "
                            f"{sorted(VALID_BUG_CATCHER_BACKENDS)}, got {entry['bug_catcher_backend']!r}"
                        )
                    if "fallback_reason" in entry:
                        fr = entry["fallback_reason"]
                        if fr is not None and not _is_non_empty_str(fr):
                            errors.append(f"{prefix}.fallback_reason must be null or a non-empty string")
                    if "post_stage2_ripple_checked" in entry and not isinstance(
                        entry["post_stage2_ripple_checked"], bool
                    ):
                        errors.append(f"{prefix}.post_stage2_ripple_checked must be a boolean")
                if present_respond:
                    if not (skill == "work" and record.get("chain_invoked") is True):
                        errors.append(
                            f"{prefix}: {', '.join(present_respond)} is forbidden unless "
                            "skill='work' and chain_invoked is true"
                        )
                    if "respond_invoked" not in entry or not isinstance(
                        entry["respond_invoked"], bool
                    ):
                        errors.append(
                            f"{prefix}.respond_invoked must be a boolean when per-PR respond fields are present"
                        )
                    pr_ro = entry.get("review_outcome")
                    pr_ri = entry.get("respond_invoked")
                    if pr_ro == "errored":
                        if pr_ri is not False:
                            errors.append(
                                f"{prefix}.respond_invoked MUST be false when review_outcome is 'errored'"
                            )
                        if "respond_invocation_status" in entry:
                            errors.append(
                                f"{prefix}.respond_invocation_status MUST be omitted when review_outcome is 'errored'"
                            )
                    elif _in_enum(pr_ro, RESPOND_HOLD_OUTCOMES):
                        if pr_ri is not False:
                            errors.append(
                                f"{prefix}.respond_invoked MUST be false when review_outcome is {pr_ro!r}"
                            )
                        if entry.get("respond_invocation_status") != "skipped":
                            errors.append(
                                f"{prefix}.respond_invocation_status MUST be 'skipped' when review_outcome is {pr_ro!r}"
                            )
                    elif _in_enum(pr_ro, RESPOND_ELIGIBLE_OUTCOMES):
                        if "respond_invocation_status" not in entry:
                            errors.append(
                                f"{prefix}.respond_invocation_status is required when respond_invoked is present "
                                f"and review_outcome is {pr_ro!r}"
                            )
                        else:
                            pr_rs = entry["respond_invocation_status"]
                            if not _in_enum(pr_rs, VALID_RESPOND_STATUSES):
                                errors.append(
                                    f"{prefix}.respond_invocation_status must be one of "
                                    f"{sorted(VALID_RESPOND_STATUSES)}, got {pr_rs!r}"
                                )
                            elif pr_ri is True and pr_rs == "skipped":
                                errors.append(
                                    f"{prefix}.respond_invocation_status MUST NOT be 'skipped' when respond_invoked is true"
                                )
                            elif pr_ri is False and pr_rs != "skipped":
                                errors.append(
                                    f"{prefix}.respond_invocation_status MUST be 'skipped' when respond_invoked is false "
                                    f"(got {pr_rs!r})"
                                )
        elif record.get("mode") == "single-shot":
            errors.append("tracked_prs must be a list when present")

    if "active_worktrees" in record:
        active_worktrees = record["active_worktrees"]
        if isinstance(active_worktrees, list):
            for idx, entry in enumerate(active_worktrees):
                prefix = f"active_worktrees[{idx}]"
                if not isinstance(entry, dict):
                    errors.append(f"{prefix} must be an object")
                    continue
                for str_field in ("path", "branch", "head_sha"):
                    if not _is_non_empty_str(entry.get(str_field)):
                        errors.append(f"{prefix}.{str_field} must be a non-empty string")
        elif record.get("mode") == "single-shot":
            errors.append("active_worktrees must be a list when present")

    if "gates" in record:
        gates = record["gates"]
        if isinstance(gates, list):
            for idx, entry in enumerate(gates):
                prefix = f"gates[{idx}]"
                if not isinstance(entry, dict):
                    errors.append(f"{prefix} must be an object")
                    continue
                name = entry.get("name")
                if not _in_enum(name, VALID_GATE_NAMES):
                    errors.append(
                        f"{prefix}.name must be one of {sorted(VALID_GATE_NAMES)}, got {name!r}"
                    )
                if not _is_non_empty_str(entry.get("question")):
                    errors.append(f"{prefix}.question must be a non-empty string")
                answer = entry.get("answer")
                if not _is_non_empty_str(answer):
                    errors.append(f"{prefix}.answer must be a non-empty string")
                elif _in_enum(name, HOLD_ONLY_GATE_NAMES) and answer.strip().lower() == "stop":
                    errors.append(
                        f"{prefix}.answer MUST NOT be 'stop' for hold-only gate {name!r} (use 'hold')"
                    )
                if _parse_iso_utc(entry.get("at")) is None:
                    errors.append(f"{prefix}.at must be a valid ISO-8601 timestamp: {entry.get('at')!r}")
        elif record.get("mode") == "single-shot":
            errors.append("gates must be a list when present")

    if "budget_snapshot" in record:
        bs = record["budget_snapshot"]
        if not isinstance(bs, dict):
            errors.append("budget_snapshot must be an object")
        else:
            if "rate_table_source" in bs and not _is_valid_rate_table_source(bs["rate_table_source"]):
                errors.append(
                    f"budget_snapshot.rate_table_source invalid: {bs['rate_table_source']!r} "
                    "(expected 'none', 'claude-cli-json', '{memory-file} SDD config', "
                    "or '{memory-file} SDD config + claude-cli-json')"
                )
            for key in ("tokens_in", "tokens_out"):
                if key in bs and bs[key] is not None and not _is_non_negative_int(bs[key]):
                    errors.append(
                        f"budget_snapshot.{key} must be an integer >= 0 or null, got {bs[key]!r}"
                    )
            if "dollars_estimate" in bs and bs["dollars_estimate"] is not None:
                if not _is_finite_non_negative_number(bs["dollars_estimate"]):
                    errors.append(
                        "budget_snapshot.dollars_estimate must be a finite number >= 0 or null, "
                        f"got {bs['dollars_estimate']!r}"
                    )
            if bs.get("rate_table_source") == "none":
                if "dollars_estimate" in bs and bs["dollars_estimate"] is not None:
                    errors.append(
                        "budget_snapshot.dollars_estimate MUST be null when rate_table_source is 'none'"
                    )
                if "dollars_this_iter" in record and record["dollars_this_iter"] is not None:
                    errors.append(
                        "dollars_this_iter MUST be null when budget_snapshot.rate_table_source is 'none'"
                    )

    return errors


def _build_record_from_args(args: argparse.Namespace) -> dict[str, Any]:
    if args.record_json is not None:
        raw = sys.stdin.read() if args.record_json == "-" else args.record_json
        record = _loads_strict_json(raw)
        if not isinstance(record, dict):
            raise ValueError("--record-json must decode to a JSON object")
        if "skill" not in record:
            record["skill"] = args.skill
        return record

    now_dt = datetime.datetime.now(datetime.timezone.utc)
    now = now_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    started_at = args.started_at if args.started_at is not None else now
    if args.ended_at is not None:
        ended_at = args.ended_at
    else:
        started_dt = _parse_iso_utc(started_at)
        now_whole = now_dt.replace(microsecond=0)
        if started_dt is not None and (now_whole < started_dt or started_dt.microsecond != 0):
            end_dt = max(now_dt, started_dt)
            ended_at = (
                end_dt.strftime("%Y-%m-%dT%H:%M:%S.%fZ")
                if end_dt.microsecond != 0
                else end_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
            )
        else:
            ended_at = now
    record: dict[str, Any] = {
        "started_at": started_at,
        "ended_at": ended_at,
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

    ci: bool | None = None
    if args.chain_invoked is not None:
        ci = _parse_bool(args.chain_invoked)
        record["chain_invoked"] = ci

    if args.review_outcome is not None:
        record["review_outcome"] = args.review_outcome

    if args.respond_invoked is not None:
        record["respond_invoked"] = _parse_bool(args.respond_invoked)
    elif ci is True and args.review_outcome in {"errored", "needs-human", "interrupted"}:
        record["respond_invoked"] = False

    if args.respond_invocation_status is not None:
        record["respond_invocation_status"] = args.respond_invocation_status
    elif (
        ci is True
        and args.review_outcome != "errored"
        and record.get("respond_invoked") is False
    ):
        record["respond_invocation_status"] = "skipped"

    if args.gates_json is not None:
        record["gates"] = _loads_strict_json(args.gates_json)
    elif args.mode == "loop":
        record["gates"] = []

    if args.stop_conditions is not None:
        record["stop_conditions_fired"] = [
            s.strip() for s in args.stop_conditions.split(",") if s.strip()
        ]
    elif args.mode == "loop":
        record["stop_conditions_fired"] = []

    if args.tracked_prs_json is not None:
        record["tracked_prs"] = _loads_strict_json(args.tracked_prs_json)
    elif args.mode == "loop":
        record["tracked_prs"] = []

    if args.active_worktrees_json is not None:
        record["active_worktrees"] = _loads_strict_json(args.active_worktrees_json)
    elif args.mode == "loop":
        record["active_worktrees"] = []

    if args.mode == "loop":
        record.setdefault("prs_touched_this_iter", [])
        record.setdefault("agents_dispatched_this_iter", 0)

    if args.budget_snapshot_json is not None:
        record["budget_snapshot"] = _loads_strict_json(args.budget_snapshot_json)

    return record


def cmd_append(args: argparse.Namespace) -> int:
    try:
        record = _build_record_from_args(args)
    except (ValueError, json.JSONDecodeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    errors = validate_record(record, expected_skill=args.skill)
    if errors:
        for err in errors:
            print(f"error: {err}", file=sys.stderr)
        return 1

    line = json.dumps(record, separators=(",", ":"), allow_nan=False)
    sdd_root = resolve_sdd_root(args.root)
    history_path = sdd_root / ".sdd" / "loop" / f"{args.skill}.history.jsonl"
    history_path.parent.mkdir(parents=True, exist_ok=True)
    needs_leading_nl = False
    if history_path.exists() and history_path.stat().st_size > 0:
        with history_path.open("rb") as rf:
            rf.seek(-1, os.SEEK_END)
            needs_leading_nl = rf.read(1) != b"\n"
    with history_path.open("a", encoding="utf-8") as fh:
        if needs_leading_nl:
            fh.write("\n")
        fh.write(line + "\n")
    print(line)
    return 0


def cmd_validate(args: argparse.Namespace) -> int:
    path = Path(args.path)
    if not path.is_file():
        print(f"error: file not found: {path}", file=sys.stderr)
        return 2

    expected_skill = args.skill or _infer_skill_from_path(path)
    failures = 0
    records_seen = 0
    try:
        raw_text = path.read_text(encoding="utf-8")
    except OSError as exc:
        print(f"error: unable to read {path}: {exc}", file=sys.stderr)
        return 2
    except UnicodeDecodeError as exc:
        print(f"error: invalid UTF-8 in {path}: {exc}", file=sys.stderr)
        return 1

    for line_no, raw_line in enumerate(raw_text.split("\n"), start=1):
        raw = raw_line.rstrip("\r")
        if not raw.strip():
            continue
        records_seen += 1
        try:
            obj = _loads_strict_json(raw)
        except (json.JSONDecodeError, ValueError) as exc:
            print(f"{path}:{line_no}: invalid JSON: {exc}", file=sys.stderr)
            failures += 1
            continue
        for err in validate_record(obj, expected_skill=expected_skill):
            print(f"{path}:{line_no}: {err}", file=sys.stderr)
            failures += 1

    if records_seen == 0:
        print(f"{path}: no telemetry records found", file=sys.stderr)
        return 1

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
    ap.add_argument("--root", help="Repository root override (default: primary non-bare worktree root).")
    ap.add_argument("--record-json", help="Complete JSON object string, or '-' to read from stdin.")
    ap.add_argument("--mode", default="single-shot", choices=sorted(VALID_MODES))
    ap.add_argument("--started-at", help="ISO-8601 UTC start timestamp (default: now).")
    ap.add_argument("--ended-at", help="ISO-8601 UTC end timestamp (default: now).")
    ap.add_argument("--iteration", type=int)
    ap.add_argument("--outcome", default="ok", choices=sorted(VALID_OUTCOMES))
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
    vp.add_argument("--skill", choices=sorted(VALID_SKILLS), help="Expected skill for every record.")
    vp.set_defaults(func=cmd_validate)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
