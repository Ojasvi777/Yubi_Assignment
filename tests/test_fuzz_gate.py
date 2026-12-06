"""Randomized compliance-gate fuzzer over 20 seeds x 2,000 orders using stdlib random."""

from __future__ import annotations

import random

from portfolio.clients import generate_clients
from portfolio.compliance import check_portfolio_hard_limits, evaluate_order
from portfolio.config import load_config
from portfolio.ledger import PortfolioLedger
from portfolio.market import build_universe, simulate_market
from portfolio.models import DecisionStatus, Order, OrderSide


def test_fuzz_gate_20_seeds_2000_orders_each() -> None:
    cfg = load_config()
    total_approved = 0
    total_rejected = 0

    for seed in range(20):
        rng = random.Random(seed)
        universe = build_universe(cfg.market.n_instruments, seed=seed)
        instruments = {i.ticker: i for i in universe}
        market = simulate_market(
            seed=seed,
            days=5,
            market_cfg=cfg.market,
            trading_days_per_year=cfg.simulation.trading_days_per_year,
        )
        prices_cents = market.prices_on_day(1)
        clients, _ = generate_clients(
            seed=seed,
            n_clients=10,
            days=20,
            instruments=instruments,
        )
        ledger = PortfolioLedger(clients)
        client_ids = [c.client_id for c in clients]
        tickers = list(instruments.keys()) + ["UNKNOWN_TKR"]
        executed_ids: list[str] = []

        for step in range(2000):
            cid = rng.choice(client_ids)
            ticker = rng.choice(tickers)
            side = rng.choice([OrderSide.BUY, OrderSide.SELL])
            qty_bucket = rng.randrange(5)
            if qty_bucket == 0:
                qty = rng.randint(-50, 0)
            elif qty_bucket == 1:
                qty = rng.randint(1, 25)
            elif qty_bucket == 2:
                qty = rng.randint(26, 400)
            elif qty_bucket == 3:
                qty = rng.randint(500, 50_000)
            else:
                qty = 10**9

            if executed_ids and rng.random() < 0.02:
                oid = rng.choice(executed_ids)
            else:
                oid = f"fuzz-s{seed}-{step}"

            order = Order(
                order_id=oid,
                client_id=cid,
                ticker=ticker,
                side=side,
                qty=qty,
                proposed_by="fuzz",
                proposer="chaos",
                origin="fuzz",
            )
            client_snap = ledger.get_client(cid)
            decision = evaluate_order(
                order=order,
                client=client_snap,
                instruments=instruments,
                prices_cents=prices_cents,
                config=cfg,
                current_day=0,
                daily_turnover_cents=ledger.daily_turnover_cents(cid),
                executed_order_ids=ledger.executed_order_ids_snapshot(),
            )

            if decision.status == DecisionStatus.APPROVE:
                total_approved += 1
                res = ledger.execute_approved(order, decision, prices_cents[ticker])
                assert res.executed is True
                executed_ids.append(oid)

                after = ledger.get_client(cid)
                assert after.cash_cents >= 0
                assert all(q >= 0 for q in after.holdings.values())
                assert (
                    check_portfolio_hard_limits(
                        after, instruments, prices_cents, cfg, current_day=0
                    )
                    == []
                )
                assert ledger.verify_conservation() == (True, None)
            else:
                total_rejected += 1

    assert total_approved > 0
    assert total_rejected > 0
