---
name: project-module-graph
description: Generate project module maps and architecture dependency diagrams as standalone HTML pages. Use when the user asks for a module graph, module diagram, architecture map, dependency map, codebase overview, component relationship chart, or wants the current repository summarized visually in an HTML page.
---

# Project Module Graph

## Overview

Create a reviewable, standalone HTML page that explains a repository's module structure. Prefer a source-backed graph over a generic diagram: scan files and imports, read project docs and entry points, then enrich the generated graph with human-readable responsibilities and runtime flow.

Use `scripts/generate_module_graph_html.py` for a first draft when the project is local. Treat the generated page as a scaffold, not the final answer.

## Workflow

1. Inspect the repository shape.
   - Run `pwd`, `rg --files`, `find . -maxdepth 2 -name README.md`, and targeted `sed` reads of root config files.
   - Identify source roots such as `src`, `app`, `lib`, `packages`, `apps`, `pkg`, or framework-specific entry folders.
   - Note entry points, package/build config, runtime boundaries, and generated folders to exclude.

2. Infer module boundaries.
   - Start with top-level source folders.
   - Split large folders into meaningful submodules when their internals are independently important.
   - Keep protocol/types/config modules distinct from UI and runtime modules.
   - Include external runtime boundaries when they matter, such as browser APIs, databases, queues, SDKs, CLIs, or third-party services.

3. Generate a first-draft HTML graph.
   - Run:

     ```bash
     python3 /path/to/project-module-graph/scripts/generate_module_graph_html.py . -o docs/module-graph.html
     ```

   - Pass `--source-root src` or multiple `--source-root` values when auto-detection is wrong.
   - Pass `--title "Project Name 模块图"` when the user requested a specific title.

4. Enrich the model by reading the code.
   - Read module README files, public index files, app entry points, runtime orchestration hooks/classes, and tool/adapter registries.
   - Replace generated placeholder responsibilities with concise, repo-specific descriptions.
   - Add important runtime edges that import scanning cannot see, such as config-to-factory mapping, browser extension wiring, event bus flow, dependency injection, service calls, or content script messaging.
   - Add or rename nodes so the graph matches how maintainers discuss the system, not only the directory tree.

5. Make the HTML useful as documentation.
   - Keep the file self-contained: no CDN, remote scripts, or external assets.
   - Include an embedded JSON model in `<script id="module-graph-model" type="application/json">` or equivalent so future edits can update data instead of redrawing markup.
   - Include at least: title, source summary, module graph, selected-module detail panel, inter-module dependency table, and a main runtime/request flow.
   - Use stable `data-*` attributes for nodes and edges when adding custom markup.
   - Prefer clear labels and restrained styling over decorative visuals.

6. Validate before handoff.
   - Run a syntax check on inline scripts with Node or a browser-capable validator.
   - Confirm every edge references an existing node.
   - Open the HTML when a browser tool is available and check desktop/mobile layout, console errors, node selection, and filter/highlight interactions.
   - If browser validation is not available, say so in the final answer and report the static checks performed.

## Script

`scripts/generate_module_graph_html.py` scans local source files, groups them into modules, infers relative imports, assigns a simple layered layout, and writes a standalone HTML page.

Typical usage:

```bash
python3 ~/.codex/skills/project-module-graph/scripts/generate_module_graph_html.py /path/to/repo \
  --source-root src \
  --output docs/module-graph.html \
  --title "Repository 模块图"
```

The script is intentionally conservative. It can miss non-relative imports, framework routing, dependency injection, dynamic module loading, and runtime relationships. Use it to avoid rebuilding HTML scaffolding; rely on repository reading for final accuracy.

## Quality Bar

- The graph must answer "what are the important modules and how do they depend on each other?"
- Arrows should represent import, composition, configuration, runtime call, or environment boundary direction; label ambiguous edges.
- Details should explain responsibility, key files, direct dependencies, and extension points.
- Tables should summarize evidence from scans: file counts, import counts, source roots, and notable external dependencies.
- The page should be directly openable from disk with a `file://` URL.
- Do not overwrite a user's existing documentation unless asked; create `docs/module-graph.html` by default.

## Handoff

Report the delivered HTML path, the source roots scanned, what was manually enriched beyond import scanning, and the validation performed.
