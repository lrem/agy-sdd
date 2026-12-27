#!/usr/bin/env python3
# Governing: ADR-0033 (cgg call graph integration), ADR-0038 (Antigravity-Native Port), SPEC-0034 REQ "Call Graph Generation Uses cgg With Filtering", SPEC-0034 REQ "Error Messages and Logs Must Be Clear", SPEC-0034 REQ "Graceful Degradation"
"""Cross-platform wrapper and Mermaid normalizer for `cgg`.

Runs `cgg` via `subprocess.run(..., timeout=...)` so macOS (which lacks GNU
`timeout`/`gtimeout`) never fails with exit 127, classifies availability,
timeout, error, and unsupported-language warnings per SPEC-0034, and
deterministically normalizes Mermaid call graphs with a 20-node connectivity cap.

Invoke:
    python3 scripts/sdd-cgg.py <target-path> [--filter REGEX] [--unfiltered]
        [--timeout SECS] [--max-nodes N] [--format json|mermaid] [--cgg-bin PATH]

Exit codes:
    --format json:    0 for all classified cgg outcomes; 2 on invalid CLI args
    --format mermaid: 0 on status=="ok"; 124 on timeout; 1 on other degradation;
                      2 on invalid CLI args
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import shutil
import subprocess
import sys
from collections import Counter
from pathlib import Path
from typing import Any

UNAVAILABLE_MSG = (
    "Call graphs unavailable — install cgg with: cargo install cgg\n"
    "or see https://github.com/NeuralNotwerk/cgg"
)
EMPTY_MATCH_MSG = (
    "No call graph nodes matched the filter. "
    "Try broadening your search term or use --unfiltered."
)
LEGEND_FOOTER = "%% Showing entry points + main flow; internal helpers omitted"

_UNSUPPORTED_LANG_RE = re.compile(
    r"^\s*warning:\s*unsupported language for\s+(.+?)\s*$",
    re.IGNORECASE,
)
_HEADER_RE = re.compile(r"^\s*(?:graph|flowchart)\s+(?:TD|TB|BT|LR|RL)\b", re.IGNORECASE)
_HASH_PREFIX_RE = re.compile(
    r"^(?:0x[0-9a-fA-F]+|(?=[0-9a-fA-F]*[0-9])[0-9a-fA-F]{6,})_([A-Za-z_][A-Za-z0-9_]*)$"
)
_SHAPE_ATOM = r"(?:\(\[.*?\]\)|\[\[.*?\]\]|\[\(.*?\)\]|\(\(.*?\)\)|\{\{.*?\}\}|\[/.*?/\]|\[.*?\]|\(.*?\)|\{.*?\})"
_NODE_SHAPE_RE = re.compile(rf"^\s*([A-Za-z0-9_]+)\s*({_SHAPE_ATOM})\s*;?\s*$")
_EDGE_RE = re.compile(
    rf"^\s*([A-Za-z0-9_]+)(?:\s*({_SHAPE_ATOM}))?\s*"
    r"(-->\|[^|]*\||--\s+.+?\s+-->|-\.\s+.+?\s+\.->|==\s+.+?\s+==>|-->|-\.->|==>)\s*"
    rf"([A-Za-z0-9_]+)(?:\s*({_SHAPE_ATOM}))?\s*;?\s*$"
)


def _format_timeout_label(timeout_secs: float) -> str:
    if float(timeout_secs).is_integer():
        return str(int(timeout_secs))
    return f"{timeout_secs:g}"


def _resolve_cgg(cgg_bin: str) -> str | None:
    if os.sep in cgg_bin or (os.altsep and os.altsep in cgg_bin):
        candidate = Path(cgg_bin)
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
        return None
    return shutil.which(cgg_bin)


def parse_unsupported_languages(stderr: str) -> tuple[list[str], list[str]]:
    """Extract skipped file paths and per-file notices from cgg stderr."""
    skipped: list[str] = []
    warnings: list[str] = []
    for line in stderr.splitlines():
        match = _UNSUPPORTED_LANG_RE.match(line)
        if match:
            file_path = match.group(1).strip()
            skipped.append(file_path)
            warnings.append(
                f"Call graph generation skipped for {file_path} "
                "(language not supported by cgg). Showing other results."
            )
    return skipped, warnings


def _strip_hash_prefix(node_id: str) -> str:
    match = _HASH_PREFIX_RE.match(node_id)
    return match.group(1) if match else node_id


def normalize_mermaid(raw: str, max_nodes: int = 20) -> tuple[str | None, int, int]:
    """Deterministically normalize cgg Mermaid output.

    Returns `(normalized_mermaid_or_none, kept_node_count, omitted_node_count)`.
    """
    raw_nodes: dict[str, str] = {}
    raw_edges: list[tuple[str, str, str]] = []

    for line in raw.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("%%") or _HEADER_RE.match(line):
            continue

        edge_match = _EDGE_RE.match(line)
        if edge_match:
            src, src_shape, arrow, dst, dst_shape = (
                edge_match.group(1),
                edge_match.group(2),
                edge_match.group(3).strip(),
                edge_match.group(4),
                edge_match.group(5),
            )
            if src_shape:
                raw_nodes.setdefault(src, src_shape.strip())
            if dst_shape:
                raw_nodes.setdefault(dst, dst_shape.strip())
            raw_edges.append((src, arrow, dst))
            continue

        node_match = _NODE_SHAPE_RE.match(line)
        if node_match:
            nid, shape = node_match.group(1), node_match.group(2).strip()
            raw_nodes[nid] = shape

    if not raw_nodes:
        return None, 0, 0

    # Strip memory-address / hex-hash prefixes with deterministic collision handling.
    id_map: dict[str, str] = {}
    used_ids: set[str] = set()

    # Reserve unstripped IDs first so non-prefixed symbols keep their exact names.
    for nid in sorted(raw_nodes):
        clean = _strip_hash_prefix(nid)
        if clean == nid:
            id_map[nid] = nid
            used_ids.add(nid)

    for nid in sorted(raw_nodes):
        if nid in id_map:
            continue
        base = _strip_hash_prefix(nid)
        candidate = base
        if candidate in used_ids:
            suffix = 2
            while f"{base}_{suffix}" in used_ids:
                suffix += 1
            candidate = f"{base}_{suffix}"
        id_map[nid] = candidate
        used_ids.add(candidate)

    nodes: dict[str, str] = {}
    for nid in sorted(raw_nodes):
        norm_id = id_map[nid]
        nodes[norm_id] = raw_nodes[nid]

    # Treat cgg's empty-result placeholder node (`Empty["no callables"]`) as empty.
    if len(nodes) == 1:
        only_id, only_shape = next(iter(nodes.items()))
        if only_id.lower() == "empty" and "no callables" in only_shape.lower():
            return None, 0, 0

    # Remap edges using declared IDs only so undeclared hash-prefixed endpoints drop as dangling.
    valid_edges: set[tuple[str, str, str]] = set()
    for src, arrow, dst in raw_edges:
        if src in id_map and dst in id_map:
            valid_edges.add((id_map[src], arrow, id_map[dst]))

    degrees: Counter[str] = Counter()
    for src, _arrow, dst in valid_edges:
        degrees[src] += 1
        degrees[dst] += 1

    omitted = 0
    if len(nodes) > max_nodes:
        ranked = sorted(nodes, key=lambda nid: (-degrees[nid], nid))
        kept_ids = set(ranked[:max_nodes])
        omitted = len(nodes) - max_nodes
    else:
        kept_ids = set(nodes)

    kept_nodes = sorted(kept_ids)
    kept_edges = sorted(e for e in valid_edges if e[0] in kept_ids and e[2] in kept_ids)

    out_lines = ["graph TD"]
    for nid in kept_nodes:
        out_lines.append(f"    {nid}{nodes[nid]}")
    for src, arrow, dst in kept_edges:
        out_lines.append(f"    {src} {arrow} {dst}")
    if omitted > 0:
        out_lines.append(
            f"%% Showing top {max_nodes} nodes by connectivity; {omitted} nodes omitted. "
            "Use cgg with --filter to refine."
        )
    out_lines.append(LEGEND_FOOTER)

    return "\n".join(out_lines), len(kept_nodes), omitted


def run_cgg(
    target_path: str,
    *,
    filter_regex: str | None = None,
    unfiltered: bool = False,
    timeout_secs: float = 30.0,
    max_nodes: int = 20,
    cgg_bin: str = "cgg",
) -> dict[str, Any]:
    effective_filter = None if unfiltered else (filter_regex or None)
    base: dict[str, Any] = {
        "status": "error",
        "filter": effective_filter,
        "unfiltered": unfiltered,
        "target": target_path,
        "timeout_seconds": int(timeout_secs) if float(timeout_secs).is_integer() else timeout_secs,
        "exit_code": None,
        "node_count": 0,
        "omitted_nodes": 0,
        "skipped_files": [],
        "warnings": [],
        "mermaid": None,
        "error": None,
    }

    resolved = _resolve_cgg(cgg_bin)
    if resolved is None:
        base["status"] = "unavailable"
        base["error"] = UNAVAILABLE_MSG
        return base

    cmd = [resolved, str(target_path), "-t", "mermaid"]
    if effective_filter is not None:
        cmd.extend(["--filter", effective_filter])

    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout_secs,
            check=False,
        )
    except subprocess.TimeoutExpired:
        label = _format_timeout_label(timeout_secs)
        base["status"] = "timeout"
        base["exit_code"] = 124
        base["error"] = (
            f"Call graph generation timed out ({label}s). The codebase may be very large.\n"
            f"Try: cgg {target_path} --filter <keyword> to narrow the scope."
        )
        return base
    except OSError as exc:
        base["status"] = "error"
        base["error"] = f"Call graph generation failed: {exc}"
        return base

    skipped, warnings = parse_unsupported_languages(proc.stderr or "")
    base["exit_code"] = proc.returncode
    base["skipped_files"] = skipped
    base["warnings"] = warnings

    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip() or f"exit code {proc.returncode}"
        base["status"] = "error"
        base["error"] = f"Call graph generation failed: {detail}"
        return base

    mermaid, kept_count, omitted_count = normalize_mermaid(proc.stdout or "", max_nodes=max_nodes)
    base["node_count"] = kept_count
    base["omitted_nodes"] = omitted_count

    if mermaid is None:
        if skipped:
            base["status"] = "all_skipped"
            base["error"] = "All target files were skipped (unsupported languages)."
        else:
            base["status"] = "empty"
            base["error"] = EMPTY_MATCH_MSG
        return base

    base["status"] = "ok"
    base["mermaid"] = mermaid
    return base


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="sdd-cgg.py",
        description="Cross-platform cgg wrapper with timeout handling and Mermaid normalization.",
    )
    parser.add_argument("target_path", help="Directory or file path to analyze.")
    parser.add_argument("--filter", dest="filter_regex", default=None, help="Filter regex for cgg.")
    parser.add_argument(
        "--unfiltered",
        action="store_true",
        help="Skip filter derivation and invoke cgg without --filter.",
    )
    parser.add_argument(
        "--timeout",
        dest="timeout_secs",
        type=float,
        default=30.0,
        help="Wall-clock timeout in seconds (default: 30).",
    )
    parser.add_argument(
        "--max-nodes",
        dest="max_nodes",
        type=int,
        default=20,
        help="Maximum Mermaid nodes to keep by connectivity (default: 20).",
    )
    parser.add_argument(
        "--format",
        dest="output_format",
        choices=("json", "mermaid"),
        default="json",
        help="Output format (default: json).",
    )
    parser.add_argument(
        "--cgg-bin",
        default="cgg",
        help="Override the cgg executable name or path (default: cgg).",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    if not math.isfinite(args.timeout_secs) or args.timeout_secs <= 0:
        print("error: --timeout must be finite and > 0", file=sys.stderr)
        return 2
    if args.max_nodes <= 0:
        print("error: --max-nodes must be > 0", file=sys.stderr)
        return 2

    result = run_cgg(
        args.target_path,
        filter_regex=args.filter_regex,
        unfiltered=args.unfiltered,
        timeout_secs=args.timeout_secs,
        max_nodes=args.max_nodes,
        cgg_bin=args.cgg_bin,
    )

    if args.output_format == "json":
        print(json.dumps(result, indent=2))
        return 0

    for warning in result["warnings"]:
        print(warning, file=sys.stderr)

    if result["status"] == "ok" and result["mermaid"] is not None:
        print(result["mermaid"])
        return 0

    if result["error"]:
        print(result["error"], file=sys.stderr)
    return 124 if result["status"] == "timeout" else 1


if __name__ == "__main__":
    raise SystemExit(main())
