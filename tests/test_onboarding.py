"""Tests for Step 2: Onboarding exemption from TURNOVER only and separate reporting."""

from __future__ import annotations

from portfolio.compliance import evaluate_order
from portfolio.config import load_config
from portfolio.market import build_universe
from portfolio.models import Client, DecisionStatus, KYCStatus, Order, OrderSide, ReasonCode
from portfolio.simulator import run_simulation


def test_onboarding_exempt_from_turnover_only() -> None:
    cfg = load_config()
    insts = {i.ticker: i for i in build_universe(20, seed=42)}
    prices = {t: inst.initial_price_cents for t, inst in insts.items()}

    client = Client(
        client_id="ONB1",
        risk_tolerance=2,
        horizon_years=10,
        kyc_status=KYCStatus.VALID,
        kyc_expiry_day=500,
        restrictions=["BND_HY_CORP"],
        cash_cents=10_000_000,
    )

    # Order exceeding 25% turnover (e.g. 15% + 15% = 30%): allowed when origin="onboarding"
    # as long as single-name, asset-class, cash-buffer, ADV, suitability, and KYC pass.
    ord_ok = Order(
        order_id="onb-ok",
        client_id="ONB1",
        ticker="BND_TREAS_S",
        side=OrderSide.BUY,
        qty=150,  # $15k = 15%
        origin="onboarding",
    )
    d_ok = evaluate_order(
        ord_ok, client, insts, prices, cfg, current_day=0, daily_turnover_cents=2_000_000
    )
    assert d_ok.status == DecisionStatus.APPROVE

    # Same order without onboarding hits TURNOVER_LIMIT_BREACH
    ord_norm = ord_ok.model_copy(update={"order_id": "norm-1", "origin": "strategist"})
    d_norm = evaluate_order(
        ord_norm, client, insts, prices, cfg, current_day=0, daily_turnover_cents=2_000_000
    )
    assert d_norm.reason_code == ReasonCode.TURNOVER_LIMIT_BREACH

    # Onboarding MUST still reject unsuitable, restricted, concentration, ADV, and KYC violations
    d_unsuit = evaluate_order(
        Order(order_id="onb-u", client_id="ONB1", ticker="EQ_CLEAN_EN", side=OrderSide.BUY, qty=10, origin="onboarding"),
        client, insts, prices, cfg, current_day=0,
    )
    assert d_unsuit.reason_code == ReasonCode.UNSUITABLE_RISK

    d_restr = evaluate_order(
        Order(order_id="onb-r", client_id="ONB1", ticker="EQ_SPEC_AI", side=OrderSide.BUY, qty=10, origin="onboarding"),
        client, insts, prices, cfg, current_day=0,
    )
    assert d_restr.reason_code == ReasonCode.RESTRICTED_INSTRUMENT

    d_conc = evaluate_order(
        Order(order_id="onb-c", client_id="ONB1", ticker="BND_TREAS_S", side=OrderSide.BUY, qty=250, origin="onboarding"),
        client, insts, prices, cfg, current_day=0,
    )
    assert d_conc.reason_code == ReasonCode.SINGLE_NAME_CAP_BREACH


def test_day0_onboarding_excluded_from_annualized_turnover() -> None:
    cfg = load_config()
    cfg.chaos.enabled = False
    out = run_simulation(seed=42, n_clients=10, days=20, config=cfg)

    day0_turnover_rejs = [
        d for d in out.decisions if d.day == 0 and d.reason_code == ReasonCode.TURNOVER_LIMIT_BREACH
    ]
    assert day0_turnover_rejs == []
    assert out.summary.onboarding_turnover_pct > 50.0

    # Verify onboarding trades are excluded from annualized turnover by comparing against days=1 (Day 0 only)
    out_day0_only = run_simulation(seed=42, n_clients=10, days=1, config=cfg)
    assert out_day0_only.summary.onboarding_turnover_pct > 50.0
    assert out_day0_only.summary.aggregate_annualized_turnover == 0.0
