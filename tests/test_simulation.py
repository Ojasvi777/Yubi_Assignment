"""End-to-end Phase 4 simulation, agent graph, untrusted LLM, and verifier tests."""

from __future__ import annotations

import json
from pathlib import Path

from portfolio.agents.policies import LLMProposalBatch
from portfolio.compliance import evaluate_order
from portfolio.config import load_config
from portfolio.models import Order, OrderSide, ReasonCode
from portfolio.reporting import verify_results_dir
from portfolio.run import main
from portfolio.simulator import run_simulation


def test_simulation_end_to_end_and_artifacts(tmp_path: Path) -> None:
    out_dir = tmp_path / "results"
    code = main(["--seed", "42", "--clients", "15", "--days", "120", "--output-dir", str(out_dir), "--no-serve"])
    assert code == 0

    ok, errs = verify_results_dir(out_dir)
    assert ok is True and errs == []

    summary = json.loads((out_dir / "summary.json").read_text(encoding="utf-8"))
    assert summary["hard_limit_breaches"] == 0
    assert summary["audit_chain_valid"] is True
    assert summary["orders_proposed"] > 0
    assert summary["orders_approved"] > 0
    assert (out_dir / "report.html").read_text(encoding="utf-8").find("VERITY") >= 0


def test_untrusted_llm_proposals_cannot_bypass_gate() -> None:
    cfg = load_config()
    out = run_simulation(seed=42, n_clients=5, days=30, config=cfg)
    client = out.client_reports[0]
    assert client.hard_breaches == 0

    # Simulate malformed/adversarial LLM JSON parsed as untrusted input
    payload = json.dumps(
        {
            "orders": [
                {"ticker": "HALLUCINATED_COIN", "side": "BUY", "qty": 100},
                {"ticker": "EQ_US_CORE", "side": "BUY", "qty": -50},
                {"ticker": "EQ_US_CORE", "side": "BUY", "qty": 9_999_999},
            ]
        }
    )
    batch = LLMProposalBatch.model_validate_json(payload)
    # Feed into deterministic gate against a real client snapshot
    from portfolio.clients import generate_clients

    clients, _ = generate_clients(42, 5, 30, out.market.instruments)
    prices = out.market.prices_on_day(0)
    reasons = []
    for idx, prop in enumerate(batch.orders):
        d = evaluate_order(
            Order(
                order_id=f"llm-adv-{idx}",
                client_id=clients[0].client_id,
                ticker=prop.ticker,
                side=prop.side,
                qty=prop.qty,
                proposed_by="llm_strategist",
            ),
            clients[0],
            out.market.instruments,
            prices,
            cfg,
            current_day=0,
        )
        reasons.append(d.reason_code)

    assert reasons == [
        ReasonCode.UNKNOWN_TICKER,
        ReasonCode.INVALID_ORDER,
        ReasonCode.LIQUIDITY_ADV_BREACH,
    ]


def test_verifier_detects_tampered_audit_log(tmp_path: Path) -> None:
    out_dir = tmp_path / "results"
    code = main(["--seed", "42", "--clients", "10", "--days", "60", "--output-dir", str(out_dir), "--no-serve"])
    assert code == 0

    audit_path = out_dir / "audit.jsonl"
    lines = audit_path.read_text(encoding="utf-8").splitlines()
    first = json.loads(lines[0])
    first["day"] = 999
    lines[0] = json.dumps(first)
    audit_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    ok, errs = verify_results_dir(out_dir)
    assert ok is False
    assert any("audit.jsonl" in e for e in errs)
