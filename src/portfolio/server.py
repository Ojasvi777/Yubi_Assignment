"""FastAPI server serving Verity dashboard static files and simulation results API."""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, List

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from portfolio.audit import AuditLog
from portfolio.config import load_config
from portfolio.verify import independent_audit_file


def _read_json(path: Path, label: str) -> Any:
    if not path.exists():
        raise HTTPException(status_code=404, detail=f"{label} not found")
    return json.loads(path.read_text(encoding="utf-8"))


def _read_jsonl(path: Path, label: str) -> List[dict[str, Any]]:
    if not path.exists():
        raise HTTPException(status_code=404, detail=f"{label} not found")
    rows: List[dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as fh:
        for line in fh:
            s = line.strip()
            if s:
                rows.append(json.loads(s))
    return rows


def create_app(
    results_dir: Path | str = Path("results"),
    static_dir: Path | str | None = None,
) -> FastAPI:
    app = FastAPI(title="Verity — Autonomous Portfolio Management", version="1.0.0")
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
            "app": "Verity",
            "results_dir": str(res_path),
            "static_mounted": resolved_static is not None and resolved_static.exists(),
        }

    @app.get("/api/summary")
    def get_summary() -> dict[str, Any]:
        summary_file = res_path / "summary.json"
        data = _read_json(summary_file, "summary.json")
        if "generated_at" not in data:
            mtime = summary_file.stat().st_mtime
            data["generated_at"] = datetime.fromtimestamp(mtime, tz=timezone.utc).strftime(
                "%Y-%m-%d %H:%M UTC"
            )
        return data

    @app.get("/api/equity")
    def get_equity() -> list[dict[str, Any]]:
        return _read_json(res_path / "equity.json", "equity.json")

    @app.get("/api/clients")
    def get_clients() -> dict[str, Any]:
        return _read_json(res_path / "clients.json", "clients.json")

    @app.get("/api/clients/{client_id}")
    def get_client_detail(client_id: str) -> dict[str, Any]:
        payload = _read_json(res_path / "clients.json", "clients.json")
        client = next((c for c in payload.get("clients", []) if c["client_id"] == client_id), None)
        if client is None:
            raise HTTPException(status_code=404, detail=f"Client {client_id} not found")
        detail = payload.get("details", {}).get(client_id, {})
        decisions_path = res_path / "decisions.jsonl"
        client_decisions: List[dict[str, Any]] = []
        if decisions_path.exists():
            for row in _read_jsonl(decisions_path, "decisions.jsonl"):
                if row.get("client_id") == client_id:
                    client_decisions.append(row)
        return {
            "client": client,
            "detail": detail,
            "decisions": client_decisions,
        }

    @app.get("/api/decisions")
    def get_decisions(
        client_id: str | None = None,
        reason_code: str | None = None,
        status: str | None = None,
        proposer: str | None = None,
        day_min: int | None = None,
        day_max: int | None = None,
        page: int = Query(default=1, ge=1),
        page_size: int = Query(default=25, ge=1, le=200),
    ) -> dict[str, Any]:
        rows = _read_jsonl(res_path / "decisions.jsonl", "decisions.jsonl")
        filtered = []
        for r in rows:
            if client_id and r.get("client_id") != client_id:
                continue
            if reason_code and r.get("reason_code") != reason_code:
                continue
            if status and r.get("status") != status:
                continue
            if proposer and r.get("proposer") != proposer:
                continue
            if day_min is not None and r.get("day", 0) < day_min:
                continue
            if day_max is not None and r.get("day", 0) > day_max:
                continue
            filtered.append(r)

        approved = sum(1 for r in filtered if r.get("status") == "APPROVE")
        rejected = len(filtered) - approved
        start = (page - 1) * page_size
        end = start + page_size
        return {
            "total": len(filtered),
            "approved": approved,
            "rejected": rejected,
            "page": page,
            "page_size": page_size,
            "items": filtered[start:end],
        }

    @app.get("/api/audit")
    def get_audit(
        page: int = Query(default=1, ge=1),
        page_size: int = Query(default=25, ge=1, le=200),
    ) -> dict[str, Any]:
        rows = _read_jsonl(res_path / "audit.jsonl", "audit.jsonl")
        start = (page - 1) * page_size
        end = start + page_size
        return {
            "total": len(rows),
            "page": page,
            "page_size": page_size,
            "items": rows[start:end],
        }

    @app.get("/api/audit/verify")
    def verify_audit() -> dict[str, Any]:
        audit_path = res_path / "audit.jsonl"
        if not audit_path.exists():
            raise HTTPException(status_code=404, detail="audit.jsonl not found")
        entries = AuditLog.from_jsonl(audit_path)
        valid, err = AuditLog().verify_chain(entries)
        cfg_file = res_path / "config.json"
        cfg = load_config(cfg_file) if cfg_file.exists() else load_config()
        ind = independent_audit_file(audit_path, cfg)
        head = entries[-1].entry_hash if entries else ""
        return {
            "valid": valid and ind.chain_valid,
            "error": err or ind.chain_error,
            "entry_count": len(entries),
            "head_hash": head,
            "independent_valid": ind.chain_valid
            and ind.hard_breaches == 0
            and ind.unsuitable_trades == 0
            and ind.unapproved_executions == 0
            and ind.negative_states == 0
            and ind.duplicate_executions == 0,
            "hard_breaches": ind.hard_breaches,
            "unsuitable_trades": ind.unsuitable_trades,
        }

    @app.get("/api/config")
    def get_config() -> dict[str, Any]:
        cfg_path = res_path / "config.json"
        if cfg_path.exists():
            return _read_json(cfg_path, "config.json")
        from portfolio.config import load_config

        return json.loads(load_config().model_dump_json())

    if resolved_static is not None and resolved_static.exists():
        assets_dir = resolved_static / "assets"
        if assets_dir.exists():
            app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

        @app.get("/{full_path:path}")
        def serve_spa(full_path: str) -> FileResponse:
            if full_path == "api" or full_path.startswith("api/"):
                raise HTTPException(status_code=404, detail="API endpoint not found")
            static_root = resolved_static.resolve()
            target = (static_root / full_path).resolve()
            if full_path and target.is_relative_to(static_root) and target.exists() and target.is_file():
                return FileResponse(target)
            return FileResponse(static_root / "index.html")

    return app
