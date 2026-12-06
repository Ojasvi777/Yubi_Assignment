"""FastAPI server serving simulation results and the built React dashboard."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles


def create_app(
    results_dir: Path | str = Path("results"),
    static_dir: Path | str | None = None,
) -> FastAPI:
    app = FastAPI(title="Autonomous Portfolio Management Dashboard", version="0.1.0")
    res_path = Path(results_dir)

    resolved_static: Path | None = None
    if static_dir is not None:
        resolved_static = Path(static_dir)
    else:
        env_static = os.environ.get("PORTFOLIO_STATIC_DIR")
        candidates = [
            Path(env_static) if env_static else None,
            Path("/app/static"),
            Path(__file__).resolve().parents[2] / "frontend" / "dist",
        ]
        for candidate in candidates:
            if candidate is not None and candidate.exists():
                resolved_static = candidate
                break

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "results_dir": str(res_path),
            "static_mounted": resolved_static is not None and resolved_static.exists(),
        }

    @app.get("/api/summary")
    def get_summary() -> dict[str, Any]:
        summary_file = res_path / "summary.json"
        if not summary_file.exists():
            raise HTTPException(status_code=404, detail="summary.json not found")
        return json.loads(summary_file.read_text(encoding="utf-8"))

    if resolved_static is not None and resolved_static.exists():
        assets_dir = resolved_static / "assets"
        if assets_dir.exists():
            app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

        @app.get("/{full_path:path}")
        def serve_spa(full_path: str) -> FileResponse:
            target = resolved_static / full_path
            if full_path and target.exists() and target.is_file():
                return FileResponse(target)
            return FileResponse(resolved_static / "index.html")

    return app
