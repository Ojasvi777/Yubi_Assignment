"""Tests for mid-simulation profile-event remediation and independent replay agreement."""

from __future__ import annotations

from pathlib import Path

from portfolio.agents.policies import build_mandatory_remediation_orders
from portfolio.compliance import check_portfolio_hard_limits, evaluate_order
from portfolio.config import load_config
from portfolio.ledger import PortfolioLedger
from portfolio.market import build_universe
from portfolio.models import (
    Client,
    DecisionStatus,
    KYCStatus,
    OrderSide,
    ProfileEvent,
)
from portfolio.reporting import verify_results_dir, write_results
from portfolio.simulator import run_simulation
from portfolio.verify import independent_audit_file


def test_mid_run_downgrade_and_restriction_trigger_remediation(tmp_path: Path) -> None:
    cfg = load_config()
    # Disable chaos so remediation attribution and SELL assertions are unambiguous
    cfg.chaos.enabled = False

    # Inspect holdings on day 10 for a 5-client run to pick real held tickers
    probe = run_simulation(seed=42, n_clients=5, days=12, config=cfg)

    downgrade_cid: str | None = None
    downgrade_new_risk: int | None = None
    unsuitable_ticker: str | None = None
    restrict_cid: str | None = None
    restricted_ticker: str | None = None

    for rep in probe.client_reports:
        if rep.risk_tolerance >= 2 and downgrade_cid is None:
            for tkr, qty in sorted(rep.holdings.items()):
                if qty > 0 and probe.market.instruments[tkr].risk_rating == rep.risk_tolerance:
                    downgrade_cid = rep.client_id
                    downgrade_new_risk = rep.risk_tolerance - 1
                    unsuitable_ticker = tkr
                    break
        if rep.client_id != downgrade_cid and restrict_cid is None:
            for tkr, qty in sorted(rep.holdings.items()):
                if qty > 0:
                    restrict_cid = rep.client_id
                    restricted_ticker = tkr
                    break

    assert downgrade_cid is not None and downgrade_new_risk is not None and unsuitable_ticker is not None
    assert restrict_cid is not None and restricted_ticker is not None

    extra_events = {
        12: [
            ProfileEvent(
                day=12,
                client_id=downgrade_cid,
                event_type="RISK_TOLERANCE_CHANGE",
                value=downgrade_new_risk,
            ),
            ProfileEvent(
                day=12,
                client_id=restrict_cid,
                event_type="ADD_RESTRICTION",
                value=restricted_ticker,
            ),
        ]
    }

    out = run_simulation(
        seed=42,
        n_clients=5,
        days=25,
        config=cfg,
        extra_events=extra_events,
    )

    assert out.summary.remediation_orders > 0
    assert out.summary.hard_limit_breaches == 0

    # Approved SELLs must exist for both the restricted ticker and the newly unsuitable ticker
    approved_sells = [
        d
        for d in out.decisions
        if d.side == OrderSide.SELL and d.status == DecisionStatus.APPROVE
    ]
    assert any(
        d.client_id == restrict_cid and d.ticker == restricted_ticker and d.proposer == "risk_remediation"
        for d in approved_sells
    )
    assert any(
        d.client_id == downgrade_cid and d.ticker == unsuitable_ticker and d.proposer == "risk_remediation"
        for d in approved_sells
    )

    out_dir = tmp_path / "results"
    write_results(out, out_dir)
    ok, errs = verify_results_dir(out_dir)
    assert ok is True, errs

    ind = independent_audit_file(out_dir / "audit.jsonl", cfg)
    assert ind.chain_valid is True
    assert ind.hard_breaches == 0
    assert ind.hard_breaches == out.summary.hard_limit_breaches
    assert ind.unsuitable_trades == 0


def test_mandatory_end_of_day_remediation_clears_hard_breach() -> None:
    cfg = load_config()
    universe = build_universe(20, seed=42)
    instruments = {i.ticker: i for i in universe}
    prices = {i.ticker: i.initial_price_cents for i in universe}

    # Client downgraded to risk_tolerance=1 while holding high-risk & restricted positions
    client = Client(
        client_id="REM01",
        risk_tolerance=1,
        horizon_years=10,
        kyc_status=KYCStatus.VALID,
        kyc_expiry_day=100,
        restrictions=["EQ_US_CORE"],
        cash_cents=10_000_000,
        holdings={"EQ_SPEC_AI": 50, "EQ_US_CORE": 50},
    )
    assert check_portfolio_hard_limits(client, instruments, prices, cfg, current_day=10)

    ledger = PortfolioLedger([client])
    rem_orders = build_mandatory_remediation_orders(
        ledger.get_client("REM01"), instruments, prices, cfg, day=10
    )
    assert len(rem_orders) >= 2
    assert all(o.side == OrderSide.SELL and o.proposer == "risk_remediation" for o in rem_orders)

    for order in rem_orders:
        snap = ledger.get_client("REM01")
        dec = evaluate_order(
            order=order,
            client=snap,
            instruments=instruments,
            prices_cents=prices,
            config=cfg,
            current_day=10,
            daily_turnover_cents=ledger.daily_turnover_cents("REM01"),
            executed_order_ids=ledger.executed_order_ids_snapshot(),
        )
        assert dec.status == DecisionStatus.APPROVE
        ledger.execute_approved(order, dec, prices[order.ticker])

    assert check_portfolio_hard_limits(ledger.get_client("REM01"), instruments, prices, cfg, current_day=10) == []
    assert ledger.verify_conservation() == (True, None)
