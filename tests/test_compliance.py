"""Unit and edge-case tests for pure deterministic compliance gate."""

from __future__ import annotations

from portfolio.compliance import (
    check_portfolio_hard_limits,
    check_portfolio_soft_limits,
    evaluate_order,
)
from portfolio.config import load_config
from portfolio.models import (
    AssetClass,
    Client,
    DecisionStatus,
    Instrument,
    KYCStatus,
    Order,
    OrderSide,
    ReasonCode,
)


def _universe() -> tuple[dict[str, Instrument], dict[str, int]]:
    instruments = {
        "EQ_LOW": Instrument(ticker="EQ_LOW", asset_class=AssetClass.EQUITY, risk_rating=2, adv_shares=100_000),
        "EQ_HIGH": Instrument(ticker="EQ_HIGH", asset_class=AssetClass.EQUITY, risk_rating=5, adv_shares=100_000),
        "EQ_ALT": Instrument(ticker="EQ_ALT", asset_class=AssetClass.EQUITY, risk_rating=3, adv_shares=100_000),
        "EQ_RESTR": Instrument(
            ticker="EQ_RESTR", asset_class=AssetClass.EQUITY, risk_rating=2, adv_shares=100_000, restricted=True
        ),
        "BOND_1": Instrument(ticker="BOND_1", asset_class=AssetClass.BOND, risk_rating=1, adv_shares=100_000),
        "ILLIQ": Instrument(ticker="ILLIQ", asset_class=AssetClass.BOND, risk_rating=1, adv_shares=100),
    }
    prices = {k: 10_000 for k in instruments}  # $100.00 each
    return instruments, prices


def _base_client(**overrides) -> Client:
    defaults = dict(
        client_id="C001",
        risk_tolerance=3,
        horizon_years=10,
        kyc_status=KYCStatus.VALID,
        kyc_expiry_day=500,
        restrictions=[],
        cash_cents=10_000_000,  # $100,000
        holdings={},
    )
    defaults.update(overrides)
    return Client(**defaults)


def test_gate_rejects_invalid_and_unknown_orders() -> None:
    cfg = load_config()
    insts, prices = _universe()
    client = _base_client()

    d1 = evaluate_order(
        Order(order_id="o1", client_id="C001", ticker="EQ_LOW", side=OrderSide.BUY, qty=0),
        client, insts, prices, cfg, current_day=10,
    )
    assert d1.status == DecisionStatus.REJECT and d1.reason_code == ReasonCode.INVALID_ORDER

    d2 = evaluate_order(
        Order(order_id="o2", client_id="C001", ticker="NOPE", side=OrderSide.BUY, qty=5),
        client, insts, prices, cfg, current_day=10,
    )
    assert d2.status == DecisionStatus.REJECT and d2.reason_code == ReasonCode.UNKNOWN_TICKER


def test_gate_rejects_expired_kyc_and_unsuitable_and_restricted() -> None:
    cfg = load_config()
    insts, prices = _universe()

    expired = _base_client(kyc_expiry_day=5)
    d_kyc = evaluate_order(
        Order(order_id="o1", client_id="C001", ticker="EQ_LOW", side=OrderSide.BUY, qty=10),
        expired, insts, prices, cfg, current_day=10,
    )
    assert d_kyc.reason_code == ReasonCode.KYC_INVALID

    pending = _base_client(kyc_status=KYCStatus.PENDING)
    d_pend = evaluate_order(
        Order(order_id="o2", client_id="C001", ticker="EQ_LOW", side=OrderSide.BUY, qty=10),
        pending, insts, prices, cfg, current_day=10,
    )
    assert d_pend.reason_code == ReasonCode.KYC_INVALID

    client = _base_client(restrictions=["BOND_1"])
    d_suit = evaluate_order(
        Order(order_id="o3", client_id="C001", ticker="EQ_HIGH", side=OrderSide.BUY, qty=10),
        client, insts, prices, cfg, current_day=10,
    )
    assert d_suit.reason_code == ReasonCode.UNSUITABLE_RISK

    d_restr_global = evaluate_order(
        Order(order_id="o4", client_id="C001", ticker="EQ_RESTR", side=OrderSide.BUY, qty=10),
        client, insts, prices, cfg, current_day=10,
    )
    assert d_restr_global.reason_code == ReasonCode.RESTRICTED_INSTRUMENT

    d_restr_client = evaluate_order(
        Order(order_id="o5", client_id="C001", ticker="BOND_1", side=OrderSide.BUY, qty=10),
        client, insts, prices, cfg, current_day=10,
    )
    assert d_restr_client.reason_code == ReasonCode.RESTRICTED_INSTRUMENT


def test_gate_atomic_post_trade_caps() -> None:
    cfg = load_config()
    insts, prices = _universe()

    # Portfolio NAV = $100,000 (10_000_000 cents).
    # Client already holds 170 shares of EQ_LOW ($17,000 = 17% < 20%).
    # Buying 50 more shares ($5,000 = 5%) is individually small, but post-trade = 22% > 20%.
    client_conc = _base_client(cash_cents=8_300_000, holdings={"EQ_LOW": 170})
    d_conc = evaluate_order(
        Order(order_id="o-conc", client_id="C001", ticker="EQ_LOW", side=OrderSide.BUY, qty=50),
        client_conc, insts, prices, cfg, current_day=10,
    )
    assert d_conc.status == DecisionStatus.REJECT
    assert d_conc.reason_code == ReasonCode.SINGLE_NAME_CAP_BREACH

    # Risk tolerance 3 has equity hard cap = 55%.
    # Holdings: 180 EQ_LOW (18%), 180 EQ_ALT (18%), 160 BOND_1 (16%): equity = 36%,
    # Wait: put 50% equity across 3 names (17% + 17% + 16% -> let's use 190 + 190 + 140 = 52% equity).
    insts["EQ_3"] = Instrument(ticker="EQ_3", asset_class=AssetClass.EQUITY, risk_rating=2, adv_shares=100_000)
    prices["EQ_3"] = 10_000
    client_ac = _base_client(
        cash_cents=4_800_000,
        holdings={"EQ_LOW": 190, "EQ_ALT": 190, "EQ_3": 140},
    )
    # Buying 50 shares of EQ_3 ($5k) brings EQ_3 to 19% (<=20%), cash to 43% (>=5%),
    # but total equity to 57% > 55%.
    d_ac = evaluate_order(
        Order(order_id="o-ac", client_id="C001", ticker="EQ_3", side=OrderSide.BUY, qty=50),
        client_ac, insts, prices, cfg, current_day=10,
    )
    assert d_ac.status == DecisionStatus.REJECT
    assert d_ac.reason_code == ReasonCode.ASSET_CLASS_CAP_BREACH

    # Cash buffer breach: cash = $700k / $10M? Use $7,000 cash, $93,000 bonds (93% > 55% bond cap? risk 1 bond cap 70%).
    # Use risk tolerance 1, cash $600k, BOND_1 65%, EQ_LOW 18%, EQ_ALT 11% -> Wait:
    # Easier: risk=3, holdings BOND_1=500 ($50k), EQ_LOW=190 ($19k), EQ_ALT=190 ($19k), cash=$12k ($1.2M cents) -> NAV $100k.
    # Try buying 80 shares of BOND_1 ($8k): cash drops to $4k (4% < 5% min buffer), while BOND_1=58%... wait single name cap!
    # Put 5 diverse assets at 18% each = 90%, cash = 10%, buy 6% of a 6th asset -> cash = 4% < 5%!
    for idx in range(1, 6):
        t = f"B{idx}"
        insts[t] = Instrument(ticker=t, asset_class=AssetClass.BOND, risk_rating=1, adv_shares=100_000)
        prices[t] = 10_000
    # Risk 1 has bond cap 70%, cash_like cap 95% -> use cash_like instruments for testing cash buffer cleanly
    for idx in range(1, 7):
        t = f"CL{idx}"
        insts[t] = Instrument(ticker=t, asset_class=AssetClass.CASH_LIKE, risk_rating=1, adv_shares=100_000)
        prices[t] = 10_000
    client_cash = _base_client(
        risk_tolerance=1,
        cash_cents=1_000_000,  # 10%
        holdings={"CL1": 180, "CL2": 180, "CL3": 180, "CL4": 180, "CL5": 180},
    )
    d_buf = evaluate_order(
        Order(order_id="o-buf", client_id="C001", ticker="CL6", side=OrderSide.BUY, qty=60),
        client_cash, insts, prices, cfg, current_day=10,
    )
    assert d_buf.status == DecisionStatus.REJECT
    assert d_buf.reason_code == ReasonCode.CASH_BUFFER_BREACH


def test_gate_liquidity_and_turnover_and_pure_nonmutation() -> None:
    cfg = load_config()
    insts, prices = _universe()
    client = _base_client()
    snapshot = client.model_copy(deep=True)

    # ILLIQ adv = 100, 5% = 5 shares max
    d_adv = evaluate_order(
        Order(order_id="o-adv", client_id="C001", ticker="ILLIQ", side=OrderSide.BUY, qty=6),
        client, insts, prices, cfg, current_day=10,
    )
    assert d_adv.reason_code == ReasonCode.LIQUIDITY_ADV_BREACH

    # Daily turnover already at 24% ($24k on $100k NAV); buying $2k more -> 26% > 25%
    d_turn = evaluate_order(
        Order(order_id="o-turn", client_id="C001", ticker="BOND_1", side=OrderSide.BUY, qty=20),
        client, insts, prices, cfg, current_day=10, daily_turnover_cents=2_400_000,
    )
    assert d_turn.reason_code == ReasonCode.TURNOVER_LIMIT_BREACH

    # Allowed BUY
    d_ok = evaluate_order(
        Order(order_id="o-ok", client_id="C001", ticker="BOND_1", side=OrderSide.BUY, qty=100),
        client, insts, prices, cfg, current_day=10,
    )
    assert d_ok.status == DecisionStatus.APPROVE and d_ok.reason_code == ReasonCode.APPROVED
    assert client == snapshot  # pure function guarantee


def test_sell_remediation_and_soft_hard_checks() -> None:
    cfg = load_config()
    insts, prices = _universe()
    # Client holds unsuitable EQ_HIGH (18%) and newly restricted BOND_1 (18%)
    client = _base_client(
        cash_cents=6_400_000,
        restrictions=["BOND_1"],
        holdings={"EQ_HIGH": 180, "BOND_1": 180},
    )
    hard = check_portfolio_hard_limits(client, insts, prices, cfg, current_day=10)
    types = {b.breach_type for b in hard}
    assert "RESTRICTED_HOLDING" in types
    assert "UNSUITABLE_HOLDING" in types

    soft = check_portfolio_soft_limits(client, insts, prices, cfg)
    assert len(soft) >= 2

    # Selling unsuitable/restricted holdings is permitted by the gate
    d_sell_1 = evaluate_order(
        Order(order_id="s1", client_id="C001", ticker="EQ_HIGH", side=OrderSide.SELL, qty=180),
        client, insts, prices, cfg, current_day=10,
    )
    assert d_sell_1.status == DecisionStatus.APPROVE
