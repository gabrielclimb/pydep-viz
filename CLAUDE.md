# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

`pydep-viz` is a **local web app** that visualises a Python project's dependency tree and package
sizes. A FastAPI backend serves a single analysis endpoint and a self-contained D3 frontend. There
is no build step and no JS toolchain — the frontend is one static HTML file loading D3 from a CDN.

## Commands

```bash
uv run pydepviz                 # install deps in an isolated env, launch, open browser
uv run pydepviz --no-browser    # don't auto-open (useful when driving via curl/Playwright)
uv run pydepviz --port 9000     # default port is 8077
```

The interpreter must be **Python ≥ 3.11** (the analyzer uses `tomllib`). The system `python3` here
is 3.9 — always go through `uv` (which resolves 3.13).

There is currently **no test suite and no linter configured**. To exercise changes:

```bash
# Backend smoke test (both analysis modes) without the browser:
uv run python -c "from pydepviz import analyzer; print(analyzer.analyze_installed()['package_count'])"

# Hit the API directly (server must be running):
curl "http://127.0.0.1:8077/api/analyze?source=installed"
curl "http://127.0.0.1:8077/api/analyze?source=requirements&value=<path-or-url>"
```

The static frontend is re-read from disk on every request, so **editing `index.html` needs only a
browser refresh** — no server restart. Changing Python code does require restarting the server
(`lsof -ti tcp:8077 | xargs kill -9` if the port is stuck).

## Architecture

Three files carry the whole app:

- **`pydepviz/analyzer.py`** — all analysis logic. Produces a single JSON-serialisable shape
  (`{mode, source, total_size, package_count, nodes, edges, roots, warnings}`) that both analysis
  modes and all three frontend views consume identically. The two modes:
  - `analyze_installed(site_packages=None)` — introspects an installed environment via
    `importlib.metadata`. Sizes are **real on-disk bytes** from each distribution's RECORD. Accepts
    a venv root or `site-packages` path; `None` means the running interpreter.
  - `analyze_requirements(path_or_url)` — parses a `requirements.txt`/`pyproject.toml` (local path
    or URL) and resolves the graph against the **PyPI JSON API** with a thread pool. Sizes are
    **estimated** from each package's latest wheel (download size, not unpacked); version pins are
    ignored. This mode is a guide, not exact.
  - `_finalise()` is the shared tail both modes funnel through — it dedupes edges, drops edges to
    unknown targets, computes `roots` (indegree 0), and sums unique package sizes into `total_size`.

- **`pydepviz/server.py`** — thin FastAPI layer. One real endpoint, `GET /api/analyze`, dispatching
  on `source` ∈ {`installed`, `path`, `requirements`}; serves `static/index.html` at `/`.

- **`pydepviz/static/index.html`** — the entire UI (HTML + CSS + vanilla JS + D3). Key pieces:
  - `analyze()` calls the API and builds lookup maps `BYNAME` (id→node) and `REQBY` (reverse edges).
  - `buildHierarchy()` turns the dependency **DAG** into a nested tree rooted at `DATA.roots`, used
    by the Tree view. It carries an ancestor set down each branch and emits a non-expandable
    `↻ seen` leaf when a node repeats on its own path — this is the **cycle guard**; without it a DAG
    would recurse forever. Cross-branch duplication of shared deps is intentional (pipdeptree-style).
  - Three views behind `#viewToggle`: `renderTreemap()` (flat — one cell per package, sized by
    bytes), `renderTree()` (collapsible indented rows via `buildHierarchy()`), `renderGraph()`
    (force-directed). The treemap is deliberately **flat, not nested** — nesting a large DAG
    duplicated shared deps into thousands of tiny cells and read as noise; structure lives in the
    Tree view instead.

## Conventions / gotchas

- The analyzer's `nodes`/`edges`/`roots` contract is the contract between backend and frontend.
  Changing a field name means updating both `analyzer.py` and `index.html`.
- Remote deps files must resolve to **raw** content. `_rewrite_blob_url()` auto-converts
  GitHub/GitLab/Bitbucket `…/blob/…` web URLs (which serve HTML, not the file) to their raw hosts;
  `_read_source()` then rejects anything that still comes back as HTML.
- Marker/extra handling: both modes skip dependencies gated behind an unmet environment marker by
  evaluating with `extra=""`, so optional-extra deps are excluded from the default graph.
