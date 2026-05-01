#!/usr/bin/env python3
"""Generate a standalone HTML module graph from a local project.

This script is intentionally conservative: it scans source files, groups them
by top-level module, infers relative import edges where possible, and emits a
single HTML file that can be hand-tuned by Codex for project-specific labels.
"""

from __future__ import annotations

import argparse
import html
import json
import os
import re
from collections import Counter, defaultdict, deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable


EXCLUDED_DIRS = {
    ".git",
    ".hg",
    ".svn",
    ".next",
    ".nuxt",
    ".output",
    ".turbo",
    ".venv",
    "__pycache__",
    "build",
    "coverage",
    "dist",
    "dist-renderer",
    "node_modules",
    "out",
    "target",
    "vendor",
}

CODE_EXTENSIONS = {
    ".c",
    ".cc",
    ".cpp",
    ".cs",
    ".go",
    ".java",
    ".js",
    ".jsx",
    ".kt",
    ".mjs",
    ".php",
    ".py",
    ".rb",
    ".rs",
    ".swift",
    ".ts",
    ".tsx",
}

SOURCE_ROOT_CANDIDATES = ("src", "app", "apps", "lib", "libs", "packages", "pkg", "cmd")

JS_IMPORT_RE = re.compile(
    r"""(?:\bimport\s+(?:type\s+)?(?:[^'"]*?\s+from\s+)?|"""
    r"""\bexport\s+(?:type\s+)?[^'"]*?\s+from\s+|"""
    r"""\brequire\s*\(\s*|"""
    r"""\bimport\s*\(\s*)['"]([^'"]+)['"]""",
    re.MULTILINE,
)
PY_IMPORT_RE = re.compile(r"^\s*(?:from\s+([.\w]+)\s+import|import\s+([.\w]+))", re.MULTILINE)


@dataclass
class Module:
    id: str
    label: str
    path: str
    group: str
    files: list[str] = field(default_factory=list)
    imports: Counter[str] = field(default_factory=Counter)
    imports_external: Counter[str] = field(default_factory=Counter)

    @property
    def file_count(self) -> int:
        return len(self.files)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project_root", nargs="?", default=".", help="Project directory to scan.")
    parser.add_argument(
        "-o",
        "--output",
        default="docs/module-graph.html",
        help="HTML output path, relative to project_root unless absolute.",
    )
    parser.add_argument("--title", default=None, help="Page title. Defaults to '<folder> module graph'.")
    parser.add_argument(
        "--source-root",
        action="append",
        default=[],
        help="Directory to treat as a source root. Can be passed multiple times.",
    )
    parser.add_argument(
        "--max-files",
        type=int,
        default=3000,
        help="Maximum source files to scan before stopping.",
    )
    return parser.parse_args()


def is_ignored(path: Path) -> bool:
    return any(part in EXCLUDED_DIRS for part in path.parts)


def discover_source_roots(root: Path, explicit: list[str]) -> list[Path]:
    if explicit:
        roots = [root / item for item in explicit]
        return [item.resolve() for item in roots if item.exists() and item.is_dir()]

    found: list[Path] = []
    for name in SOURCE_ROOT_CANDIDATES:
        candidate = root / name
        if candidate.exists() and candidate.is_dir():
            found.append(candidate.resolve())

    return found or [root.resolve()]


def iter_source_files(root: Path, source_roots: list[Path], max_files: int) -> list[Path]:
    files: list[Path] = []

    for source_root in source_roots:
        for current_root, dirs, names in os.walk(source_root):
            current = Path(current_root)
            dirs[:] = [name for name in dirs if name not in EXCLUDED_DIRS]
            if is_ignored(current.relative_to(root)):
                continue
            for name in names:
                path = current / name
                if path.suffix.lower() not in CODE_EXTENSIONS:
                    continue
                files.append(path.resolve())
                if len(files) >= max_files:
                    return files

    return files


def module_for_file(root: Path, source_roots: list[Path], file_path: Path) -> tuple[str, str]:
    for source_root in sorted(source_roots, key=lambda item: len(item.parts), reverse=True):
        try:
            rel = file_path.relative_to(source_root)
        except ValueError:
            continue

        root_rel = source_root.relative_to(root)
        if len(rel.parts) == 1:
            module_id = rel.stem
            module_path = str((root_rel / rel.name).with_suffix("")).replace(os.sep, "/")
        else:
            module_id = rel.parts[0]
            module_path = str(root_rel / module_id).replace(os.sep, "/")
        return sanitize_id(module_id), module_path

    rel = file_path.relative_to(root)
    return sanitize_id(rel.parts[0]), rel.parts[0]


def sanitize_id(value: str) -> str:
    normalized = re.sub(r"[^a-zA-Z0-9_-]+", "-", value.strip()).strip("-").lower()
    return normalized or "root"


def read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return path.read_text(encoding="utf-8", errors="ignore")


def extract_imports(file_path: Path, text: str) -> list[str]:
    suffix = file_path.suffix.lower()
    if suffix in {".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx"}:
        return [match.group(1) for match in JS_IMPORT_RE.finditer(text)]
    if suffix == ".py":
        imports = []
        for match in PY_IMPORT_RE.finditer(text):
            imports.append(match.group(1) or match.group(2) or "")
        return imports
    return []


def candidate_paths(base_dir: Path, spec: str) -> Iterable[Path]:
    raw = (base_dir / spec).resolve()
    yield raw
    for ext in CODE_EXTENSIONS:
        yield raw.with_suffix(ext)
    for ext in CODE_EXTENSIONS:
        yield raw / f"index{ext}"
        yield raw / f"__init__{ext}"


def resolve_relative_import(base_dir: Path, spec: str) -> Path | None:
    if not spec.startswith("."):
        return None
    for candidate in candidate_paths(base_dir, spec):
        if candidate.exists() and candidate.is_file():
            return candidate.resolve()
    return None


def classify_group(module: Module) -> str:
    name = f"{module.id} {module.path}".lower()
    if any(token in name for token in ("protocol", "schema", "types", "contract", "config")):
        return "contract"
    if any(token in name for token in ("ui", "frontend", "renderer", "component", "view", "page")):
        return "ui"
    if any(token in name for token in ("core", "runtime", "service", "engine", "worker", "server", "api")):
        return "runtime"
    if any(token in name for token in ("app", "panel", "route", "screen")):
        return "app"
    return module.group


def build_model(root: Path, source_roots: list[Path], files: list[Path]) -> dict:
    modules: dict[str, Module] = {}
    file_to_module: dict[Path, str] = {}

    for file_path in files:
        module_id, module_path = module_for_file(root, source_roots, file_path)
        module = modules.setdefault(
            module_id,
            Module(id=module_id, label=module_id, path=module_path, group="module"),
        )
        module.files.append(str(file_path.relative_to(root)).replace(os.sep, "/"))
        file_to_module[file_path] = module_id

    for file_path in files:
        module_id = file_to_module[file_path]
        module = modules[module_id]
        text = read_text(file_path)
        for spec in extract_imports(file_path, text):
            if not spec:
                continue
            resolved = resolve_relative_import(file_path.parent, spec)
            if resolved and resolved in file_to_module:
                target = file_to_module[resolved]
                if target != module_id:
                    module.imports[target] += 1
                continue
            if not spec.startswith("."):
                module.imports_external[spec.split("/", 1)[0]] += 1

    for module in modules.values():
        module.group = classify_group(module)

    edges = []
    for module in modules.values():
        for target, count in module.imports.items():
            edges.append(
                {
                    "id": f"{module.id}-to-{target}",
                    "from": module.id,
                    "to": target,
                    "label": f"imports {count}",
                    "count": count,
                }
            )

    roots = sorted(str(item.relative_to(root)).replace(os.sep, "/") for item in source_roots)
    return {
        "meta": {
            "project": root.name,
            "sourceRoots": roots,
            "fileCount": len(files),
            "moduleCount": len(modules),
            "edgeCount": len(edges),
        },
        "modules": [
            {
                "id": module.id,
                "label": module.label,
                "path": module.path,
                "group": module.group,
                "fileCount": module.file_count,
                "sampleFiles": module.files[:8],
                "imports": [{"id": key, "count": value} for key, value in module.imports.most_common()],
                "externalImports": [
                    {"id": key, "count": value} for key, value in module.imports_external.most_common(8)
                ],
            }
            for module in sorted(modules.values(), key=lambda item: item.label)
        ],
        "edges": sorted(edges, key=lambda item: (item["from"], item["to"])),
    }


def assign_layout(model: dict) -> None:
    modules = model["modules"]
    incoming: dict[str, int] = defaultdict(int)
    outgoing: dict[str, int] = defaultdict(int)
    adjacency: dict[str, list[str]] = defaultdict(list)

    for edge in model["edges"]:
        outgoing[edge["from"]] += 1
        incoming[edge["to"]] += 1
        adjacency[edge["from"]].append(edge["to"])

    ids = {module["id"] for module in modules}
    layer: dict[str, int] = {module_id: 0 for module_id in ids}
    queue = deque(sorted(module_id for module_id in ids if incoming[module_id] == 0))

    while queue:
        current = queue.popleft()
        for target in adjacency[current]:
            next_layer = min(layer[current] + 1, 4)
            if next_layer > layer[target]:
                layer[target] = next_layer
            incoming[target] -= 1
            if incoming[target] <= 0:
                queue.append(target)

    groups: dict[int, list[dict]] = defaultdict(list)
    for module in modules:
        groups[layer[module["id"]]].append(module)

    for col, items in groups.items():
        items.sort(key=lambda item: (-outgoing[item["id"]], item["label"]))
        for row, module in enumerate(items):
            module["x"] = 70 + col * 300
            module["y"] = 84 + row * 126
            module["w"] = 230
            module["h"] = 92

    max_col = max(groups.keys() or [0])
    max_rows = max((len(items) for items in groups.values()), default=1)
    model["meta"]["canvasWidth"] = max(1120, 120 + (max_col + 1) * 300)
    model["meta"]["canvasHeight"] = max(700, 160 + max_rows * 126)


def render_html(model: dict, title: str) -> str:
    model_json = json.dumps(model, ensure_ascii=False, indent=2)
    safe_model_json = model_json.replace("</", "<\\/")
    escaped_title = html.escape(title)
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{escaped_title}</title>
  <style>
    :root {{
      --bg: #f6f7f9;
      --surface: #ffffff;
      --surface-2: #eef2f7;
      --text: #17202a;
      --muted: #5b6675;
      --line: #c8d0db;
      --line-strong: #8592a3;
      --shadow: 0 16px 40px rgba(24, 35, 55, 0.10);
      --contract: #c94c4c;
      --ui: #00856f;
      --runtime: #7353ba;
      --app: #c77900;
      --module: #2f80ed;
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      background: var(--bg);
      color: var(--text);
      font-family: ui-sans-serif, system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
      line-height: 1.5;
    }}
    .page {{ width: min(1480px, calc(100% - 40px)); margin: 0 auto; padding: 28px 0 40px; }}
    .header {{ display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: 24px; align-items: end; margin-bottom: 18px; }}
    .eyebrow {{ margin: 0 0 6px; color: var(--muted); font-size: 13px; font-weight: 800; text-transform: uppercase; }}
    h1 {{ margin: 0; font-size: clamp(28px, 4vw, 44px); line-height: 1.08; letter-spacing: 0; }}
    .lead {{ max-width: 780px; margin: 12px 0 0; color: var(--muted); font-size: 16px; }}
    .metrics {{ display: grid; grid-template-columns: repeat(3, 118px); gap: 10px; }}
    .metric {{ min-height: 72px; padding: 12px 14px; background: var(--surface); border: 1px solid var(--line); border-radius: 8px; box-shadow: 0 8px 24px rgba(24, 35, 55, 0.06); }}
    .metric strong {{ display: block; font-size: 24px; line-height: 1; }}
    .metric span {{ display: block; margin-top: 7px; color: var(--muted); font-size: 12px; }}
    .section {{ background: var(--surface); border: 1px solid var(--line); border-radius: 8px; box-shadow: var(--shadow); overflow: hidden; }}
    .toolbar {{ display: flex; flex-wrap: wrap; gap: 10px; align-items: center; justify-content: space-between; padding: 14px 16px; border-bottom: 1px solid var(--line); background: #fbfcfe; }}
    .filters {{ display: flex; flex-wrap: wrap; gap: 8px; }}
    .filter {{ min-height: 34px; padding: 0 12px; border: 1px solid var(--line); border-radius: 7px; background: #fff; color: var(--text); font: inherit; font-size: 13px; cursor: pointer; }}
    .filter[aria-pressed="true"] {{ border-color: #17202a; background: #17202a; color: #fff; }}
    .shell {{ display: grid; grid-template-columns: minmax(0, 1fr) 340px; min-height: 700px; }}
    .graph-wrap {{ overflow: auto; background: linear-gradient(rgba(120,132,150,.07) 1px, transparent 1px), linear-gradient(90deg, rgba(120,132,150,.07) 1px, transparent 1px), #fff; background-size: 34px 34px; }}
    svg {{ display: block; width: 100%; min-width: 1000px; }}
    .details {{ border-left: 1px solid var(--line); background: #fbfcfe; padding: 18px; }}
    .details h2 {{ margin: 0 0 8px; font-size: 20px; line-height: 1.2; }}
    .path {{ display: inline-flex; max-width: 100%; margin-bottom: 16px; padding: 5px 8px; border-radius: 6px; background: var(--surface-2); color: #344052; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 12px; overflow-wrap: anywhere; }}
    .details p {{ margin: 0 0 14px; color: var(--muted); font-size: 14px; }}
    .list {{ display: grid; gap: 10px; margin: 0; padding: 0; list-style: none; }}
    .list li {{ padding: 10px 12px; border: 1px solid var(--line); border-radius: 7px; background: #fff; font-size: 13px; }}
    .list strong {{ display: block; margin-bottom: 3px; color: #344052; font-size: 12px; text-transform: uppercase; }}
    code {{ font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 12px; color: #29384a; }}
    .tables {{ display: grid; grid-template-columns: minmax(0, 1fr) minmax(320px, .72fr); gap: 18px; margin-top: 18px; }}
    .panel {{ padding: 18px; }}
    .panel h2 {{ margin: 0 0 14px; font-size: 20px; }}
    table {{ width: 100%; border-collapse: collapse; font-size: 13px; }}
    th, td {{ padding: 10px 9px; border-bottom: 1px solid var(--line); text-align: left; vertical-align: top; }}
    th {{ color: #344052; font-size: 12px; text-transform: uppercase; background: #fbfcfe; }}
    tr:last-child td {{ border-bottom: 0; }}
    .node {{ cursor: pointer; transition: opacity 140ms ease; }}
    .node rect {{ stroke-width: 2; filter: drop-shadow(0 10px 14px rgba(24, 35, 55, 0.12)); }}
    .node-title {{ font-size: 15px; font-weight: 800; fill: #17202a; }}
    .node-subtitle {{ font-size: 11px; fill: #4f5d6f; }}
    .node-meta {{ font-size: 11px; font-weight: 700; fill: #344052; }}
    .edge path {{ fill: none; stroke: var(--line-strong); stroke-width: 2; marker-end: url(#arrow); }}
    .edge text {{ font-size: 11px; fill: #526071; paint-order: stroke; stroke: #fff; stroke-width: 4px; stroke-linejoin: round; }}
    .is-muted {{ opacity: .16; }}
    .node.is-active rect {{ stroke-width: 3; }}
    .edge.is-active path {{ stroke: #17202a; stroke-width: 3; }}
    @media (max-width: 960px) {{ .header, .shell, .tables {{ grid-template-columns: 1fr; }} .metrics {{ grid-template-columns: repeat(3, minmax(0, 1fr)); }} .details {{ border-left: 0; border-top: 1px solid var(--line); }} }}
    @media (max-width: 640px) {{ .page {{ width: min(100% - 22px, 1480px); }} .metrics {{ grid-template-columns: 1fr; }} }}
  </style>
</head>
<body>
  <main class="page">
    <header class="header">
      <div>
        <p class="eyebrow">Project Architecture</p>
        <h1>{escaped_title}</h1>
        <p class="lead">This page is generated from local source files and relative imports. Use it as a first draft, then refine module labels, responsibilities, and runtime flow after reading project docs and entry points.</p>
      </div>
      <div class="metrics">
        <div class="metric"><strong id="moduleCount"></strong><span>modules</span></div>
        <div class="metric"><strong id="fileCount"></strong><span>source files</span></div>
        <div class="metric"><strong id="edgeCount"></strong><span>module edges</span></div>
      </div>
    </header>
    <section class="section">
      <div class="toolbar">
        <div class="filters" id="filters"></div>
        <span id="sourceRoots" class="lead"></span>
      </div>
      <div class="shell">
        <div class="graph-wrap">
          <svg id="graph" role="img" aria-label="{html.escape(title)} module graph">
            <defs><marker id="arrow" markerWidth="10" markerHeight="10" refX="8" refY="5" orient="auto" markerUnits="strokeWidth"><path d="M 0 0 L 10 5 L 0 10 z" fill="#8592a3"></path></marker></defs>
          </svg>
        </div>
        <aside class="details" id="details" aria-live="polite"></aside>
      </div>
    </section>
    <section class="tables">
      <div class="section panel">
        <h2>Inter-module imports</h2>
        <table><thead><tr><th>From</th><th>To</th><th>Count</th></tr></thead><tbody id="edgeRows"></tbody></table>
      </div>
      <div class="section panel">
        <h2>Largest modules</h2>
        <table><thead><tr><th>Module</th><th>Files</th><th>Group</th></tr></thead><tbody id="moduleRows"></tbody></table>
      </div>
    </section>
  </main>

  <script id="module-graph-model" type="application/json">
{safe_model_json}
  </script>
  <script>
    const model = JSON.parse(document.querySelector("#module-graph-model").textContent);
    window.__MODULE_GRAPH_MODEL__ = model;
    const styles = {{
      app: {{ fill: "#fff5df", stroke: "#c77900", label: "App" }},
      contract: {{ fill: "#fff0f0", stroke: "#c94c4c", label: "Contract" }},
      module: {{ fill: "#eaf4ff", stroke: "#2f80ed", label: "Module" }},
      runtime: {{ fill: "#f3efff", stroke: "#7353ba", label: "Runtime" }},
      ui: {{ fill: "#eaf9f3", stroke: "#00856f", label: "UI" }}
    }};
    const graph = document.querySelector("#graph");
    const details = document.querySelector("#details");
    const byId = new Map(model.modules.map((m) => [m.id, m]));
    let active = model.modules[0]?.id || "";
    let filter = "all";

    document.querySelector("#moduleCount").textContent = model.meta.moduleCount;
    document.querySelector("#fileCount").textContent = model.meta.fileCount;
    document.querySelector("#edgeCount").textContent = model.meta.edgeCount;
    document.querySelector("#sourceRoots").textContent = `Roots: ${{model.meta.sourceRoots.join(", ") || "."}}`;

    function esc(value) {{
      return String(value).replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;").replaceAll('"', "&quot;");
    }}
    function el(name, attrs = {{}}) {{
      const item = document.createElementNS("http://www.w3.org/2000/svg", name);
      for (const [key, value] of Object.entries(attrs)) item.setAttribute(key, String(value));
      return item;
    }}
    function anchor(a, b, offset = 0) {{
      const ac = {{ x: a.x + a.w / 2, y: a.y + a.h / 2 }};
      const bc = {{ x: b.x + b.w / 2, y: b.y + b.h / 2 }};
      const dx = bc.x - ac.x;
      const dy = bc.y - ac.y;
      if (Math.abs(dx) >= Math.abs(dy)) {{
        return {{ sx: dx >= 0 ? a.x + a.w : a.x, sy: ac.y + offset, tx: dx >= 0 ? b.x : b.x + b.w, ty: bc.y + offset }};
      }}
      return {{ sx: ac.x + offset, sy: dy >= 0 ? a.y + a.h : a.y, tx: bc.x + offset, ty: dy >= 0 ? b.y : b.y + b.h }};
    }}
    function edgePath(edge, index) {{
      const a = byId.get(edge.from);
      const b = byId.get(edge.to);
      const p = anchor(a, b, ((index % 5) - 2) * 8);
      const dx = p.tx - p.sx;
      const dy = p.ty - p.sy;
      if (Math.abs(dx) >= Math.abs(dy)) {{
        const c = Math.max(Math.abs(dx) * .42, 42);
        return {{ d: `M ${{p.sx}} ${{p.sy}} C ${{p.sx + (dx >= 0 ? c : -c)}} ${{p.sy}}, ${{p.tx - (dx >= 0 ? c : -c)}} ${{p.ty}}, ${{p.tx}} ${{p.ty}}`, x: (p.sx + p.tx) / 2, y: (p.sy + p.ty) / 2 }};
      }}
      const c = Math.max(Math.abs(dy) * .42, 42);
      return {{ d: `M ${{p.sx}} ${{p.sy}} C ${{p.sx}} ${{p.sy + (dy >= 0 ? c : -c)}}, ${{p.tx}} ${{p.ty - (dy >= 0 ? c : -c)}}, ${{p.tx}} ${{p.ty}}`, x: (p.sx + p.tx) / 2, y: (p.sy + p.ty) / 2 }};
    }}
    function related(id) {{
      const out = new Set([id]);
      model.edges.forEach((edge) => {{
        if (edge.from === id) out.add(edge.to);
        if (edge.to === id) out.add(edge.from);
      }});
      return out;
    }}
    function renderFilters() {{
      const groups = ["all", ...new Set(model.modules.map((m) => m.group))].sort();
      document.querySelector("#filters").innerHTML = groups.map((group) => `<button class="filter" type="button" data-filter="${{esc(group)}}" aria-pressed="${{group === filter}}">${{esc(group)}}</button>`).join("");
      document.querySelectorAll(".filter").forEach((button) => {{
        button.addEventListener("click", () => {{
          filter = button.dataset.filter;
          renderFilters();
          highlight(active);
        }});
      }});
    }}
    function renderGraph() {{
      graph.setAttribute("viewBox", `0 0 ${{model.meta.canvasWidth}} ${{model.meta.canvasHeight}}`);
      graph.style.height = `${{model.meta.canvasHeight}}px`;
      const edges = el("g", {{ class: "edges" }});
      model.edges.forEach((edge, index) => {{
        const g = el("g", {{ class: "edge", "data-from": edge.from, "data-to": edge.to }});
        const path = edgePath(edge, index);
        g.append(el("path", {{ d: path.d }}));
        const text = el("text", {{ x: path.x, y: path.y - 6, "text-anchor": "middle" }});
        text.textContent = edge.label;
        g.append(text);
        edges.append(g);
      }});
      const nodes = el("g", {{ class: "nodes" }});
      model.modules.forEach((module) => {{
        const style = styles[module.group] || styles.module;
        const g = el("g", {{ class: "node", tabindex: "0", role: "button", "data-id": module.id, "data-group": module.group }});
        g.append(el("rect", {{ x: module.x, y: module.y, width: module.w, height: module.h, rx: 8, fill: style.fill, stroke: style.stroke }}));
        const title = el("text", {{ class: "node-title", x: module.x + 14, y: module.y + 30 }});
        title.textContent = module.label;
        g.append(title);
        const subtitle = el("text", {{ class: "node-subtitle", x: module.x + 14, y: module.y + 52 }});
        subtitle.textContent = module.path;
        g.append(subtitle);
        const meta = el("text", {{ class: "node-meta", x: module.x + module.w - 14, y: module.y + module.h - 15, "text-anchor": "end" }});
        meta.textContent = `${{module.fileCount}} files`;
        g.append(meta);
        g.addEventListener("click", () => setActive(module.id));
        g.addEventListener("keydown", (event) => {{
          if (event.key === "Enter" || event.key === " ") {{ event.preventDefault(); setActive(module.id); }}
        }});
        g.addEventListener("mouseenter", () => highlight(module.id));
        g.addEventListener("mouseleave", () => highlight(active));
        nodes.append(g);
      }});
      graph.append(edges, nodes);
    }}
    function renderDetails(id) {{
      const module = byId.get(id);
      if (!module) return;
      const imports = module.imports.length ? module.imports.map((item) => `<code>${{esc(item.id)}} (${{item.count}})</code>`).join(" / ") : "none";
      const external = module.externalImports.length ? module.externalImports.map((item) => `<code>${{esc(item.id)}} (${{item.count}})</code>`).join(" / ") : "none";
      const samples = module.sampleFiles.map((file) => `<li><code>${{esc(file)}}</code></li>`).join("");
      details.innerHTML = `<h2>${{esc(module.label)}}</h2><span class="path">${{esc(module.path)}}</span><p>Edit the model to replace this generated summary with a human-authored responsibility statement.</p><ul class="list"><li><strong>Group</strong>${{esc(module.group)}}</li><li><strong>Internal imports</strong>${{imports}}</li><li><strong>External imports</strong>${{external}}</li><li><strong>Sample files</strong><ul>${{samples}}</ul></li></ul>`;
    }}
    function highlight(id) {{
      const r = related(id);
      document.querySelectorAll(".node").forEach((node) => {{
        const nodeId = node.dataset.id;
        const hidden = filter !== "all" && node.dataset.group !== filter;
        node.classList.toggle("is-active", nodeId === id);
        node.classList.toggle("is-muted", hidden || !r.has(nodeId));
      }});
      document.querySelectorAll(".edge").forEach((edge) => {{
        const connected = edge.dataset.from === id || edge.dataset.to === id;
        edge.classList.toggle("is-active", connected);
        edge.classList.toggle("is-muted", !connected);
      }});
    }}
    function setActive(id) {{ active = id; renderDetails(id); highlight(id); }}
    function renderTables() {{
      document.querySelector("#edgeRows").innerHTML = model.edges.map((edge) => `<tr><td><code>${{esc(edge.from)}}</code></td><td><code>${{esc(edge.to)}}</code></td><td>${{edge.count}}</td></tr>`).join("") || `<tr><td colspan="3">No inter-module relative imports found.</td></tr>`;
      document.querySelector("#moduleRows").innerHTML = [...model.modules].sort((a, b) => b.fileCount - a.fileCount).slice(0, 12).map((module) => `<tr><td><code>${{esc(module.id)}}</code></td><td>${{module.fileCount}}</td><td>${{esc(module.group)}}</td></tr>`).join("");
    }}
    renderFilters();
    renderGraph();
    renderTables();
    setActive(active);
    console.info("[module-graph]", model.meta);
  </script>
</body>
</html>
"""


def main() -> int:
    args = parse_args()
    root = Path(args.project_root).expanduser().resolve()
    if not root.exists() or not root.is_dir():
        raise SystemExit(f"Project root does not exist or is not a directory: {root}")

    source_roots = discover_source_roots(root, args.source_root)
    files = iter_source_files(root, source_roots, args.max_files)
    model = build_model(root, source_roots, files)
    assign_layout(model)

    output = Path(args.output).expanduser()
    if not output.is_absolute():
        output = root / output
    output.parent.mkdir(parents=True, exist_ok=True)

    title = args.title or f"{root.name} module graph"
    output.write_text(render_html(model, title), encoding="utf-8")
    print(f"Wrote {output}")
    print(
        f"Scanned {model['meta']['fileCount']} files, "
        f"{model['meta']['moduleCount']} modules, {model['meta']['edgeCount']} edges."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
