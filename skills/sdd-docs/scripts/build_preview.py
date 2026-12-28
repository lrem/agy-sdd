#!/usr/bin/env python3
"""Zero-install HTML/JSON architecture & DAG explorer for `sdd-docs --preview`.

Reuses `skills/sdd-graph/lib/graph.py` and `summary.py` to export real design nodes,
edges (matching `graph.py impact` / `ancestors`), validation diagnostics, and orphans
into a standalone Antigravity `generative_ui` HTML Artifact — no Node.js, no `npm install`,
no `docs-site/`, and no `.sdd-docs.json` required.

All exported paths are repo-relative POSIX paths (never host-absolute paths).

Governing: ADR-0004, ADR-0023, ADR-0038, SPEC-0004, SPEC-0018
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

_GRAPH_LIB = Path(__file__).resolve().parents[2] / "sdd-graph" / "lib"
if str(_GRAPH_LIB) not in sys.path:
    sys.path.insert(0, str(_GRAPH_LIB))

import graph  # noqa: E402
import summary  # noqa: E402

SCHEMA_VERSION = "1"
ALLOWLISTED_TAILWIND_URL = "https://www.gstatic.com/antigravity/web/dev/tailwindcss.min.js"


def _repo_rel(project_root: Path, raw_path: str) -> str:
    p = Path(raw_path)
    if not p.is_absolute():
        return p.as_posix()
    try:
        return p.resolve().relative_to(project_root.resolve()).as_posix()
    except ValueError:
        return p.name


def _safe_json_for_script(data: object) -> str:
    raw = json.dumps(data, ensure_ascii=False, sort_keys=True, indent=1)
    return (
        raw.replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def build_preview_data(
    root: Path,
    module_filter: str | None = None,
    compact: bool = False,
) -> dict[str, object]:
    project_root = root.resolve()
    modules = graph.detect_workspace(project_root)

    orphan_root = project_root
    orphan_excludes: tuple[Path, ...] = ()
    if modules and module_filter:
        if module_filter == "root":
            root_paths = graph._read_module_artifact_paths(project_root)
            r_adr, r_spec, r_prd = summary._root_non_overlapping_paths(root_paths, modules)
            orphan_excludes = tuple(m.root.resolve() for m in modules)
            g = graph.build_graph(
                project_root,
                r_adr,
                r_spec,
                r_prd,
                module_name=None,
                excluded_subtrees=orphan_excludes,
            )
            if not any(n.kind in ("prd", "adr", "spec") for n in g.nodes.values()):
                available = ", ".join(sorted(m.name for m in modules))
                raise ValueError(f"Unknown module {module_filter!r} (available: {available})")
        else:
            matched = [m for m in modules if m.name == module_filter]
            if not matched:
                available = ", ".join(sorted(m.name for m in modules))
                raise ValueError(f"Unknown module {module_filter!r} (available: {available})")
            mod = matched[0]
            orphan_root = mod.root.resolve()
            g = graph.build_graph(mod.root, mod.adr_dir, mod.spec_dir, mod.prd_dir, module_name=None)
    elif modules:
        g = graph.build_aggregate_graph(project_root, modules)
        modules_with_design = {
            n.module for n in g.nodes.values() if n.kind in ("prd", "adr", "spec") and n.module
        }
        orphan_excludes = tuple(
            m.root.resolve() for m in modules if m.name not in modules_with_design
        )
    else:
        adr_dir, spec_dir, prd_dir = graph._read_module_artifact_paths(project_root)
        g = graph.build_graph(project_root, adr_dir, spec_dir, prd_dir, module_name=None)

    catalog = summary.build_catalog(project_root, module_filter=module_filter)
    summary_by_key: dict[tuple[str | None, str], dict[str, object]] = {}
    summary_by_id: dict[str, dict[str, object]] = {}
    for bucket in (catalog.authoritative, catalog.non_authoritative):
        for items in bucket.values():
            for item in items:
                item_id = str(item.get("id", ""))
                item_mod = item.get("module")
                mod_key = str(item_mod) if item_mod is not None else None
                summary_by_key[(mod_key, item_id)] = item
                summary_by_id.setdefault(item_id, item)

    design_ids = {nid for nid, node in g.nodes.items() if node.kind in ("prd", "adr", "spec")}
    code_files_by_design: dict[str, set[str]] = {nid: set() for nid in design_ids}
    design_edges: list[dict[str, object]] = []
    seen_edges: set[tuple[str, str, str, bool]] = set()

    for edge in g.edges:
        src_node = g.nodes.get(edge.source)
        tgt_node = g.nodes.get(edge.target)
        if src_node and src_node.kind == "code" and edge.target in design_ids:
            code_files_by_design[edge.target].add(_repo_rel(project_root, src_node.path))
        if tgt_node and tgt_node.kind == "code" and edge.source in design_ids:
            code_files_by_design[edge.source].add(_repo_rel(project_root, tgt_node.path))
        if edge.source in design_ids and edge.target in design_ids:
            key = (edge.source, edge.target, edge.type, bool(edge.derived))
            if key not in seen_edges:
                seen_edges.add(key)
                design_edges.append({
                    "source": edge.source,
                    "target": edge.target,
                    "type": edge.type,
                    "derived": bool(edge.derived),
                })

    design_edges.sort(key=lambda e: (str(e["source"]), str(e["target"]), str(e["type"]), bool(e["derived"])))

    kind_rank = {"prd": 0, "adr": 1, "spec": 2}
    nodes_out: list[dict[str, object]] = []
    for nid, node in g.nodes.items():
        if node.kind not in kind_rank:
            continue
        meta = summary_by_key.get((node.module, nid)) or summary_by_id.get(nid) or {}
        nodes_out.append({
            "id": nid,
            "kind": node.kind,
            "title": str(meta.get("title") or node.title or nid),
            "status": node.status or meta.get("status"),
            "date": node.date or meta.get("date"),
            "path": _repo_rel(project_root, node.path),
            "module": node.module,
            "summary": "" if compact else str(meta.get("summary") or ""),
            "key_decision": "" if compact else str(meta.get("key_decision") or ""),
            "code_files": sorted(code_files_by_design.get(nid, set())),
        })
    nodes_out.sort(key=lambda n: (kind_rank[str(n["kind"])], str(n["module"] or ""), str(n["id"])))

    diagnostics_out = [
        {
            "severity": d.severity,
            "code": d.code,
            "message": d.message,
            "source_id": d.source_id,
            "target_id": d.target_id,
            "field": d.field,
        }
        for d in g.diagnostics
    ]

    has_errors = g.has_errors()
    if has_errors:
        orphans_out: dict[str, object] = {
            "code_files_without_governing": [],
            "code_files_with_unrecognized_governing": [],
            "specs_without_implementing_code": [],
            "adrs_without_implementing_spec": [],
        }
    else:
        orphans_out = {
            "code_files_without_governing": graph._orphan_code(
                g, orphan_root, None, excluded_subtrees=orphan_excludes
            ),
            "code_files_with_unrecognized_governing": [
                {"path": p, "raw": raw}
                for p, raw in graph._unrecognized_code(
                    g, orphan_root, None, excluded_subtrees=orphan_excludes
                )
            ],
            "specs_without_implementing_code": graph._orphan_specs(g),
            "adrs_without_implementing_spec": graph._orphan_adrs(g),
        }

    counts = {
        "prds": sum(1 for n in nodes_out if n["kind"] == "prd"),
        "adrs": sum(1 for n in nodes_out if n["kind"] == "adr"),
        "specs": sum(1 for n in nodes_out if n["kind"] == "spec"),
        "edges": len(design_edges),
        "authored_edges": sum(1 for e in design_edges if not e["derived"]),
        "derived_edges": sum(1 for e in design_edges if e["derived"]),
        "diagnostics": len(diagnostics_out),
    }

    return {
        "schema_version": SCHEMA_VERSION,
        "title": project_root.name,
        "mode": catalog.mode,
        "module": module_filter,
        "modules": sorted({str(n["module"]) for n in nodes_out if n["module"]}),
        "counts": counts,
        "graph_has_errors": has_errors,
        "nodes": nodes_out,
        "edges": design_edges,
        "diagnostics": diagnostics_out,
        "orphans": orphans_out,
    }


def render_html(data: dict[str, object]) -> str:
    payload = _safe_json_for_script(data)
    title = str(data.get("title") or "Architecture Preview").replace("<", "&lt;").replace(">", "&gt;")
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <!-- sdd-preview:generated -->
  <title>SDD Architecture Preview — {title}</title>
  <script src="{ALLOWLISTED_TAILWIND_URL}"></script>
</head>
<body class="bg-[var(--background)] text-[var(--foreground)] antialiased m-0 p-4 text-sm">
  <script type="application/json" id="sdd-data">{payload}</script>
  <div class="max-w-7xl mx-auto space-y-4 min-w-0">
    <header class="flex flex-wrap items-center justify-between gap-3 pb-3 border-b border-[var(--card-border)]">
      <div>
        <h1 class="text-lg font-semibold m-0">SDD Architecture Preview — <span id="proj-title"></span></h1>
        <p id="stats-line" class="text-xs text-[var(--muted-foreground)] mt-1"></p>
      </div>
      <nav class="flex gap-1 overflow-x-auto whitespace-nowrap" role="tablist">
        <button data-tab="catalog" class="tab-btn px-3 py-1.5 rounded text-xs font-medium border border-[var(--card-border)]">Catalog</button>
        <button data-tab="dag" class="tab-btn px-3 py-1.5 rounded text-xs font-medium border border-[var(--card-border)]">DAG Explorer</button>
        <button data-tab="health" class="tab-btn px-3 py-1.5 rounded text-xs font-medium border border-[var(--card-border)]">Graph Health</button>
      </nav>
    </header>

    <section id="tab-catalog" class="space-y-3">
      <div class="flex flex-wrap gap-2 items-center">
        <input id="search-input" type="search" placeholder="Search ID, title, summary, or path..." class="flex-1 min-w-[200px] px-2.5 py-1.5 text-xs rounded bg-[var(--card)] border border-[var(--border)] text-[var(--foreground)]" />
        <select id="kind-filter" class="px-2 py-1.5 text-xs rounded bg-[var(--card)] border border-[var(--border)] text-[var(--foreground)]">
          <option value="">All kinds</option>
          <option value="prd">PRDs</option>
          <option value="adr">ADRs</option>
          <option value="spec">Specs</option>
        </select>
        <select id="status-filter" class="px-2 py-1.5 text-xs rounded bg-[var(--card)] border border-[var(--border)] text-[var(--foreground)]">
          <option value="">All statuses</option>
        </select>
        <select id="module-filter" class="hidden px-2 py-1.5 text-xs rounded bg-[var(--card)] border border-[var(--border)] text-[var(--foreground)]">
          <option value="">All modules</option>
        </select>
      </div>
      <div id="catalog-grid" class="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-3"></div>
    </section>

    <section id="tab-dag" class="hidden space-y-3">
      <div class="flex flex-wrap items-center justify-between gap-2 text-xs text-[var(--muted-foreground)]">
        <span>Click any node to inspect upstream/downstream edges and copy its repo-relative path.</span>
        <button id="dag-clear" class="px-2 py-1 rounded border border-[var(--card-border)] bg-[var(--card)] text-[var(--foreground)]">Clear selection</button>
      </div>
      <div class="grid grid-cols-1 lg:grid-cols-3 gap-3">
        <div class="lg:col-span-2 bg-[var(--card)] border border-[var(--card-border)] rounded p-2 overflow-x-auto">
          <svg id="dag-svg" class="w-full" xmlns="http://www.w3.org/2000/svg"></svg>
        </div>
        <aside id="node-detail" class="bg-[var(--card)] border border-[var(--card-border)] rounded p-3 space-y-3 text-xs min-w-0">
          <p class="text-[var(--muted-foreground)]">Select a node in the DAG or Catalog to view details.</p>
        </aside>
      </div>
    </section>

    <section id="tab-health" class="hidden space-y-4 text-xs"></section>
  </div>

  <script>
    (function () {{
      const data = JSON.parse(document.getElementById("sdd-data").textContent);
      const nodeById = new Map(data.nodes.map((n) => [n.id, n]));
      const outEdges = new Map();
      const inEdges = new Map();
      data.nodes.forEach((n) => {{ outEdges.set(n.id, []); inEdges.set(n.id, []); }});
      data.edges.forEach((e) => {{
        if (outEdges.has(e.source)) outEdges.get(e.source).push(e);
        if (inEdges.has(e.target)) inEdges.get(e.target).push(e);
      }});

      let selectedId = null;
      const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({{"&":"&amp;","<":"&lt;",">":"&gt;","\\"":"&quot;","'":"&#39;"}}[c]));

      document.getElementById("proj-title").textContent = data.title;
      document.getElementById("stats-line").textContent =
        `${{data.counts.prds}} PRDs · ${{data.counts.adrs}} ADRs · ${{data.counts.specs}} Specs · ` +
        `${{data.counts.authored_edges}} authored / ${{data.counts.derived_edges}} derived edges · ${{data.counts.diagnostics}} diagnostics`;

      const statuses = [...new Set(data.nodes.map((n) => n.status || "none"))].sort();
      const statusSel = document.getElementById("status-filter");
      statuses.forEach((s) => {{ const o = document.createElement("option"); o.value = s; o.textContent = s; statusSel.appendChild(o); }});
      const modSel = document.getElementById("module-filter");
      if (data.modules && data.modules.length) {{
        modSel.classList.remove("hidden");
        data.modules.forEach((m) => {{ const o = document.createElement("option"); o.value = m; o.textContent = m; modSel.appendChild(o); }});
      }}

      function copyPath(path, btn) {{
        if (navigator.clipboard && navigator.clipboard.writeText) {{
          navigator.clipboard.writeText(path).then(() => {{
            const prev = btn.textContent; btn.textContent = "Copied";
            setTimeout(() => {{ btn.textContent = prev; }}, 1200);
          }}).catch(() => {{}});
        }}
      }}

      function setTab(name) {{
        ["catalog", "dag", "health"].forEach((t) => {{
          document.getElementById("tab-" + t).classList.toggle("hidden", t !== name);
        }});
        document.querySelectorAll(".tab-btn").forEach((b) => {{
          const active = b.dataset.tab === name;
          b.style.background = active ? "var(--primary)" : "var(--card)";
          b.style.color = active ? "var(--primary-foreground)" : "var(--foreground)";
        }});
        if (name === "dag") renderDag();
      }}
      document.querySelectorAll(".tab-btn").forEach((b) => b.addEventListener("click", () => setTab(b.dataset.tab)));

      function renderDetail(id) {{
        selectedId = id;
        const pane = document.getElementById("node-detail");
        const n = nodeById.get(id);
        if (!n) {{
          pane.innerHTML = '<p class="text-[var(--muted-foreground)]">Select a node in the DAG or Catalog to view details.</p>';
          return;
        }}
        const outs = outEdges.get(id) || [];
        const ins = inEdges.get(id) || [];
        const edgeList = (arr, dir) => arr.length ? arr.map((e) => {{
          const other = dir === "out" ? e.target : e.source;
          return `<li class="flex justify-between gap-2"><button data-pick="${{esc(other)}}" class="underline text-[var(--primary)] text-left">${{esc(other)}}</button><span class="text-[var(--muted-foreground)]">${{esc(e.type)}}${{e.derived ? " (derived)" : ""}}</span></li>`;
        }}).join("") : '<li class="text-[var(--muted-foreground)]">None</li>';
        pane.innerHTML = `
          <div class="space-y-1">
            <div class="flex items-center justify-between gap-2">
              <span class="font-mono font-semibold">${{esc(n.id)}}</span>
              <span class="px-1.5 py-0.5 rounded border border-[var(--card-border)]">${{esc(n.status || "none")}}</span>
            </div>
            <div class="font-medium">${{esc(n.title)}}</div>
            <div class="flex items-center gap-2 pt-1">
              <code class="break-all text-[var(--muted-foreground)]">${{esc(n.path)}}</code>
              <button id="copy-node-path" class="shrink-0 px-1.5 py-0.5 rounded border border-[var(--border)] bg-[var(--background)]">Copy path</button>
            </div>
          </div>
          ${{n.summary ? `<p class="text-[var(--muted-foreground)]">${{esc(n.summary)}}</p>` : ""}}
          <div><div class="font-semibold mb-1">Outgoing (${{outs.length}})</div><ul class="space-y-1 pl-0 list-none">${{edgeList(outs, "out")}}</ul></div>
          <div><div class="font-semibold mb-1">Incoming (${{ins.length}})</div><ul class="space-y-1 pl-0 list-none">${{edgeList(ins, "in")}}</ul></div>
          ${{n.code_files && n.code_files.length ? `<div><div class="font-semibold mb-1">Code (${{n.code_files.length}})</div><ul class="space-y-0.5 pl-0 list-none font-mono text-[var(--muted-foreground)]">${{n.code_files.map((f) => `<li class="break-all">${{esc(f)}}</li>`).join("")}}</ul></div>` : ""}}
        `;
        const copyBtn = document.getElementById("copy-node-path");
        if (copyBtn) copyBtn.addEventListener("click", () => copyPath(n.path, copyBtn));
        pane.querySelectorAll("[data-pick]").forEach((btn) => btn.addEventListener("click", () => {{
          renderDetail(btn.dataset.pick); renderDag();
        }}));
      }}

      function renderCatalog() {{
        const q = document.getElementById("search-input").value.trim().toLowerCase();
        const k = document.getElementById("kind-filter").value;
        const st = statusSel.value;
        const mod = modSel.value;
        const grid = document.getElementById("catalog-grid");
        const filtered = data.nodes.filter((n) => {{
          if (k && n.kind !== k) return false;
          if (st && (n.status || "none") !== st) return false;
          if (mod && (n.module || "") !== mod) return false;
          if (!q) return true;
          return (n.id + " " + n.title + " " + n.summary + " " + n.path).toLowerCase().includes(q);
        }});
        grid.innerHTML = filtered.map((n) => {{
          const deg = (outEdges.get(n.id)?.length || 0) + (inEdges.get(n.id)?.length || 0);
          return `<article class="bg-[var(--card)] border border-[var(--card-border)] rounded p-3 space-y-1.5 min-w-0">
            <div class="flex items-center justify-between gap-2 text-xs">
              <button data-open-dag="${{esc(n.id)}}" class="font-mono font-semibold text-[var(--primary)] underline">${{esc(n.id)}}</button>
              <span class="px-1.5 py-0.5 rounded border border-[var(--card-border)]">${{esc(n.status || "none")}}</span>
            </div>
            <div class="font-medium text-xs">${{esc(n.title)}}</div>
            ${{n.summary ? `<p class="text-xs text-[var(--muted-foreground)] line-clamp-3">${{esc(n.summary)}}</p>` : ""}}
            <div class="flex items-center justify-between gap-2 text-xs text-[var(--muted-foreground)] pt-1 border-t border-[var(--card-border)]">
              <code class="truncate">${{esc(n.path)}}</code>
              <span class="shrink-0">${{deg}} edges</span>
            </div>
          </article>`;
        }}).join("") || '<p class="text-xs text-[var(--muted-foreground)]">No matching artifacts.</p>';
        grid.querySelectorAll("[data-open-dag]").forEach((btn) => btn.addEventListener("click", () => {{
          renderDetail(btn.dataset.openDag); setTab("dag");
        }}));
      }}

      function renderDag() {{
        const svg = document.getElementById("dag-svg");
        const cols = {{ prd: [], adr: [], spec: [] }};
        data.nodes.forEach((n) => {{ if (cols[n.kind]) cols[n.kind].push(n); }});
        const colOrder = ["prd", "adr", "spec"].filter((k) => cols[k].length);
        const colW = 340, nodeW = 190, nodeH = 34, gapY = 12, padX = 36, padY = 36;
        const maxRows = Math.max(1, ...colOrder.map((k) => cols[k].length));
        const W = Math.max(580, colOrder.length * colW + padX * 2 + 110);
        const H = maxRows * (nodeH + gapY) + padY + 24;
        const pos = new Map();
        const parts = [];
        colOrder.forEach((k, ci) => {{
          const x = padX + ci * colW;
          parts.push(`<text x="${{x + nodeW / 2}}" y="20" text-anchor="middle" fill="var(--muted-foreground)" font-size="12" font-weight="600">${{k.toUpperCase()}}S (${{cols[k].length}})</text>`);
          cols[k].forEach((n, ri) => {{
            const y = padY + ri * (nodeH + gapY);
            pos.set(n.id, {{ x, y, cx: x + nodeW / 2, cy: y + nodeH / 2 }});
          }});
        }});
        const activeEdges = new Set();
        const activeNodes = new Set();
        if (selectedId) {{
          activeNodes.add(selectedId);
          (outEdges.get(selectedId) || []).forEach((e) => {{ activeEdges.add(e.source + "->" + e.target); activeNodes.add(e.target); }});
          (inEdges.get(selectedId) || []).forEach((e) => {{ activeEdges.add(e.source + "->" + e.target); activeNodes.add(e.source); }});
        }}
        let sameColIdx = 0;
        data.edges.forEach((e) => {{
          const a = pos.get(e.source), b = pos.get(e.target);
          if (!a || !b) return;
          const isHot = activeEdges.has(e.source + "->" + e.target);
          const opacity = !selectedId ? "0.28" : (isHot ? "0.95" : "0.06");
          const stroke = isHot ? "var(--primary)" : "var(--border)";
          const dash = e.derived ? ' stroke-dasharray="4 3"' : "";
          let d;
          if (a.x === b.x) {{
            // Same-column curved arc to the right so vertical edges never stack on each other.
            const dist = Math.abs(b.cy - a.cy);
            const bulge = Math.min(130, 26 + dist * 0.12 + (sameColIdx % 6) * 8);
            sameColIdx += 1;
            const x1 = a.x + nodeW, y1 = a.cy;
            const x2 = b.x + nodeW, y2 = b.cy;
            const cx = x1 + bulge, cy = (y1 + y2) / 2;
            d = `M ${{x1}} ${{y1}} Q ${{cx}} ${{cy}} ${{x2}} ${{y2}}`;
          }} else {{
            const ltr = a.x < b.x;
            const x1 = ltr ? a.x + nodeW : a.x;
            const x2 = ltr ? b.x : b.x + nodeW;
            const mx = (x1 + x2) / 2;
            d = `M ${{x1}} ${{a.cy}} C ${{mx}} ${{a.cy}} ${{mx}} ${{b.cy}} ${{x2}} ${{b.cy}}`;
          }}
          parts.push(`<path d="${{d}}" fill="none" stroke="${{stroke}}" stroke-opacity="${{opacity}}" stroke-width="${{isHot ? 1.8 : 1}}"${{dash}} />`);
        }});
        data.nodes.forEach((n) => {{
          const p = pos.get(n.id);
          if (!p) return;
          const isSel = n.id === selectedId;
          const isHit = !selectedId || activeNodes.has(n.id);
          const stroke = isSel ? "var(--primary)" : "var(--card-border)";
          const fill = isSel ? "var(--primary)" : "var(--background)";
          const textFill = isSel ? "var(--primary-foreground)" : "var(--foreground)";
          parts.push(`<g data-node="${{esc(n.id)}}" style="cursor:pointer;opacity:${{isHit ? 1 : 0.25}}">
            <rect x="${{p.x}}" y="${{p.y}}" width="${{nodeW}}" height="${{nodeH}}" rx="6" fill="${{fill}}" stroke="${{stroke}}" stroke-width="${{isSel ? 2 : 1}}" />
            <text x="${{p.x + 8}}" y="${{p.y + 21}}" fill="${{textFill}}" font-size="12" font-family="ui-monospace,monospace">${{esc(n.id)}}</text>
          </g>`);
        }});
        svg.setAttribute("viewBox", `0 0 ${{W}} ${{H}}`);
        svg.style.minWidth = W + "px";
        svg.innerHTML = parts.join("");
        svg.querySelectorAll("[data-node]").forEach((g) => g.addEventListener("click", () => {{
          renderDetail(g.dataset.node); renderDag();
        }}));
      }}

      function renderHealth() {{
        const el = document.getElementById("tab-health");
        const diag = data.diagnostics || [];
        const o = data.orphans || {{}};
        const list = (items) => items && items.length
          ? `<ul class="space-y-1 pl-4 list-disc font-mono">${{items.map((x) => `<li>${{esc(typeof x === "string" ? x : x.path + " (" + x.raw + ")")}}</li>`).join("")}}</ul>`
          : '<p class="text-[var(--muted-foreground)]">None</p>';
        el.innerHTML = `
          ${{data.graph_has_errors ? '<div class="p-3 rounded border border-[var(--error)] bg-[var(--card)]">Graph contains hard errors; orphan lists are suppressed until errors are resolved.</div>' : ""}}
          <div class="bg-[var(--card)] border border-[var(--card-border)] rounded p-3 space-y-2">
            <h2 class="text-sm font-semibold m-0">Validation Diagnostics (${{diag.length}})</h2>
            ${{diag.length ? `<ul class="space-y-1 pl-4 list-disc">${{diag.map((d) => `<li><strong>[${{esc(d.severity)}}]</strong> <code>${{esc(d.code)}}</code> — ${{esc(d.message)}}</li>`).join("")}}</ul>` : '<p class="text-[var(--muted-foreground)]">No diagnostics.</p>'}}
          </div>
          <div class="grid grid-cols-1 md:grid-cols-2 gap-3">
            <div class="bg-[var(--card)] border border-[var(--card-border)] rounded p-3 space-y-1">
              <h3 class="text-xs font-semibold m-0">Code files without Governing: (${{(o.code_files_without_governing || []).length}})</h3>
              ${{list(o.code_files_without_governing)}}
            </div>
            <div class="bg-[var(--card)] border border-[var(--card-border)] rounded p-3 space-y-1">
              <h3 class="text-xs font-semibold m-0">Unrecognized Governing: (${{(o.code_files_with_unrecognized_governing || []).length}})</h3>
              ${{list(o.code_files_with_unrecognized_governing)}}
            </div>
            <div class="bg-[var(--card)] border border-[var(--card-border)] rounded p-3 space-y-1">
              <h3 class="text-xs font-semibold m-0">Specs without implementing code (${{(o.specs_without_implementing_code || []).length}})</h3>
              ${{list(o.specs_without_implementing_code)}}
            </div>
            <div class="bg-[var(--card)] border border-[var(--card-border)] rounded p-3 space-y-1">
              <h3 class="text-xs font-semibold m-0">ADRs without implementing spec (${{(o.adrs_without_implementing_spec || []).length}})</h3>
              ${{list(o.adrs_without_implementing_spec)}}
            </div>
          </div>
        `;
      }}

      document.getElementById("search-input").addEventListener("input", renderCatalog);
      document.getElementById("kind-filter").addEventListener("change", renderCatalog);
      statusSel.addEventListener("change", renderCatalog);
      modSel.addEventListener("change", renderCatalog);
      document.getElementById("dag-clear").addEventListener("click", () => {{ renderDetail(null); renderDag(); }});
      renderCatalog();
      renderHealth();
      setTab("catalog");
    }})();
  </script>
</body>
</html>
"""


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="build_preview",
        description="Build a zero-install HTML/JSON architecture & DAG explorer for sdd-docs --preview.",
    )
    parser.add_argument("--root", default=".", help="Project root directory (default: cwd)")
    parser.add_argument("--module", default=None, help="Scope preview to a single workspace module")
    parser.add_argument("--format", choices=("html", "json"), default="html", help="Output format (default: html)")
    parser.add_argument("--output", default=None, help="Write output to this file instead of stdout")
    parser.add_argument("--compact", action="store_true", help="Omit prose summaries for very large repositories")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    root = Path(args.root)
    if not root.is_dir():
        print(f"error: root directory does not exist: {root}", file=sys.stderr)
        return 2

    try:
        data = build_preview_data(root=root, module_filter=args.module, compact=args.compact)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    output_text = json.dumps(data, indent=2, sort_keys=True) if args.format == "json" else render_html(data)
    if args.output:
        out_path = Path(args.output)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(output_text, encoding="utf-8")
    else:
        print(output_text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
