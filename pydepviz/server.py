"""FastAPI app serving the dependency-visualiser UI and analysis API."""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import analyzer

STATIC_DIR = Path(__file__).parent / "static"

app = FastAPI(title="pydep-viz", docs_url="/api/docs")


@app.get("/api/analyze")
def analyze(
    source: str = Query("installed", pattern="^(installed|path|requirements)$"),
    value: str = Query("", description="venv path, or path/URL to a deps file"),
):
    try:
        if source == "installed":
            return analyzer.analyze_installed(value or None)
        if source == "path":
            if not value:
                raise ValueError("A site-packages / venv path is required.")
            return analyzer.analyze_installed(value)
        if source == "requirements":
            if not value:
                raise ValueError("A path or URL to a deps file is required.")
            return analyzer.analyze_requirements(value)
    except (ValueError, FileNotFoundError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:  # pragma: no cover - defensive
        raise HTTPException(status_code=500, detail=f"{type(exc).__name__}: {exc}")


@app.get("/")
def index():
    return FileResponse(STATIC_DIR / "index.html")


app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
