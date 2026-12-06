"""Unit and invariant tests for PortfolioLedger."""

from __future__ import annotations

import pytest

from portfolio.ledger import PortfolioLedger
from portfolio.models import (
    Client,
    Decision,
    DecisionStatus,
    KYCStatus,
    Order,
    OrderSide,
    ReasonCode,
)


def _client(cash_cents: int = 10_000_000) -> Client:
    return Client(
        client_id="C001",
        risk_tolerance=3,
        horizon_years=10,
        kyc_status=KYCStatus.VALID,
        kyc_expiry_day=600,
        cash_cents=cash_cents,
    )


def _approve(order: Order) -> Decision:
    return Decision(
        order_id=order.order_id,
        client_id=order.client_id,
        ticker=order.ticker,
        side=order.side,
        qty=order.qty,
        status=DecisionStatus.APPROVE,
        reason_code=ReasonCode.APPROVED,
    )


def test_ledger_exact_conservation_and_valuation() -> None:
    ledger = PortfolioLedger([_client(10_000_000)])
    buy = Order(order_id="o1", client_id="C001", ticker="EQ1", side=OrderSide.BUY, qty=100)
    res1 = ledger.execute_approved(buy, _approve(buy), price_cents=12_345)
    assert res1.executed is True
    assert res1.notional_cents == 1_234_500

    sell = Order(order_id="o2", client_id="C001", ticker="EQ1", side=OrderSide.SELL, qty=40)
    res2 = ledger.execute_approved(sell, _approve(sell), price_cents=13_000)
    assert res2.executed is True

    ledger.apply_cash_flow("C001", 500_000)
    ledger.apply_cash_flow("C001", -100_000)

    c = ledger.get_client("C001")
    assert c.cash_cents == 10_000_000 - 1_234_500 + 520_000 + 500_000 - 100_000
    assert c.holdings == {"EQ1": 60}
    assert ledger.nav_cents("C001", {"EQ1": 13_000}) == c.cash_cents + 60 * 13_000
    ok, err = ledger.verify_conservation()
    assert ok is True and err is None


def test_ledger_idempotency() -> None:
    ledger = PortfolioLedger([_client(5_000_000)])
    buy = Order(order_id="dup-1", client_id="C001", ticker="EQ1", side=OrderSide.BUY, qty=10)
    dec = _approve(buy)

    first = ledger.execute_approved(buy, dec, price_cents=10_000)
    second = ledger.execute_approved(buy, dec, price_cents=10_000)

    assert first.executed is True and first.duplicate is False
    assert second.executed is False and second.duplicate is True
    c = ledger.get_client("C001")
    assert c.cash_cents == 4_900_000
    assert c.holdings == {"EQ1": 10}


def test_ledger_blocks_unapproved_and_negative_states() -> None:
    ledger = PortfolioLedger([_client(100_000)])
    order = Order(order_id="bad-1", client_id="C001", ticker="EQ1", side=OrderSide.BUY, qty=5)
    rejected = Decision(
        order_id="bad-1",
        client_id="C001",
        ticker="EQ1",
        side=OrderSide.BUY,
        qty=5,
        status=DecisionStatus.REJECT,
        reason_code=ReasonCode.UNSUITABLE_RISK,
    )
    with pytest.raises(PermissionError):
        ledger.execute_approved(order, rejected, price_cents=10_000)

    with pytest.raises(ValueError):
        ledger.apply_cash_flow("C001", -200_000)


def test_ledger_returns_defensive_copies() -> None:
    ledger = PortfolioLedger([_client(100_000)])
    copy_client = ledger.get_client("C001")
    copy_client.cash_cents = 0
    copy_client.holdings["FAKE"] = 999
    real_client = ledger.get_client("C001")
    assert real_client.cash_cents == 100_000
    assert real_client.holdings == {}
