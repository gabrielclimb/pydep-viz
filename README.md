# pydep-viz

Visualise a Python project's **dependency tree** and **package sizes** in a nice browser UI.

![treemap + graph toggle](https://img.shields.io/badge/views-treemap%20%7C%20force%20graph-58a6ff)

## Features

- **Two data sources**
  - **Current environment** — introspects the running interpreter (or any venv / `site-packages` path you give it). Sizes are the **real on-disk bytes** from each package's `RECORD`.
  - **`requirements.txt` / `pyproject.toml`** — by local **path or URL**. Resolves the dependency graph against the PyPI JSON API and **estimates** sizes from the latest wheel of each package.
- **Three views, one toggle**
  - **Treemap** — flat grid, one rectangle per package sized by weight; spot what's eating disk instantly.
  - **Tree** — collapsible indented dependency tree (à la `pipdeptree`); each row shows own size, a size bar, and the cumulative subtree size (`Σ`). Shared deps that recur on a branch are marked `↻ seen` so cycles terminate.
  - **Force graph** — interactive, draggable, zoomable dependency graph; node size = package size, white-ringed nodes are top-level.
- **Per-package size + a prominent total**, hover tooltips, click-through detail panel (deps / dependents), and live search/filter.

## Run

With [`uv`](https://docs.astral.sh/uv/) (recommended):

```bash
git clone https://github.com/gabrielclimb/pydep-viz.git
cd pydep-viz
uv run pydepviz          # installs deps in an isolated env and launches
```

Needs Python ≥ 3.11 (`uv` resolves this for you). The app opens at <http://127.0.0.1:8077>.

Or with pip:

```bash
pip install -e .
pydepviz                 # opens http://127.0.0.1:8077
```

Options: `pydepviz --port 9000 --no-browser`.

## Usage

1. Pick a **source** in the top-left dropdown.
2. For *current environment* leave the box blank. For a *venv path* give the venv root or its `site-packages`. For a *deps file* give a path or `https://…` URL.
3. Hit **Analyze**, then toggle **Treemap ⇄ Tree ⇄ Graph**.

> **Remote URLs:** point at the **raw** file. Pasting a GitHub/GitLab/Bitbucket `…/blob/…` web link works too — the app auto-rewrites it to the raw host (a `blob` URL serves an HTML page, not the file).

> **Note on sizes.** The *current environment* mode reflects exactly what's installed on disk. The *requirements/pyproject* mode is an estimate: it takes each package's latest release wheel size (download size, not unpacked) and ignores version pins, so it's a guide rather than an exact figure.

## How it works

- `pydepviz/analyzer.py` — builds the unified `{nodes, edges, total_size, …}` graph for both modes.
- `pydepviz/server.py` — FastAPI: `GET /api/analyze?source=…&value=…` plus the static UI.
- `pydepviz/static/index.html` — self-contained D3 frontend (treemap + force graph).
