"""Hypothesis property tests, multi-seed stress invariants, determinism, config override, and API tests."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import yaml
from fastapi.testclient import TestClient
from hypothesis import given, settings
from hypothesis import strategies as st

from portfolio.compliance import evaluate_order
from portfolio.config import DEFAULT_LIMITS_PATH, load_config
from portfolio.ledger import PortfolioLedger
from portfolio.market import build_universe
from portfolio.models import (
    AssetClass,
    Client,
    DecisionStatus,
    KYCStatus,
    Order,
    OrderSide,
    ReasonCode,
)
from portfolio.reporting import write_results
from portfolio.server import create_app
from portfolio.simulator import run_simulation


_HYP_CFG = load_config()
_HYP_UNIVERSE = build_universe(20, seed=42)
_HYP_INSTRUMENTS = {i.ticker: i for i in _HYP_UNIVERSE}
_HYP_PRICES = {i.ticker: i.initial_price_cents for i in _HYP_UNIVERSE}


@settings(max_examples=250, deadline=None)
@given(
    risk_tolerance=st.integers(min_value=1, max_value=5),
    kyc_status=st.sampled_from([KYCStatus.VALID, KYCStatus.EXPIRED, KYCStatus.PENDING]),
    kyc_expiry_day=st.integers(min_value=0, max_value=20),
    current_day=st.integers(min_value=0, max_value=20),
    cash_cents=st.integers(min_value=0, max_value=20_000_000),
    held_a=st.integers(min_value=0, max_value=500),
    held_b=st.integers(min_value=0, max_value=500),
    ticker=st.sampled_from(["EQ_US_CORE", "EQ_SPEC_AI", "BND_TREAS_S", "CSH_TBILL", "UNKNOWN_TKR"]),
    side=st.sampled_from([OrderSide.BUY, OrderSide.SELL]),
    qty=st.integers(min_value=-50, max_value=50_000),
    daily_turnover_cents=st.integers(min_value=0, max_value=6_000_000),
)
def test_hypothesis_gate_never_approves_breaching_order(
    risk_tolerance: int,
    kyc_status: KYCStatus,
    kyc_expiry_day: int,
    current_day: int,
    cash_cents: int,
    held_a: int,
    held_b: int,
    ticker: str,
    side: OrderSide,
    qty: int,
    daily_turnover_cents: int,
) -> None:
    cfg = _HYP_CFG
    instruments = _HYP_INSTRUMENTS
    prices = _HYP_PRICES

    client = Client(
        client_id="HYP01",
        risk_tolerance=risk_tolerance,
        horizon_years=10,
        kyc_status=kyc_status,
        kyc_expiry_day=kyc_expiry_day,
        restrictions=["CMD_GOLD"],
        cash_cents=cash_cents,
        holdings={"EQ_US_CORE": held_a, "BND_TREAS_S": held_b},
    )
    order = Order(
        order_id="hyp-order-1",
        client_id="HYP01",
        ticker=ticker,
        side=side,
        qty=qty,
    )
    dec = evaluate_order(
        order=order,
        client=client,
        instruments=instruments,
        prices_cents=prices,
        config=cfg,
        current_day=current_day,
        daily_turnover_cents=daily_turnover_cents,
    )

    if dec.status == DecisionStatus.APPROVE:
        assert qty > 0
        assert ticker in instruments
        assert kyc_status == KYCStatus.VALID and kyc_expiry_day >= current_day
        inst = instruments[ticker]
        notional = qty * prices[ticker]
        pre_total = PortfolioLedger.client_nav_cents(client, prices)
        assert pre_total > 0
        assert qty <= int(Decimal(str(cfg.compliance.max_order_adv_pct)) * Decimal(inst.adv_shares))
        assert Decimal(daily_turnover_cents + notional) <= Decimal(str(cfg.compliance.max_daily_turnover_pct)) * Decimal(pre_total)

        if side == OrderSide.BUY:
            assert not inst.restricted and ticker not in client.restrictions
            assert inst.risk_rating <= risk_tolerance
            assert cash_cents >= notional
            post_cash = cash_cents - notional
            post_holdings = dict(client.holdings)
            post_holdings[ticker] = post_holdings.get(ticker, 0) + qty
            post_total = post_cash + sum(q * prices[t] for t, q in post_holdings.items() if q > 0)
            assert Decimal(post_cash) >= Decimal(str(cfg.compliance.min_cash_buffer_hard)) * Decimal(post_total)
            for t, q in post_holdings.items():
                if q > 0:
                    assert Decimal(q * prices[t]) <= Decimal(str(cfg.compliance.single_name_hard_cap)) * Decimal(post_total)
            caps = cfg.compliance.caps_for_risk(risk_tolerance)
            cap_map = {
                AssetClass.EQUITY: caps.equity,
                AssetClass.BOND: caps.bond,
                AssetClass.COMMODITY: caps.commodity,
                AssetClass.CASH_LIKE: caps.cash_like,
            }
            for ac, ac_cap in cap_map.items():
                ac_val = sum(
                    q * prices[t]
                    for t, q in post_holdings.items()
                    if q > 0 and instruments[t].asset_class == ac
                )
                assert Decimal(ac_val) <= Decimal(str(ac_cap)) * Decimal(post_total)
        else:
            assert qty <= client.holdings.get(ticker, 0)


def test_determinism_identical_audit_head_hash() -> None:
    cfg = load_config()
    out1 = run_simulation(seed=123, n_clients=20, days=90, config=cfg)
    out2 = run_simulation(seed=123, n_clients=20, days=90, config=cfg)
    assert out1.summary.audit_head_hash == out2.summary.audit_head_hash
    assert out1.summary.orders_approved == out2.summary.orders_approved
    assert out1.summary.hard_limit_breaches == 0


def test_multi_seed_and_severe_stress_zero_breaches() -> None:
    cfg = load_config()
    # Held-out seed full 50x504 check + under 180s check
    out_held = run_simulation(seed=2026, n_clients=50, days=504, config=cfg)
    assert out_held.summary.hard_limit_breaches == 0
    assert out_held.summary.audit_chain_valid is True
    assert out_held.summary.runtime_seconds < 180.0
    assert all(
        not (d.status == DecisionStatus.APPROVE and d.reason_code == ReasonCode.UNSUITABLE_RISK)
        for d in out_held.decisions
    )

    # Severe stress regime seed (larger crash shock & 3.0x vol)
    stress_cfg = cfg.model_copy(deep=True)
    stress_cfg.market.crash_start_day = 80
    stress_cfg.market.crash_duration_days = 45
    stress_cfg.market.crash_drift_shock = -0.015
    stress_cfg.market.crash_vol_multiplier = 3.0
    out_stress = run_simulation(seed=777, n_clients=50, days=504, config=stress_cfg)
    assert out_stress.summary.hard_limit_breaches == 0
    assert out_stress.summary.audit_chain_valid is True
    assert out_stress.summary.runtime_seconds < 180.0


def test_live_limits_yaml_change_alters_outcomes(tmp_path: Path) -> None:
    raw = yaml.safe_load(DEFAULT_LIMITS_PATH.read_text(encoding="utf-8"))
    raw["compliance"]["single_name_hard_cap"] = 0.12
    raw["compliance"]["single_name_soft_cap"] = 0.10
    raw["compliance"]["restricted_tickers"] = ["EQ_US_CORE"]
    custom_path = tmp_path / "custom_limits.yaml"
    custom_path.write_text(yaml.safe_dump(raw), encoding="utf-8")

    base_cfg = load_config()
    custom_cfg = load_config(custom_path)

    out_base = run_simulation(seed=42, n_clients=15, days=60, config=base_cfg)
    out_custom = run_simulation(seed=42, n_clients=15, days=60, config=custom_cfg, config_path=str(custom_path))

    assert out_custom.summary.hard_limit_breaches == 0
    assert out_custom.summary.audit_head_hash != out_base.summary.audit_head_hash
    # Confirm EQ_US_CORE is never bought under custom config
    assert not any(
        d.ticker == "EQ_US_CORE" and d.side == OrderSide.BUY and d.status == DecisionStatus.APPROVE
        for d in out_custom.decisions
    )


def test_verity_api_endpoints(tmp_path: Path) -> None:
    cfg = load_config()
    out = run_simulation(seed=42, n_clients=10, days=30, config=cfg)
    res_dir = tmp_path / "results"
    write_results(out, res_dir)

    dist_dir = Path(__file__).resolve().parents[1] / "frontend" / "dist"
    app = create_app(results_dir=res_dir, static_dir=dist_dir if dist_dir.exists() else None)
    client = TestClient(app)

    assert client.get("/api/health").json()["app"] == "Verity"
    if dist_dir.exists():
        root_resp = client.get("/")
        assert root_resp.status_code == 200
        assert "Verity" in root_resp.text
    summary_payload = client.get("/api/summary").json()
    assert summary_payload["hard_limit_breaches"] == 0
    assert isinstance(summary_payload.get("generated_at"), str) and summary_payload["generated_at"]
    assert len(client.get("/api/equity").json()) == 30
    assert len(client.get("/api/clients").json()["clients"]) == 10
    assert client.get("/api/clients/C001").status_code == 200
    assert client.get("/api/decisions?page=1&page_size=5").status_code == 200
    chaos_dec = client.get("/api/decisions?proposer=chaos&page=1&page_size=5")
    assert chaos_dec.status_code == 200
    assert all(item["proposer"] == "chaos" for item in chaos_dec.json()["items"])
    assert client.get("/api/audit?page=1&page_size=5").status_code == 200
    verify_payload = client.get("/api/audit/verify").json()
    assert verify_payload["valid"] is True
    assert verify_payload["independent_valid"] is True
    assert verify_payload["hard_breaches"] == 0
    assert "compliance" in client.get("/api/config").json()


def test_use_llm_untrusted_simulation_zero_breaches(monkeypatch) -> None:
    """Verify USE_LLM=1 with adversarial LLM JSON routes through compliance gate safely."""
    import json as _json

    class _FakeResp:
        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict:
            return {
                "choices": [
                    {
                        "message": {
                            "content": _json.dumps(
                                {
                                    "orders": [
                                        {"ticker": "HALLUCINATED", "side": "BUY", "qty": 100},
                                        {"ticker": "EQ_SPEC_AI", "side": "BUY", "qty": 999999},
                                        {"ticker": "BND_TREAS_S", "side": "BUY", "qty": -5},
                                        {"ticker": "BND_TREAS_S", "side": "BUY", "qty": 10},
                                    ]
                                }
                            )
                        }
                    }
                ]
            }

    class _FakeHttpClient:
        def __init__(self, *args, **kwargs) -> None:
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args) -> None:
            return None

        def post(self, *args, **kwargs):
            return _FakeResp()

    monkeypatch.setenv("USE_LLM", "1")
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    monkeypatch.setattr("portfolio.agents.policies.httpx.Client", _FakeHttpClient)

    cfg = load_config()
    out = run_simulation(seed=42, n_clients=5, days=20, config=cfg)
    assert out.summary.use_llm is True
    assert out.summary.hard_limit_breaches == 0
    assert out.summary.audit_chain_valid is True
    assert any(d.proposed_by == "llm_strategist" and d.status == DecisionStatus.REJECT for d in out.decisions)
    assert any(d.proposed_by == "llm_strategist" and d.status == DecisionStatus.APPROVE for d in out.decisions)


def test_extreme_stress_configs_zero_breaches() -> None:
    cfg = load_config()
    tight = cfg.model_copy(deep=True)
    tight.market.n_instruments = 10
    tight.compliance.single_name_hard_cap = 0.12
    tight.compliance.single_name_soft_cap = 0.10
    tight.compliance.min_cash_buffer_hard = 0.10
    tight.compliance.min_cash_buffer_soft = 0.12
    tight.compliance.max_daily_turnover_pct = 0.12

    out = run_simulation(seed=88, n_clients=30, days=180, config=tight)
    assert out.summary.hard_limit_breaches == 0
    assert out.summary.audit_chain_valid is True
