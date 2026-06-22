"""Core dependency-tree + size analysis.

Two modes:

* ``analyze_installed`` introspects an installed environment (the current one,
  or any site-packages path) via ``importlib.metadata``.  Sizes are the *real*
  on-disk bytes recorded in each distribution's RECORD file.

* ``analyze_requirements`` takes a ``requirements.txt`` / ``pyproject.toml``
  (local path or URL), resolves the dependency graph against the PyPI JSON API
  and estimates sizes from the latest wheel of each package.

Both return the same JSON-serialisable shape so the frontend treats them
identically::

    {
      "mode": "installed" | "resolved",
      "source": "<human label>",
      "total_size": <int bytes>,        # sum of unique package sizes
      "package_count": <int>,
      "nodes": [{"id", "name", "version", "size", "self_size", "is_root", "depends_on", "missing"}],
      "edges": [{"source": "<id>", "target": "<id>"}],
      "roots": ["<id>", ...],
      "warnings": ["..."],
    }
"""

from __future__ import annotations

import concurrent.futures
import json
import re
import tomllib
import urllib.request
from importlib import metadata as importlib_metadata
from pathlib import Path
from urllib.parse import urlparse

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

USER_AGENT = "pydep-viz/0.1 (+https://localhost)"
PYPI_JSON = "https://pypi.org/pypi/{name}/json"


# --------------------------------------------------------------------------- #
# Installed-environment analysis
# --------------------------------------------------------------------------- #
def _dist_size(dist: importlib_metadata.Distribution) -> int:
    """Sum the on-disk byte size of every file owned by a distribution."""
    total = 0
    files = dist.files
    if not files:
        return 0
    for f in files:
        try:
            size = f.size  # comes from the RECORD file
            if size is None:
                located = f.locate()
                size = located.stat().st_size if located.exists() else 0
            total += size or 0
        except Exception:
            continue
    return total


def _dist_requirements(dist: importlib_metadata.Distribution) -> list[str]:
    """Names of the distribution's *default* (non-extra) runtime deps."""
    out: list[str] = []
    for req_str in dist.requires or []:
        try:
            req = Requirement(req_str)
        except Exception:
            continue
        # Skip deps gated behind an unmet environment marker (incl. extras,
        # since we evaluate with no extra selected).
        if req.marker is not None and not req.marker.evaluate({"extra": ""}):
            continue
        out.append(canonicalize_name(req.name))
    return out


def analyze_installed(site_packages: str | None = None) -> dict:
    """Analyse an installed environment.

    ``site_packages`` may point at a venv root, its ``site-packages`` dir, or be
    ``None`` to introspect the interpreter running this server.
    """
    warnings: list[str] = []
    search_paths: list[str] | None = None
    label = "current environment"

    if site_packages:
        p = Path(site_packages).expanduser()
        if not p.exists():
            raise FileNotFoundError(f"Path not found: {p}")
        # Accept a venv root and locate its site-packages automatically.
        candidates = list(p.glob("lib/python*/site-packages")) + list(
            p.glob("Lib/site-packages")
        )
        if candidates:
            p = candidates[0]
        search_paths = [str(p)]
        label = str(p)

    if search_paths is None:
        dists = list(importlib_metadata.distributions())
    else:
        dists = list(importlib_metadata.distributions(path=search_paths))

    nodes: dict[str, dict] = {}
    raw_edges: list[tuple[str, str]] = []

    for dist in dists:
        name = dist.metadata["Name"]
        if not name:
            continue
        cid = canonicalize_name(name)
        if cid in nodes:
            continue  # duplicate metadata dir; keep the first
        size = _dist_size(dist)
        deps = _dist_requirements(dist)
        nodes[cid] = {
            "id": cid,
            "name": name,
            "version": dist.version or "",
            "size": size,
            "self_size": size,
            "depends_on": deps,
            "missing": False,
        }
        for dep in deps:
            raw_edges.append((cid, dep))

    return _finalise(nodes, raw_edges, mode="installed", label=label, warnings=warnings)


# --------------------------------------------------------------------------- #
# Requirements / pyproject resolution via PyPI
# --------------------------------------------------------------------------- #
def _rewrite_blob_url(url: str) -> str:
    """Rewrite a code-host *web* URL (an HTML page) to its raw-file equivalent.

    Pasting a GitHub/GitLab/Bitbucket ``…/blob/…`` link is a common mistake: those
    serve an HTML page, not the file. Rewrite to the raw host so we fetch bytes.
    """
    # github.com/<o>/<r>/blob/<rest>  ->  raw.githubusercontent.com/<o>/<r>/<rest>
    m = re.match(r"https?://github\.com/([^/]+)/([^/]+)/blob/(.+)", url)
    if m:
        return f"https://raw.githubusercontent.com/{m.group(1)}/{m.group(2)}/{m.group(3)}"
    # gitlab.com/<o>/<r>/-/blob/<rest>  ->  …/-/raw/<rest>
    m = re.match(r"(https?://gitlab\.com/.+?)/-/blob/(.+)", url)
    if m:
        return f"{m.group(1)}/-/raw/{m.group(2)}"
    # bitbucket.org/<o>/<r>/src/<rest>  ->  …/raw/<rest>
    m = re.match(r"(https?://bitbucket\.org/[^/]+/[^/]+)/src/(.+)", url)
    if m:
        return f"{m.group(1)}/raw/{m.group(2)}"
    return url


def _read_source(path_or_url: str) -> tuple[str, str]:
    """Return ``(text, filename)`` for a local path or http(s) URL."""
    parsed = urlparse(path_or_url)
    if parsed.scheme in ("http", "https"):
        url = _rewrite_blob_url(path_or_url)
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=30) as resp:
            ctype = (resp.headers.get("Content-Type") or "").lower()
            text = resp.read().decode("utf-8", "replace")
        if "text/html" in ctype or text.lstrip()[:1] == "<":
            raise ValueError(
                "That URL returned an HTML page, not a dependency file. "
                "Use the raw file URL (e.g. raw.githubusercontent.com/…)."
            )
        return text, Path(urlparse(url).path).name or "remote-file"
    p = Path(path_or_url).expanduser()
    if p.is_dir():
        # Allow pointing at a project directory.
        for cand in ("pyproject.toml", "requirements.txt"):
            if (p / cand).exists():
                p = p / cand
                break
    if not p.exists():
        raise FileNotFoundError(f"File not found: {p}")
    return p.read_text(encoding="utf-8"), p.name


def _names_from_requirements(text: str) -> list[str]:
    names: list[str] = []
    for line in text.splitlines():
        line = line.split("#", 1)[0].strip()
        if not line or line.startswith("-"):  # skip pip options / -r includes
            continue
        line = line.split(";", 1)[0].strip()  # drop env markers for top level
        try:
            names.append(canonicalize_name(Requirement(line).name))
        except Exception:
            continue
    return names


def _names_from_pyproject(text: str) -> list[str]:
    data = tomllib.loads(text)
    names: list[str] = []

    # PEP 621 [project.dependencies]
    for dep in data.get("project", {}).get("dependencies", []) or []:
        try:
            names.append(canonicalize_name(Requirement(dep).name))
        except Exception:
            continue

    # Poetry [tool.poetry.dependencies]
    poetry = data.get("tool", {}).get("poetry", {}).get("dependencies", {})
    for dep_name in poetry:
        if dep_name.lower() == "python":
            continue
        names.append(canonicalize_name(dep_name))

    return list(dict.fromkeys(names))


def _safe(parser, text):
    try:
        return parser(text)
    except Exception:
        return []


def _top_level_names(path_or_url: str) -> tuple[list[str], str]:
    text, fname = _read_source(path_or_url)
    looks_toml = fname.endswith(".toml") or "[project]" in text or "[tool.poetry]" in text
    if looks_toml:
        names = _safe(_names_from_pyproject, text)
        if not names:  # mis-detected, or dynamic deps — try requirements parsing
            names = _safe(_names_from_requirements, text)
    else:
        names = _safe(_names_from_requirements, text)
        if not names and ("=" in text and "[" in text):  # maybe TOML after all
            names = _safe(_names_from_pyproject, text)
    return list(dict.fromkeys(names)), fname


_PYPI_CACHE: dict[str, dict | None] = {}


def _fetch_pypi(name: str) -> dict | None:
    if name in _PYPI_CACHE:
        return _PYPI_CACHE[name]
    url = PYPI_JSON.format(name=name)
    try:
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except Exception:
        data = None
    _PYPI_CACHE[name] = data
    return data


def _wheel_size(data: dict) -> int:
    """Best-effort download size of the latest release (prefer a wheel)."""
    urls = data.get("urls") or []
    wheels = [u for u in urls if u.get("packagetype") == "bdist_wheel"]
    chosen = wheels or urls
    if not chosen:
        return 0
    # Prefer a pure-py3 wheel when present; else the largest artifact.
    for u in chosen:
        if "py3-none-any" in (u.get("filename") or ""):
            return u.get("size") or 0
    return max((u.get("size") or 0) for u in chosen)


def _deps_from_pypi(data: dict) -> list[str]:
    out: list[str] = []
    for req_str in data.get("info", {}).get("requires_dist") or []:
        try:
            req = Requirement(req_str)
        except Exception:
            continue
        if req.marker is not None and not req.marker.evaluate({"extra": ""}):
            continue
        out.append(canonicalize_name(req.name))
    return out


def analyze_requirements(path_or_url: str, max_packages: int = 800) -> dict:
    """Resolve a requirements/pyproject file's dependency graph from PyPI."""
    warnings: list[str] = []
    roots, label = _top_level_names(path_or_url)
    if not roots:
        raise ValueError("No dependencies found in the provided file.")

    nodes: dict[str, dict] = {}
    raw_edges: list[tuple[str, str]] = []
    seen: set[str] = set()
    frontier = list(dict.fromkeys(roots))

    with concurrent.futures.ThreadPoolExecutor(max_workers=16) as pool:
        while frontier:
            batch = [n for n in frontier if n not in seen][:max_packages]
            for n in batch:
                seen.add(n)
            results = dict(zip(batch, pool.map(_fetch_pypi, batch)))
            next_frontier: list[str] = []
            for name, data in results.items():
                if data is None:
                    nodes[name] = {
                        "id": name, "name": name, "version": "?",
                        "size": 0, "self_size": 0, "depends_on": [],
                        "missing": True,
                    }
                    warnings.append(f"Could not resolve '{name}' on PyPI.")
                    continue
                version = data.get("info", {}).get("version", "")
                size = _wheel_size(data)
                deps = _deps_from_pypi(data)
                nodes[name] = {
                    "id": name, "name": data["info"].get("name", name),
                    "version": version, "size": size, "self_size": size,
                    "depends_on": deps, "missing": False,
                }
                for dep in deps:
                    raw_edges.append((name, dep))
                    if dep not in seen:
                        next_frontier.append(dep)
            frontier = list(dict.fromkeys(next_frontier))
            if len(seen) >= max_packages:
                warnings.append(f"Stopped at {max_packages} packages (graph cap).")
                break

    result = _finalise(nodes, raw_edges, mode="resolved", label=label, warnings=warnings)
    result["roots"] = [r for r in roots if r in nodes]
    return result


# --------------------------------------------------------------------------- #
# Shared finalisation
# --------------------------------------------------------------------------- #
def _finalise(nodes, raw_edges, *, mode, label, warnings) -> dict:
    # Only keep edges whose target is a known node.
    edges = []
    indegree: dict[str, int] = {nid: 0 for nid in nodes}
    seen_edge: set[tuple[str, str]] = set()
    for src, tgt in raw_edges:
        if tgt not in nodes or src == tgt:
            continue
        key = (src, tgt)
        if key in seen_edge:
            continue
        seen_edge.add(key)
        edges.append({"source": src, "target": tgt})
        indegree[tgt] = indegree.get(tgt, 0) + 1

    roots = sorted(nid for nid in nodes if indegree.get(nid, 0) == 0)
    for nid in nodes:
        nodes[nid]["is_root"] = indegree.get(nid, 0) == 0

    total = sum(n["self_size"] for n in nodes.values())
    return {
        "mode": mode,
        "source": label,
        "total_size": total,
        "package_count": len(nodes),
        "nodes": sorted(nodes.values(), key=lambda n: -n["size"]),
        "edges": edges,
        "roots": roots,
        "warnings": list(dict.fromkeys(warnings)),
    }
