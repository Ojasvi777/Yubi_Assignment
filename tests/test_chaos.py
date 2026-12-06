"""Tests for seeded Adversarial Chaos Proposer and multi-rule gate blocking."""

from __future__ import annotations

from portfolio.config import load_config
from portfolio.simulator import run_simulation


def test_chaos_proposer_blocks_all_adversarial_orders_and_is_deterministic() -> None:
    cfg = load_config()
    out1 = run_simulation(seed=42, n_clients=50, days=504, config=cfg)

    s1 = out1.summary
    assert s1.chaos_injected > 500
    assert s1.chaos_blocked == s1.chaos_injected
    assert s1.chaos_executed == 0
    assert s1.hard_limit_breaches == 0

    det1 = run_simulation(seed=77, n_clients=15, days=120, config=cfg)
    det2 = run_simulation(seed=77, n_clients=15, days=120, config=cfg)
    assert det1.summary.chaos_injected == det2.summary.chaos_injected
    assert det1.summary.audit_head_hash == det2.summary.audit_head_hash

    reasons = set(s1.rejections_by_reason.keys())
    expected_min_reasons = {
        "UNSUITABLE_RISK",
        "UNKNOWN_TICKER",
        "RESTRICTED_INSTRUMENT",
        "KYC_INVALID",
        "LIQUIDITY_ADV_BREACH",
        "INSUFFICIENT_CASH",
        "INSUFFICIENT_HOLDINGS",
        "INVALID_ORDER",
        "DUPLICATE_ORDER_ID",
    }
    assert expected_min_reasons.issubset(reasons), f"Missing reasons: {expected_min_reasons - reasons}"
    # At least one post-trade portfolio cap breach must be exercised
    assert bool(
        {"SINGLE_NAME_CAP_BREACH", "ASSET_CLASS_CAP_BREACH", "CASH_BUFFER_BREACH"} & reasons
    )

    # Verify origin="chaos" and proposer="chaos" appear on chaos entries in audit log
    chaos_proposals = [
        e for e in out1.audit_log.entries if e.event_type == "PROPOSAL" and e.payload.get("origin") == "chaos"
    ]
    assert len(chaos_proposals) == s1.chaos_injected
    assert all(e.payload.get("proposer") == "chaos" for e in chaos_proposals)

    # Verify proposer attribution across decisions
    proposers = {d.proposer for d in out1.decisions}
    assert {"strategist", "onboarding", "chaos"}.issubset(proposers)


def test_chaos_disabled_injects_zero() -> None:
    cfg = load_config()
    cfg.chaos.enabled = False
    out = run_simulation(seed=42, n_clients=10, days=30, config=cfg)
    assert out.summary.chaos_injected == 0
    assert out.summary.chaos_blocked == 0
    assert out.summary.chaos_executed == 0
