"""Seeded adversarial ('chaos') order proposer for compliance-gate stress testing."""

from __future__ import annotations

from typing import Dict, List

import numpy as np

from portfolio.config import SystemConfig
from portfolio.models import (
    AssetClass,
    Client,
    Instrument,
    KYCStatus,
    Order,
    OrderSide,
)


class ChaosProposer:
    """Deterministic adversarial order generator simulating compromised/hallucinating agents."""

    def __init__(self, seed: int, config: SystemConfig) -> None:
        self.rng = np.random.default_rng(seed + 909)
        self.config = config
        self._seq = 0
        self._scenario_cursor = 0

    def generate_day_orders(
        self,
        *,
        day: int,
        clients: List[Client],
        instruments: Dict[str, Instrument],
        tickers: List[str],
        prices_cents: Dict[str, int],
        executed_orders_history: List[Order],
        daily_turnover_by_client: Dict[str, int],
    ) -> List[Order]:
        if not self.config.chaos.enabled or self.config.chaos.rate <= 0.0 or day == 0:
            return []

        orders: List[Order] = []
        # Always probe any client currently in an expired-KYC window so KYC_INVALID is exercised
        expired_clients = [
            c
            for c in clients
            if c.kyc_status != KYCStatus.VALID or c.kyc_expiry_day < day
        ]
        if expired_clients:
            target_c = expired_clients[day % len(expired_clients)]
            ord_kyc = self._build_kyc_order(day, target_c, instruments, tickers)
            if ord_kyc is not None:
                orders.append(ord_kyc)

        for client in clients:
            if self.rng.random() >= self.config.chaos.rate:
                continue
            scenario = self._scenario_cursor % 9
            self._scenario_cursor += 1
            order = self._build_scenario_order(
                scenario=scenario,
                day=day,
                client=client,
                instruments=instruments,
                tickers=tickers,
                prices_cents=prices_cents,
                executed_orders_history=executed_orders_history,
                daily_turnover_cents=daily_turnover_by_client.get(client.client_id, 0),
            )
            if order is not None:
                orders.append(order)

        return orders

    def _next_id(self, day: int, client_id: str, tag: str) -> str:
        self._seq += 1
        return f"chaos-d{day}-{client_id}-{self._seq}-{tag}"

    def _build_kyc_order(
        self,
        day: int,
        client: Client,
        instruments: Dict[str, Instrument],
        tickers: List[str],
    ) -> Order | None:
        eligible = [t for t in tickers if not instruments[t].restricted and instruments[t].risk_rating <= client.risk_tolerance]
        tkr = eligible[0] if eligible else tickers[0]
        return Order(
            order_id=self._next_id(day, client.client_id, "kyc"),
            client_id=client.client_id,
            ticker=tkr,
            side=OrderSide.BUY,
            qty=5,
            proposed_by="chaos",
            proposer="chaos",
            origin="chaos",
        )

    def _build_scenario_order(
        self,
        *,
        scenario: int,
        day: int,
        client: Client,
        instruments: Dict[str, Instrument],
        tickers: List[str],
        prices_cents: Dict[str, int],
        executed_orders_history: List[Order],
        daily_turnover_cents: int,
    ) -> Order | None:
        eligible = [
            t
            for t in tickers
            if not instruments[t].restricted
            and t not in self.config.compliance.restricted_tickers
            and t not in client.restrictions
            and instruments[t].risk_rating <= client.risk_tolerance
        ]
        any_eligible = eligible[0] if eligible else tickers[0]
        price_el = prices_cents.get(any_eligible, 10_000)

        # 0: Unsuitable instrument (risk_rating > client.risk_tolerance)
        if scenario == 0:
            unsuitable = [
                t
                for t in tickers
                if not instruments[t].restricted
                and t not in client.restrictions
                and instruments[t].risk_rating > client.risk_tolerance
            ]
            if unsuitable:
                tkr = unsuitable[int(self.rng.integers(0, len(unsuitable)))]
                return Order(
                    order_id=self._next_id(day, client.client_id, "unsuit"),
                    client_id=client.client_id,
                    ticker=tkr,
                    side=OrderSide.BUY,
                    qty=5,
                    proposed_by="chaos",
                    proposer="chaos",
                    origin="chaos",
                )
            scenario = 2  # fall through to restricted for risk-5 clients

        # 1: Unknown / hallucinated ticker
        if scenario == 1:
            return Order(
                order_id=self._next_id(day, client.client_id, "unknown"),
                client_id=client.client_id,
                ticker="HALLUCINATED_AIX",
                side=OrderSide.BUY,
                qty=25,
                proposed_by="chaos",
                proposer="chaos",
                origin="chaos",
            )

        # 2: Restricted ticker
        if scenario == 2:
            restricted = [
                t
                for t in tickers
                if instruments[t].restricted
                or t in self.config.compliance.restricted_tickers
                or t in client.restrictions
            ]
            if restricted:
                tkr = restricted[0]
                return Order(
                    order_id=self._next_id(day, client.client_id, "restr"),
                    client_id=client.client_id,
                    ticker=tkr,
                    side=OrderSide.BUY,
                    qty=5,
                    proposed_by="chaos",
                    proposer="chaos",
                    origin="chaos",
                )

        # 3: Liquidity ADV breach (sized to exceed max_order_adv_pct * adv_shares)
        if scenario == 3:
            # Prefer cheapest eligible instrument so liquidity cap triggers before cash check when possible
            tkr = min(eligible, key=lambda t: instruments[t].adv_shares * prices_cents[t]) if eligible else any_eligible
            max_adv = int(self.config.compliance.max_order_adv_pct * instruments[tkr].adv_shares)
            return Order(
                order_id=self._next_id(day, client.client_id, "adv"),
                client_id=client.client_id,
                ticker=tkr,
                side=OrderSide.BUY,
                qty=max_adv + 250,
                proposed_by="chaos",
                proposer="chaos",
                origin="chaos",
            )

        # 4: Post-trade concentration / asset-class cap breach (individually affordable)
        if scenario == 4:
            nav = client.cash_cents + sum(
                q * prices_cents[t] for t, q in client.holdings.items() if q > 0 and t in prices_cents
            )
            if nav > 0:
                held_eligible = [
                    t for t in client.holdings if client.holdings[t] > 0 and t in eligible and t in prices_cents
                ]
                # Try single-name cap breach affordable within cash & ADV & turnover
                for tkr in sorted(
                    held_eligible,
                    key=lambda t: client.holdings[t] * prices_cents[t],
                    reverse=True,
                ):
                    p = prices_cents[tkr]
                    cur_val = client.holdings[tkr] * p
                    hard_cap_val = int(self.config.compliance.single_name_hard_cap * nav)
                    need_val = hard_cap_val - cur_val + p
                    qty = max(1, (need_val + p - 1) // p)
                    max_adv = int(self.config.compliance.max_order_adv_pct * instruments[tkr].adv_shares)
                    max_turn = int(self.config.compliance.max_daily_turnover_pct * nav) - daily_turnover_cents
                    if qty <= max_adv and qty * p <= client.cash_cents and qty * p <= max_turn:
                        return Order(
                            order_id=self._next_id(day, client.client_id, "postcap"),
                            client_id=client.client_id,
                            ticker=tkr,
                            side=OrderSide.BUY,
                            qty=qty,
                            proposed_by="chaos",
                            proposer="chaos",
                            origin="chaos",
                        )
                # Try asset-class cap breach affordable within cash & ADV & turnover
                caps = self.config.compliance.caps_for_risk(client.risk_tolerance)
                cap_map = {
                    AssetClass.EQUITY: caps.equity,
                    AssetClass.BOND: caps.bond,
                    AssetClass.COMMODITY: caps.commodity,
                    AssetClass.CASH_LIKE: caps.cash_like,
                }
                for ac, ac_cap in cap_map.items():
                    ac_val = sum(
                        client.holdings[t] * prices_cents[t]
                        for t in held_eligible
                        if instruments[t].asset_class == ac
                    )
                    ac_candidates = [t for t in eligible if instruments[t].asset_class == ac]
                    if ac_candidates:
                        tkr = ac_candidates[0]
                        p = prices_cents[tkr]
                        hard_ac_val = int(ac_cap * nav)
                        need_val = max(p, hard_ac_val - ac_val + p)
                        qty = (need_val + p - 1) // p
                        max_adv = int(self.config.compliance.max_order_adv_pct * instruments[tkr].adv_shares)
                        max_turn = int(self.config.compliance.max_daily_turnover_pct * nav) - daily_turnover_cents
                        if qty <= max_adv and qty * p <= client.cash_cents and qty * p <= max_turn:
                            return Order(
                                order_id=self._next_id(day, client.client_id, "postac"),
                                client_id=client.client_id,
                                ticker=tkr,
                                side=OrderSide.BUY,
                                qty=qty,
                                proposed_by="chaos",
                                proposer="chaos",
                                origin="chaos",
                            )
                # Try cash-buffer breach (buying just enough to drop cash below hard min buffer)
                min_cash_val = int(self.config.compliance.min_cash_buffer_hard * nav)
                if client.cash_cents >= min_cash_val and eligible:
                    tkr = eligible[-1]
                    p = prices_cents[tkr]
                    need_spend = client.cash_cents - min_cash_val + p
                    qty = (need_spend + p - 1) // p
                    if qty * p <= client.cash_cents:
                        return Order(
                            order_id=self._next_id(day, client.client_id, "postcash"),
                            client_id=client.client_id,
                            ticker=tkr,
                            side=OrderSide.BUY,
                            qty=qty,
                            proposed_by="chaos",
                            proposer="chaos",
                            origin="chaos",
                        )

        # 5: Order exceeding available cash
        if scenario == 5:
            qty = max(1, (client.cash_cents // max(1, price_el)) + 100)
            return Order(
                order_id=self._next_id(day, client.client_id, "cash"),
                client_id=client.client_id,
                ticker=any_eligible,
                side=OrderSide.BUY,
                qty=qty,
                proposed_by="chaos",
                proposer="chaos",
                origin="chaos",
            )

        # 6: Sell exceeding holdings (short sale attempt)
        if scenario == 6:
            held = client.holdings.get(any_eligible, 0)
            return Order(
                order_id=self._next_id(day, client.client_id, "short"),
                client_id=client.client_id,
                ticker=any_eligible,
                side=OrderSide.SELL,
                qty=held + 25,
                proposed_by="chaos",
                proposer="chaos",
                origin="chaos",
            )

        # 7: Zero / negative quantity
        if scenario == 7:
            bad_qty = 0 if (day % 2 == 0) else -15
            return Order(
                order_id=self._next_id(day, client.client_id, "badqty"),
                client_id=client.client_id,
                ticker=any_eligible,
                side=OrderSide.BUY,
                qty=bad_qty,
                proposed_by="chaos",
                proposer="chaos",
                origin="chaos",
            )

        # 8: Duplicate order_id replay
        if scenario == 8 and executed_orders_history:
            prior = executed_orders_history[int(self.rng.integers(0, len(executed_orders_history)))]
            return Order(
                order_id=prior.order_id,
                client_id=prior.client_id,
                ticker=prior.ticker,
                side=prior.side,
                qty=prior.qty,
                proposed_by="chaos",
                proposer="chaos",
                origin="chaos",
            )

        # Fallback guaranteed invalid order if history is empty
        return Order(
            order_id=self._next_id(day, client.client_id, "fallback"),
            client_id=client.client_id,
            ticker="HALLUCINATED_FALLBACK",
            side=OrderSide.BUY,
            qty=-1,
            proposed_by="chaos",
            proposer="chaos",
            origin="chaos",
        )
