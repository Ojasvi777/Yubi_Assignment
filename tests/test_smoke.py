"""Phase 1 smoke tests for config loading, CLI stub, and FastAPI app."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from portfolio.config import load_config
from portfolio.run import main, should_start_server
from portfolio.server import create_app


def test_load_default_config() -> None:
    cfg = load_config()
    assert cfg.simulation.default_clients == 50
    assert cfg.simulation.default_days == 504
    assert cfg.compliance.single_name_soft_cap <= cfg.compliance.single_name_hard_cap


def test_cli_stub_writes_summary(tmp_path: Path) -> None:
    out_dir = tmp_path / "results"
    code = main(["--seed", "7", "--clients", "10", "--days", "20", "--output-dir", str(out_dir), "--no-serve"])
    assert code == 0
    assert (out_dir / "summary.json").exists()


def test_should_start_server_respects_ci_and_serve(monkeypatch) -> None:
    monkeypatch.setenv("CI", "true")
    assert should_start_server(True) is False
    monkeypatch.delenv("CI", raising=False)
    monkeypatch.setenv("SERVE", "0")
    assert should_start_server(True) is False
    monkeypatch.setenv("SERVE", "1")
    assert should_start_server(None) is True


def test_fastapi_health_and_summary(tmp_path: Path) -> None:
    out_dir = tmp_path / "results"
    main(["--clients", "5", "--days", "15", "--no-serve", "--output-dir", str(out_dir)])
    app = create_app(results_dir=out_dir)
    client = TestClient(app)
    health_resp = client.get("/api/health")
    assert health_resp.status_code == 200
    assert health_resp.json()["status"] == "ok"
    summary_resp = client.get("/api/summary")
    assert summary_resp.status_code == 200
    assert summary_resp.json()["hard_limit_breaches"] == 0
