"""Unit tests for 50-client generator and mid-simulation profile events."""

from __future__ import annotations

from portfolio.clients import generate_clients
from portfolio.config import load_config
from portfolio.market import simulate_market


def test_client_generation_determinism_and_diversity() -> None:
    cfg = load_config()
    mkt = simulate_market(seed=42, days=504, market_cfg=cfg.market)
    c1, ev1 = generate_clients(seed=42, n_clients=50, days=504, instruments=mkt.instruments)
    c2, ev2 = generate_clients(seed=42, n_clients=50, days=504, instruments=mkt.instruments)

    assert len(c1) == 50
    assert c1 == c2
    assert ev1 == ev2

    risk_levels = {c.risk_tolerance for c in c1}
    assert risk_levels == {1, 2, 3, 4, 5}
    assert any(len(c.restrictions) > 0 for c in c1)

    event_types = {ev.event_type for day_evs in ev1.values() for ev in day_evs}
    assert {
        "RISK_TOLERANCE_CHANGE",
        "ADD_RESTRICTION",
        "CASH_DEPOSIT",
        "CASH_WITHDRAWAL",
        "KYC_STATUS_CHANGE",
    }.issubset(event_types)
