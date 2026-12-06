"""Exact integer-cent portfolio ledger with idempotent execution."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Iterable, Set

from portfolio.models import Client, Decision, DecisionStatus, Order, OrderSide


@dataclass(frozen=True)
class ExecutionResult:
    executed: bool
    duplicate: bool
    notional_cents: int
    reason: str


class PortfolioLedger:
    """Authoritative portfolio state store using exact integer-cent accounting."""

    def __init__(self, clients: Iterable[Client]) -> None:
        self._clients: Dict[str, Client] = {
            c.client_id: c.model_copy(deep=True) for c in clients
        }
        self._executed_orders: Set[str] = set()
        self._daily_turnover_cents: Dict[str, int] = {cid: 0 for cid in self._clients}
        self._initial_cash_cents: Dict[str, int] = {
            cid: c.cash_cents for cid, c in self._clients.items()
        }
        self._buy_cost_cents: Dict[str, int] = {cid: 0 for cid in self._clients}
        self._sell_proceeds_cents: Dict[str, int] = {cid: 0 for cid in self._clients}
        self._net_cash_flows_cents: Dict[str, int] = {cid: 0 for cid in self._clients}

    def get_client(self, client_id: str) -> Client:
        """Return a deep copy of client state so callers cannot mutate ledger directly."""
        if client_id not in self._clients:
            raise KeyError(f"Unknown client_id: {client_id}")
        return self._clients[client_id].model_copy(deep=True)

    def all_clients(self) -> list[Client]:
        """Return deep copies of all clients in deterministic client_id order."""
        return [
            self._clients[cid].model_copy(deep=True)
            for cid in sorted(self._clients.keys())
        ]

    def begin_day(self) -> None:
        """Reset per-day turnover counters at market open."""
        for cid in self._daily_turnover_cents:
            self._daily_turnover_cents[cid] = 0

    def daily_turnover_cents(self, client_id: str) -> int:
        return self._daily_turnover_cents.get(client_id, 0)

    def has_executed(self, order_id: str) -> bool:
        return order_id in self._executed_orders

    def executed_order_ids_snapshot(self) -> Set[str]:
        return set(self._executed_orders)

    def execute_approved(
        self,
        order: Order,
        decision: Decision,
        price_cents: int,
    ) -> ExecutionResult:
        """Execute an order ONLY if accompanied by a matching APPROVE decision."""
        if decision.status != DecisionStatus.APPROVE:
            raise PermissionError(
                f"Cannot execute unapproved order {order.order_id}: {decision.reason_code.value}"
            )
        if decision.order_id != order.order_id or decision.client_id != order.client_id:
            raise ValueError("Decision does not match order metadata")
        if order.order_id in self._executed_orders:
            return ExecutionResult(
                executed=False,
                duplicate=True,
                notional_cents=0,
                reason="DUPLICATE_ORDER_ID",
            )
        if order.qty <= 0 or price_cents <= 0:
            raise ValueError("Order quantity and price_cents must be positive")
        if order.client_id not in self._clients:
            raise KeyError(f"Unknown client_id: {order.client_id}")

        client = self._clients[order.client_id]
        notional_cents = order.qty * price_cents

        if order.side == OrderSide.BUY:
            if client.cash_cents < notional_cents:
                raise ValueError(
                    f"Insufficient cash for {client.client_id}: "
                    f"need {notional_cents}, have {client.cash_cents}"
                )
            client.cash_cents -= notional_cents
            client.holdings[order.ticker] = client.holdings.get(order.ticker, 0) + order.qty
            self._buy_cost_cents[client.client_id] += notional_cents
        else:
            held = client.holdings.get(order.ticker, 0)
            if held < order.qty:
                raise ValueError(
                    f"Insufficient holdings for {client.client_id} {order.ticker}: "
                    f"sell {order.qty}, hold {held}"
                )
            new_held = held - order.qty
            if new_held == 0:
                client.holdings.pop(order.ticker, None)
            else:
                client.holdings[order.ticker] = new_held
            client.cash_cents += notional_cents
            self._sell_proceeds_cents[client.client_id] += notional_cents

        if order.origin != "onboarding":
            self._daily_turnover_cents[client.client_id] += notional_cents
        self._executed_orders.add(order.order_id)
        return ExecutionResult(
            executed=True,
            duplicate=False,
            notional_cents=notional_cents,
            reason="EXECUTED",
        )

    def apply_cash_flow(self, client_id: str, delta_cents: int) -> int:
        """Apply an external deposit (>0) or withdrawal (<0). Returns applied delta."""
        if client_id not in self._clients:
            raise KeyError(f"Unknown client_id: {client_id}")
        client = self._clients[client_id]
        if delta_cents < 0 and client.cash_cents + delta_cents < 0:
            raise ValueError(
                f"Withdrawal {-delta_cents} exceeds available cash {client.cash_cents} for {client_id}"
            )
        client.cash_cents += delta_cents
        self._net_cash_flows_cents[client_id] += delta_cents
        return delta_cents

    def update_client_profile(
        self,
        client_id: str,
        *,
        risk_tolerance: int | None = None,
        add_restriction: str | None = None,
        kyc_status=None,
        kyc_expiry_day: int | None = None,
    ) -> Client:
        """Apply a mid-simulation client profile change inside the ledger."""
        if client_id not in self._clients:
            raise KeyError(f"Unknown client_id: {client_id}")
        client = self._clients[client_id]
        if risk_tolerance is not None:
            if not 1 <= risk_tolerance <= 5:
                raise ValueError("risk_tolerance must be in 1..5")
            client.risk_tolerance = risk_tolerance
        if add_restriction is not None and add_restriction not in client.restrictions:
            client.restrictions.append(add_restriction)
        if kyc_status is not None:
            client.kyc_status = kyc_status
        if kyc_expiry_day is not None:
            client.kyc_expiry_day = kyc_expiry_day
        return client.model_copy(deep=True)

    @staticmethod
    def client_nav_cents(client: Client, prices_cents: Dict[str, int]) -> int:
        """Exact portfolio NAV in integer cents."""
        holdings_val = sum(
            qty * prices_cents[ticker]
            for ticker, qty in client.holdings.items()
            if qty > 0
        )
        return client.cash_cents + holdings_val

    def nav_cents(self, client_id: str, prices_cents: Dict[str, int]) -> int:
        return self.client_nav_cents(self._clients[client_id], prices_cents)

    def verify_conservation(self) -> tuple[bool, str | None]:
        """Verify non-negativity and exact cash conservation for every client."""
        for cid, client in self._clients.items():
            if client.cash_cents < 0:
                return False, f"Negative cash for {cid}: {client.cash_cents}"
            for ticker, qty in client.holdings.items():
                if qty < 0:
                    return False, f"Negative holding for {cid} {ticker}: {qty}"
            expected_cash = (
                self._initial_cash_cents[cid]
                + self._net_cash_flows_cents[cid]
                + self._sell_proceeds_cents[cid]
                - self._buy_cost_cents[cid]
            )
            if client.cash_cents != expected_cash:
                return (
                    False,
                    f"Cash conservation mismatch for {cid}: "
                    f"actual={client.cash_cents}, expected={expected_cash}",
                )
        return True, None
