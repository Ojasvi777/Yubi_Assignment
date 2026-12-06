"""Headless multi-agent portfolio simulation engine."""

from __future__ import annotations

import os
import time
from collections import Counter, defaultdict
from dataclasses import dataclass
from typing import Any, Dict, List

import numpy as np

from portfolio.agents.chaos import ChaosProposer
from portfolio.agents.graph import AgentCoordinator
from portfolio.agents.policies import build_mandatory_remediation_orders
from portfolio.audit import AuditLog
from portfolio.clients import generate_clients
from portfolio.compliance import check_portfolio_hard_limits, evaluate_order
from portfolio.config import SystemConfig
from portfolio.ledger import PortfolioLedger
from portfolio.market import MarketSimulation, simulate_market
from portfolio.metrics import (
    annualized_sharpe,
    annualized_turnover,
    compute_gate_latency,
    compute_twr_returns,
    max_drawdown_pct,
    total_return_pct,
)
from portfolio.models import (
    AssetClass,
    Client,
    ClientReport,
    ComplianceBreach,
    Decision,
    DecisionRecord,
    DecisionStatus,
    EquityPoint,
    Instrument,
    KYCStatus,
    Order,
    ProfileEvent,
    ReasonCode,
    SummaryReport,
)


@dataclass
class SimulationOutput:
    summary: SummaryReport
    client_reports: List[ClientReport]
    client_details: Dict[str, Dict[str, Any]]
    equity_curve: List[EquityPoint]
    decisions: List[DecisionRecord]
    audit_log: AuditLog
    breaches: List[ComplianceBreach]
    market: MarketSimulation
    config: SystemConfig


class _BaselineTracker:
    """Passive risk-matched buy-and-hold portfolio with identical cash flows."""

    def __init__(
        self,
        clients: List[Client],
        instruments: Dict[str, Instrument],
        day0_prices: Dict[str, int],
        cfg: SystemConfig,
    ) -> None:
        self.cash_cents: Dict[str, int] = {}
        self.holdings: Dict[str, Dict[str, int]] = {}
        for client in clients:
            eligible = sorted(
                t
                for t, inst in instruments.items()
                if not inst.restricted
                and t not in cfg.compliance.restricted_tickers
                and t not in client.restrictions
                and inst.risk_rating <= client.risk_tolerance
            )
            investable = int(client.cash_cents * (1.0 - cfg.compliance.min_cash_buffer_hard))
            pos: Dict[str, int] = {}
            spent = 0
            if eligible and investable > 0:
                per_name = investable // len(eligible)
                for t in eligible:
                    p = day0_prices[t]
                    qty = per_name // p
                    if qty > 0:
                        pos[t] = qty
                        spent += qty * p
            self.holdings[client.client_id] = pos
            self.cash_cents[client.client_id] = client.cash_cents - spent

    def apply_cash_flow(self, client_id: str, delta_cents: int) -> None:
        self.cash_cents[client_id] = max(0, self.cash_cents[client_id] + delta_cents)

    def nav_cents(self, client_id: str, prices_cents: Dict[str, int]) -> int:
        return self.cash_cents[client_id] + sum(
            q * prices_cents[t] for t, q in self.holdings[client_id].items()
        )


def _client_allocation_weights(
    client: Client,
    instruments: Dict[str, Instrument],
    prices_cents: Dict[str, int],
) -> Dict[str, float]:
    total = PortfolioLedger.client_nav_cents(client, prices_cents)
    if total <= 0:
        return {"equity": 0.0, "bond": 0.0, "commodity": 0.0, "cash_like": 0.0, "cash": 1.0}
    sums = {ac.value: 0 for ac in AssetClass}
    for t, q in client.holdings.items():
        if q > 0 and t in instruments and t in prices_cents:
            sums[instruments[t].asset_class.value] += q * prices_cents[t]
    return {
        "equity": round(sums["equity"] / total, 4),
        "bond": round(sums["bond"] / total, 4),
        "commodity": round(sums["commodity"] / total, 4),
        "cash_like": round(sums["cash_like"] / total, 4),
        "cash": round(client.cash_cents / total, 4),
    }


def run_simulation(
    *,
    seed: int,
    n_clients: int,
    days: int,
    config: SystemConfig,
    config_path: str = "limits.yaml",
    extra_events: Dict[int, List[ProfileEvent]] | None = None,
) -> SimulationOutput:
    """Execute full end-to-end portfolio management simulation."""
    wall_t0 = time.perf_counter()

    market = simulate_market(
        seed=seed,
        days=days,
        market_cfg=config.market,
        trading_days_per_year=config.simulation.trading_days_per_year,
    )
    initial_clients, events_by_day = generate_clients(
        seed=seed,
        n_clients=n_clients,
        days=days,
        instruments=market.instruments,
    )
    if extra_events:
        for ev_day, ev_list in extra_events.items():
            events_by_day.setdefault(ev_day, []).extend(ev_list)

    ledger = PortfolioLedger(initial_clients)
    audit_log = AuditLog()
    audit_log.append(
        day=0,
        event_type="UNIVERSE_SNAPSHOT",
        payload={
            "instruments": {
                tkr: {
                    "asset_class": inst.asset_class.value,
                    "risk_rating": inst.risk_rating,
                    "restricted": inst.restricted,
                }
                for tkr, inst in sorted(market.instruments.items())
            }
        },
    )
    for c_init in sorted(initial_clients, key=lambda c: c.client_id):
        audit_log.append(
            day=0,
            event_type="CLIENT_INIT",
            payload={
                "client_id": c_init.client_id,
                "cash_cents": c_init.cash_cents,
                "risk_tolerance": c_init.risk_tolerance,
                "restrictions": list(c_init.restrictions),
                "kyc_status": c_init.kyc_status.value,
                "kyc_expiry_day": c_init.kyc_expiry_day,
            },
        )
    coordinator = AgentCoordinator(config)
    chaos = ChaosProposer(seed, config)
    day0_prices = market.prices_on_day(0)
    baseline = _BaselineTracker(initial_clients, market.instruments, day0_prices, config)

    # Metrics accumulators
    client_ids = [c.client_id for c in initial_clients]
    nav_series: Dict[str, List[float]] = {cid: [] for cid in client_ids}
    base_series: Dict[str, List[float]] = {cid: [] for cid in client_ids}
    cf_series: Dict[str, List[float]] = {cid: [] for cid in client_ids}
    traded_notional_cents: Dict[str, int] = {cid: 0 for cid in client_ids}
    onboarding_notional_cents: Dict[str, int] = {cid: 0 for cid in client_ids}
    approved_counts: Dict[str, int] = {cid: 0 for cid in client_ids}
    rejected_counts: Dict[str, int] = {cid: 0 for cid in client_ids}
    client_breach_counts: Dict[str, int] = {cid: 0 for cid in client_ids}
    client_events_log: Dict[str, List[Dict[str, Any]]] = {cid: [] for cid in client_ids}
    client_history_sampled: Dict[str, List[Dict[str, Any]]] = {cid: [] for cid in client_ids}

    equity_curve: List[EquityPoint] = []
    decision_records: List[DecisionRecord] = []
    all_breaches: List[ComplianceBreach] = []
    rejection_reasons: Counter[str] = Counter()
    gate_latencies_ns: List[int] = []
    executed_orders_history: List[Order] = []

    soft_alerts_total = 0
    remediation_orders_total = 0
    orders_proposed = 0
    orders_approved = 0
    orders_rejected = 0
    chaos_injected = 0
    chaos_blocked = 0
    chaos_executed = 0

    def _process_order(order: Order, day: int, prices_cents: Dict[str, int], *, remediation: bool) -> None:
        nonlocal orders_proposed, orders_approved, orders_rejected, remediation_orders_total
        nonlocal chaos_injected, chaos_blocked, chaos_executed
        is_chaos = order.origin == "chaos"
        orders_proposed += 1
        if is_chaos:
            chaos_injected += 1
        if remediation or order.proposer == "risk_remediation":
            remediation_orders_total += 1
        audit_log.append(
            day=day,
            event_type="REMEDIATION" if remediation else "PROPOSAL",
            payload=order.model_dump(mode="json"),
        )
        client_snap = ledger.get_client(order.client_id)
        decision: Decision = evaluate_order(
            order=order,
            client=client_snap,
            instruments=market.instruments,
            prices_cents=prices_cents,
            config=config,
            current_day=day,
            daily_turnover_cents=ledger.daily_turnover_cents(order.client_id),
            executed_order_ids=ledger.executed_order_ids_snapshot(),
        )
        gate_latencies_ns.append(decision.latency_ns)
        dec_payload = decision.model_dump(mode="json", exclude={"latency_ns"})
        dec_payload["origin"] = order.origin
        dec_payload["proposer"] = order.proposer
        dec_payload["proposed_by"] = order.proposed_by
        audit_log.append(day=day, event_type="DECISION", payload=dec_payload)

        price_c = prices_cents.get(order.ticker, 0)
        decision_records.append(
            DecisionRecord(
                day=day,
                order_id=order.order_id,
                client_id=order.client_id,
                ticker=order.ticker,
                side=order.side,
                qty=order.qty,
                proposed_by=order.proposed_by,
                proposer=order.proposer,
                status=decision.status,
                reason_code=decision.reason_code,
                detail=decision.detail,
                price_cents=price_c,
                latency_ns=decision.latency_ns,
            )
        )

        if decision.status == DecisionStatus.APPROVE:
            orders_approved += 1
            approved_counts[order.client_id] += 1
            res = ledger.execute_approved(order, decision, price_c)
            if res.executed:
                if order.origin == "onboarding":
                    onboarding_notional_cents[order.client_id] += res.notional_cents
                else:
                    traded_notional_cents[order.client_id] += res.notional_cents
                executed_orders_history.append(order)
                if is_chaos:
                    chaos_executed += 1
            elif is_chaos:
                chaos_blocked += 1
            audit_log.append(
                day=day,
                event_type="EXECUTION",
                payload={
                    "order_id": order.order_id,
                    "client_id": order.client_id,
                    "ticker": order.ticker,
                    "side": order.side.value,
                    "qty": order.qty,
                    "price_cents": price_c,
                    "origin": order.origin,
                    "proposer": order.proposer,
                    "proposed_by": order.proposed_by,
                    "executed": res.executed,
                    "notional_cents": res.notional_cents,
                },
            )
        else:
            orders_rejected += 1
            rejected_counts[order.client_id] += 1
            rejection_reasons[decision.reason_code.value] += 1
            if is_chaos:
                chaos_blocked += 1

    sample_step = max(1, days // 125)
    initial_agg_nav = sum(c.cash_cents for c in initial_clients) / 100.0

    for day in range(days):
        ledger.begin_day()
        prices_cents = market.prices_on_day(day)
        day_cf_cents: Dict[str, int] = defaultdict(int)
        event_clients: set[str] = set()

        # 1. Apply scheduled mid-simulation profile events
        for ev in events_by_day.get(day, []):
            cid = ev.client_id
            event_clients.add(cid)
            ev_payload = ev.model_dump(mode="json")
            if ev.event_type == "RISK_TOLERANCE_CHANGE":
                ledger.update_client_profile(cid, risk_tolerance=int(ev.value))
            elif ev.event_type == "ADD_RESTRICTION":
                ledger.update_client_profile(cid, add_restriction=str(ev.value))
            elif ev.event_type == "KYC_STATUS_CHANGE":
                ledger.update_client_profile(cid, kyc_status=KYCStatus(str(ev.value)))
            elif ev.event_type == "CASH_DEPOSIT":
                delta = int(ev.value)
                ledger.apply_cash_flow(cid, delta)
                baseline.apply_cash_flow(cid, delta)
                day_cf_cents[cid] += delta
                ev_payload["applied_delta_cents"] = delta
            elif ev.event_type == "CASH_WITHDRAWAL":
                cur_cash = ledger.get_client(cid).cash_cents
                actual_wd = min(int(ev.value), cur_cash)
                if actual_wd > 0:
                    ledger.apply_cash_flow(cid, -actual_wd)
                    baseline.apply_cash_flow(cid, -actual_wd)
                    day_cf_cents[cid] -= actual_wd
                ev_payload["applied_delta_cents"] = -actual_wd

            audit_log.append(day=day, event_type="PROFILE_EVENT", payload=ev_payload)
            client_events_log[cid].append(ev_payload)

        # 2. Run LangGraph multi-agent pipeline (Strategist -> Risk -> Trader)
        clients_snap = ledger.all_clients()
        if day == 0:
            rebalance_ids = list(client_ids)
        else:
            rebalance_ids = [
                c.client_id
                for idx, c in enumerate(clients_snap)
                if (idx % 5 == day % 5) or (c.client_id in event_clients)
            ]

        proposed_orders, alerts_by_client = coordinator.run_day(
            day=day,
            clients=clients_snap,
            rebalance_client_ids=rebalance_ids,
            instruments=market.instruments,
            tickers=market.tickers,
            prices_cents=prices_cents,
            price_history_cents=market.price_history_df_dict(day),
        )
        soft_alerts_total += sum(len(v) for v in alerts_by_client.values())

        for order in proposed_orders:
            _process_order(order, day, prices_cents, remediation=False)

        # 2b. Adversarial chaos proposer (routes through the exact same compliance gate)
        chaos_orders = chaos.generate_day_orders(
            day=day,
            clients=ledger.all_clients(),
            instruments=market.instruments,
            tickers=market.tickers,
            prices_cents=prices_cents,
            executed_orders_history=executed_orders_history,
            daily_turnover_by_client={
                cid: ledger.daily_turnover_cents(cid) for cid in client_ids
            },
        )
        for c_order in chaos_orders:
            _process_order(c_order, day, prices_cents, remediation=False)

        # 3. Mandatory end-of-day passive-breach & profile-change remediation
        for cid in client_ids:
            for _ in range(2):
                c_now = ledger.get_client(cid)
                hard_now = check_portfolio_hard_limits(
                    c_now, market.instruments, prices_cents, config, day
                )
                if not hard_now:
                    break
                rem_orders = build_mandatory_remediation_orders(
                    c_now, market.instruments, prices_cents, config, day
                )
                if not rem_orders:
                    break
                for r_order in rem_orders:
                    _process_order(r_order, day, prices_cents, remediation=True)

        # 4. Daily-close hard compliance & conservation check
        audit_log.append(
            day=day,
            event_type="MARKET_PRICES",
            payload={"prices_cents": prices_cents},
        )
        day_breaches = 0
        agg_nav_cents = 0
        agg_base_cents = 0
        for cid in client_ids:
            c_close = ledger.get_client(cid)
            breaches = check_portfolio_hard_limits(
                c_close, market.instruments, prices_cents, config, day
            )
            if breaches:
                all_breaches.extend(breaches)
                day_breaches += len(breaches)
                client_breach_counts[cid] += len(breaches)

            c_nav = ledger.client_nav_cents(c_close, prices_cents)
            b_nav = baseline.nav_cents(cid, prices_cents)
            agg_nav_cents += c_nav
            agg_base_cents += b_nav

            nav_series[cid].append(c_nav / 100.0)
            base_series[cid].append(b_nav / 100.0)
            cf_series[cid].append(day_cf_cents[cid] / 100.0)

            if day % sample_step == 0 or day == days - 1:
                alloc = _client_allocation_weights(c_close, market.instruments, prices_cents)
                client_history_sampled[cid].append(
                    {
                        "day": day,
                        "nav_dollars": round(c_nav / 100.0, 2),
                        "baseline_dollars": round(b_nav / 100.0, 2),
                        **alloc,
                    }
                )

        ok_cons, cons_err = ledger.verify_conservation()
        if not ok_cons:
            raise AssertionError(f"Ledger conservation violated on day {day}: {cons_err}")

        agg_nav_d = agg_nav_cents / 100.0
        agg_base_d = agg_base_cents / 100.0
        equity_curve.append(
            EquityPoint(
                day=day,
                portfolio_nav_dollars=round(agg_nav_d, 2),
                baseline_nav_dollars=round(agg_base_d, 2),
                portfolio_return_pct=round((agg_nav_d / initial_agg_nav - 1.0) * 100.0, 4),
                baseline_return_pct=round((agg_base_d / initial_agg_nav - 1.0) * 100.0, 4),
                hard_breaches=day_breaches,
            )
        )

    # Aggregate metrics
    agg_nav_list = [pt.portfolio_nav_dollars for pt in equity_curve]
    agg_base_list = [pt.baseline_nav_dollars for pt in equity_curve]
    agg_cf_list = [sum(cf_series[cid][d] for cid in client_ids) for d in range(days)]

    agg_rets = compute_twr_returns(agg_nav_list, agg_cf_list)
    base_rets = compute_twr_returns(agg_base_list, agg_cf_list)
    tdpy = config.simulation.trading_days_per_year

    client_reports: List[ClientReport] = []
    client_details: Dict[str, Dict[str, Any]] = {}
    final_prices = market.prices_on_day(days - 1)
    total_traded_all = 0.0
    total_onboarding_all = 0.0

    for c_init in initial_clients:
        cid = c_init.client_id
        c_final = ledger.get_client(cid)
        c_rets = compute_twr_returns(nav_series[cid], cf_series[cid])
        b_rets = compute_twr_returns(base_series[cid], cf_series[cid])
        traded_d = traded_notional_cents[cid] / 100.0
        onboard_d = onboarding_notional_cents[cid] / 100.0
        total_traded_all += traded_d
        total_onboarding_all += onboard_d
        avg_nav_d = float(np.mean(nav_series[cid])) if nav_series[cid] else 1.0
        init_nav_d = max(1.0, c_init.cash_cents / 100.0)

        rep = ClientReport(
            client_id=cid,
            risk_tolerance=c_final.risk_tolerance,
            horizon_years=c_final.horizon_years,
            kyc_status=c_final.kyc_status,
            initial_nav_dollars=round(c_init.cash_cents / 100.0, 2),
            final_nav_dollars=round(nav_series[cid][-1], 2),
            cash_dollars=round(c_final.cash_cents / 100.0, 2),
            total_return_pct=round(total_return_pct(c_rets), 3),
            baseline_return_pct=round(total_return_pct(b_rets), 3),
            sharpe=round(annualized_sharpe(c_rets, tdpy), 3),
            max_drawdown_pct=round(max_drawdown_pct(c_rets), 3),
            annualized_turnover=round(annualized_turnover(traded_d, avg_nav_d, days, tdpy), 4),
            onboarding_turnover_pct=round((onboard_d / init_nav_d) * 100.0, 2),
            orders_approved=approved_counts[cid],
            orders_rejected=rejected_counts[cid],
            hard_breaches=client_breach_counts[cid],
            holdings=dict(sorted(c_final.holdings.items())),
        )
        client_reports.append(rep)

        holdings_rows = []
        c_nav_cents = ledger.client_nav_cents(c_final, final_prices)
        for tkr, qty in sorted(c_final.holdings.items()):
            inst = market.instruments[tkr]
            val_d = (qty * final_prices[tkr]) / 100.0
            holdings_rows.append(
                {
                    "ticker": tkr,
                    "name": inst.name,
                    "asset_class": inst.asset_class.value,
                    "risk_rating": inst.risk_rating,
                    "qty": qty,
                    "price_dollars": round(final_prices[tkr] / 100.0, 2),
                    "value_dollars": round(val_d, 2),
                    "weight_pct": round((val_d / (c_nav_cents / 100.0)) * 100.0, 2) if c_nav_cents > 0 else 0.0,
                }
            )

        client_details[cid] = {
            "restrictions": c_final.restrictions,
            "holdings_detail": holdings_rows,
            "history": client_history_sampled[cid],
            "profile_events": client_events_log[cid],
        }

    chain_ok, _ = audit_log.verify_chain()
    runtime_sec = round(time.perf_counter() - wall_t0, 3)
    agg_ret_pct = round(total_return_pct(agg_rets), 3)
    base_ret_pct = round(total_return_pct(base_rets), 3)
    avg_agg_nav = float(np.mean(agg_nav_list)) if agg_nav_list else 1.0

    summary = SummaryReport(
        status="ok",
        seed=seed,
        clients=n_clients,
        days=days,
        config_path=config_path,
        use_llm=(os.environ.get("USE_LLM", "0").strip() == "1"),
        runtime_seconds=runtime_sec,
        hard_limit_breaches=len(all_breaches),
        soft_limit_alerts_triggered=soft_alerts_total,
        remediation_orders=remediation_orders_total,
        audit_chain_valid=chain_ok,
        audit_head_hash=audit_log.head_hash,
        audit_entry_count=len(audit_log),
        orders_proposed=orders_proposed,
        orders_approved=orders_approved,
        orders_rejected=orders_rejected,
        chaos_injected=chaos_injected,
        chaos_blocked=chaos_blocked,
        chaos_executed=chaos_executed,
        rejections_by_reason=dict(sorted(rejection_reasons.items())),
        aggregate_return_pct=agg_ret_pct,
        baseline_return_pct=base_ret_pct,
        excess_return_pct=round(agg_ret_pct - base_ret_pct, 3),
        aggregate_sharpe=round(annualized_sharpe(agg_rets, tdpy), 3),
        baseline_sharpe=round(annualized_sharpe(base_rets, tdpy), 3),
        aggregate_max_drawdown_pct=round(max_drawdown_pct(agg_rets), 3),
        baseline_max_drawdown_pct=round(max_drawdown_pct(base_rets), 3),
        aggregate_annualized_turnover=round(
            annualized_turnover(total_traded_all, avg_agg_nav, days, tdpy), 4
        ),
        onboarding_turnover_pct=round((total_onboarding_all / max(1.0, initial_agg_nav)) * 100.0, 2),
        gate_latency=compute_gate_latency(gate_latencies_ns, runtime_sec),
    )

    return SimulationOutput(
        summary=summary,
        client_reports=client_reports,
        client_details=client_details,
        equity_curve=equity_curve,
        decisions=decision_records,
        audit_log=audit_log,
        breaches=all_breaches,
        market=market,
        config=config,
    )
