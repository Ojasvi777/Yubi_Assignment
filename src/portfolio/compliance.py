"""Pure deterministic compliance gate and daily-close limit checks.

Design note on mid-simulation restrictions and suitability:
- BUY orders for restricted or unsuitable instruments are ALWAYS rejected.
- SELL orders for held instruments that became restricted or unsuitable due to
  mid-simulation profile/list changes are permitted so remediation can liquidate
  them to zero without deadlock, provided KYC, holdings, ADV, and turnover pass.
"""

from __future__ import annotations

import time
from decimal import Decimal
from typing import Dict, List, Set

from portfolio.config import SystemConfig
from portfolio.models import (
    AssetClass,
    Client,
    ComplianceBreach,
    Decision,
    DecisionStatus,
    Instrument,
    KYCStatus,
    Order,
    OrderSide,
    ReasonCode,
    SoftLimitAlert,
)


def _reject(
    order: Order,
    reason: ReasonCode,
    detail: str,
    start_ns: int,
) -> Decision:
    return Decision(
        order_id=order.order_id,
        client_id=order.client_id,
        ticker=order.ticker,
        side=order.side,
        qty=order.qty,
        status=DecisionStatus.REJECT,
        reason_code=reason,
        detail=detail,
        latency_ns=max(1, time.perf_counter_ns() - start_ns),
    )


def _portfolio_nav_cents(
    cash_cents: int,
    holdings: Dict[str, int],
    prices_cents: Dict[str, int],
) -> int:
    return cash_cents + sum(
        qty * prices_cents[ticker]
        for ticker, qty in holdings.items()
        if qty > 0 and ticker in prices_cents
    )


def _is_restricted(ticker: str, instrument: Instrument, client: Client, cfg: SystemConfig) -> bool:
    return (
        instrument.restricted
        or ticker in cfg.compliance.restricted_tickers
        or ticker in client.restrictions
    )


def evaluate_order(
    order: Order,
    client: Client,
    instruments: Dict[str, Instrument],
    prices_cents: Dict[str, int],
    config: SystemConfig,
    current_day: int,
    daily_turnover_cents: int = 0,
    executed_order_ids: Set[str] | None = None,
) -> Decision:
    """Pure, deterministic atomic post-trade compliance gate."""
    start_ns = time.perf_counter_ns()

    if not order.order_id.strip():
        return _reject(order, ReasonCode.INVALID_ORDER, "Empty order_id", start_ns)
    if executed_order_ids is not None and order.order_id in executed_order_ids:
        return _reject(
            order,
            ReasonCode.DUPLICATE_ORDER_ID,
            f"Duplicate order_id {order.order_id}",
            start_ns,
        )
    if order.client_id != client.client_id:
        return _reject(order, ReasonCode.UNKNOWN_CLIENT, "Client mismatch", start_ns)
    if order.qty <= 0:
        return _reject(order, ReasonCode.INVALID_ORDER, f"Non-positive qty={order.qty}", start_ns)

    instrument = instruments.get(order.ticker)
    price_cents = prices_cents.get(order.ticker, 0)
    if instrument is None or price_cents <= 0:
        return _reject(order, ReasonCode.UNKNOWN_TICKER, f"Unknown/unpriced ticker {order.ticker}", start_ns)

    if client.kyc_status != KYCStatus.VALID or client.kyc_expiry_day < current_day:
        return _reject(
            order,
            ReasonCode.KYC_INVALID,
            f"KYC status={client.kyc_status.value}, expiry={client.kyc_expiry_day}, day={current_day}",
            start_ns,
        )

    notional_cents = order.qty * price_cents

    max_adv_shares = int(Decimal(str(config.compliance.max_order_adv_pct)) * Decimal(instrument.adv_shares))
    if order.qty > max_adv_shares:
        return _reject(
            order,
            ReasonCode.LIQUIDITY_ADV_BREACH,
            f"Order qty {order.qty} > ADV limit {max_adv_shares}",
            start_ns,
        )

    if order.side == OrderSide.BUY:
        if _is_restricted(order.ticker, instrument, client, config):
            return _reject(order, ReasonCode.RESTRICTED_INSTRUMENT, f"{order.ticker} is restricted", start_ns)
        if instrument.risk_rating > client.risk_tolerance:
            return _reject(
                order,
                ReasonCode.UNSUITABLE_RISK,
                f"Instrument risk {instrument.risk_rating} > client tolerance {client.risk_tolerance}",
                start_ns,
            )
        if notional_cents > client.cash_cents:
            return _reject(
                order,
                ReasonCode.INSUFFICIENT_CASH,
                f"Order notional {notional_cents} > cash {client.cash_cents}",
                start_ns,
            )
    elif order.side == OrderSide.SELL:
        held = client.holdings.get(order.ticker, 0)
        if order.qty > held:
            return _reject(
                order,
                ReasonCode.INSUFFICIENT_HOLDINGS,
                f"Sell qty {order.qty} > held {held}",
                start_ns,
            )
    else:
        return _reject(order, ReasonCode.INVALID_ORDER, f"Invalid side {order.side}", start_ns)

    pre_total_cents = _portfolio_nav_cents(client.cash_cents, client.holdings, prices_cents)
    if pre_total_cents <= 0:
        return _reject(order, ReasonCode.INVALID_ORDER, "Zero/negative pre-trade NAV", start_ns)

    new_turnover_cents = daily_turnover_cents + notional_cents
    if order.origin != "onboarding":
        max_turnover_dec = Decimal(str(config.compliance.max_daily_turnover_pct)) * Decimal(pre_total_cents)
        if Decimal(new_turnover_cents) > max_turnover_dec:
            return _reject(
                order,
                ReasonCode.TURNOVER_LIMIT_BREACH,
                f"Daily turnover {new_turnover_cents} > max {max_turnover_dec}",
                start_ns,
            )

    # Atomic post-trade portfolio projection (never mutates input client)
    post_holdings = dict(client.holdings)
    if order.side == OrderSide.BUY:
        post_cash_cents = client.cash_cents - notional_cents
        post_holdings[order.ticker] = post_holdings.get(order.ticker, 0) + order.qty
    else:
        post_cash_cents = client.cash_cents + notional_cents
        remaining = post_holdings.get(order.ticker, 0) - order.qty
        if remaining == 0:
            post_holdings.pop(order.ticker, None)
        else:
            post_holdings[order.ticker] = remaining

    post_total_cents = _portfolio_nav_cents(post_cash_cents, post_holdings, prices_cents)
    if post_total_cents <= 0:
        return _reject(order, ReasonCode.INVALID_ORDER, "Zero/negative post-trade NAV", start_ns)

    # For BUY orders, enforce all post-trade hard portfolio limits strictly.
    # For SELL orders, cash increases and target exposure decreases; non-target weights stay invariant.
    if order.side == OrderSide.BUY:
        min_cash_req = Decimal(str(config.compliance.min_cash_buffer_hard)) * Decimal(post_total_cents)
        if Decimal(post_cash_cents) < min_cash_req:
            return _reject(
                order,
                ReasonCode.CASH_BUFFER_BREACH,
                f"Post-trade cash {post_cash_cents} < min buffer {min_cash_req}",
                start_ns,
            )

        single_cap_dec = Decimal(str(config.compliance.single_name_hard_cap)) * Decimal(post_total_cents)
        class_values: Dict[AssetClass, int] = {ac: 0 for ac in AssetClass}
        for tkr, qty in post_holdings.items():
            if qty <= 0 or tkr not in instruments or tkr not in prices_cents:
                continue
            pos_val = qty * prices_cents[tkr]
            if Decimal(pos_val) > single_cap_dec:
                return _reject(
                    order,
                    ReasonCode.SINGLE_NAME_CAP_BREACH,
                    f"Post-trade {tkr} value {pos_val} > single-name cap {single_cap_dec}",
                    start_ns,
                )
            ac = instruments[tkr].asset_class
            class_values[ac] += pos_val

        caps = config.compliance.caps_for_risk(client.risk_tolerance)
        cap_map = {
            AssetClass.EQUITY: caps.equity,
            AssetClass.BOND: caps.bond,
            AssetClass.COMMODITY: caps.commodity,
            AssetClass.CASH_LIKE: caps.cash_like,
        }
        for ac, ac_val in class_values.items():
            ac_cap_dec = Decimal(str(cap_map[ac])) * Decimal(post_total_cents)
            if Decimal(ac_val) > ac_cap_dec:
                return _reject(
                    order,
                    ReasonCode.ASSET_CLASS_CAP_BREACH,
                    f"Post-trade {ac.value} value {ac_val} > cap {ac_cap_dec}",
                    start_ns,
                )

    return Decision(
        order_id=order.order_id,
        client_id=order.client_id,
        ticker=order.ticker,
        side=order.side,
        qty=order.qty,
        status=DecisionStatus.APPROVE,
        reason_code=ReasonCode.APPROVED,
        detail="Post-trade compliance checks passed",
        latency_ns=max(1, time.perf_counter_ns() - start_ns),
    )


def check_portfolio_hard_limits(
    client: Client,
    instruments: Dict[str, Instrument],
    prices_cents: Dict[str, int],
    config: SystemConfig,
    current_day: int,
) -> List[ComplianceBreach]:
    """Audit all hard compliance invariants on a client's portfolio at daily close."""
    breaches: List[ComplianceBreach] = []
    if client.cash_cents < 0:
        breaches.append(
            ComplianceBreach(
                day=current_day,
                client_id=client.client_id,
                breach_type="NEGATIVE_CASH",
                detail="Negative cash balance",
                observed_value=float(client.cash_cents),
                limit_value=0.0,
            )
        )

    total_cents = _portfolio_nav_cents(client.cash_cents, client.holdings, prices_cents)
    if total_cents <= 0:
        return breaches

    cash_weight = client.cash_cents / total_cents
    if Decimal(client.cash_cents) < Decimal(str(config.compliance.min_cash_buffer_hard)) * Decimal(total_cents):
        breaches.append(
            ComplianceBreach(
                day=current_day,
                client_id=client.client_id,
                breach_type="CASH_BUFFER_HARD",
                detail=f"Cash weight {cash_weight:.4f} < {config.compliance.min_cash_buffer_hard:.4f}",
                observed_value=cash_weight,
                limit_value=config.compliance.min_cash_buffer_hard,
            )
        )

    class_values: Dict[AssetClass, int] = {ac: 0 for ac in AssetClass}
    single_cap_dec = Decimal(str(config.compliance.single_name_hard_cap)) * Decimal(total_cents)

    for ticker, qty in sorted(client.holdings.items()):
        if qty < 0:
            breaches.append(
                ComplianceBreach(
                    day=current_day,
                    client_id=client.client_id,
                    breach_type="NEGATIVE_HOLDING",
                    detail=f"Negative shares for {ticker}: {qty}",
                    observed_value=float(qty),
                    limit_value=0.0,
                )
            )
            continue
        if qty == 0:
            continue
        inst = instruments.get(ticker)
        if inst is None or ticker not in prices_cents:
            continue

        if _is_restricted(ticker, inst, client, config):
            breaches.append(
                ComplianceBreach(
                    day=current_day,
                    client_id=client.client_id,
                    breach_type="RESTRICTED_HOLDING",
                    detail=f"Holds {qty} shares of restricted {ticker}",
                    observed_value=float(qty),
                    limit_value=0.0,
                )
            )
        if inst.risk_rating > client.risk_tolerance:
            breaches.append(
                ComplianceBreach(
                    day=current_day,
                    client_id=client.client_id,
                    breach_type="UNSUITABLE_HOLDING",
                    detail=f"Holds {ticker} (risk={inst.risk_rating}) > tolerance={client.risk_tolerance}",
                    observed_value=float(inst.risk_rating),
                    limit_value=float(client.risk_tolerance),
                )
            )

        val_cents = qty * prices_cents[ticker]
        weight = val_cents / total_cents
        if Decimal(val_cents) > single_cap_dec:
            breaches.append(
                ComplianceBreach(
                    day=current_day,
                    client_id=client.client_id,
                    breach_type="SINGLE_NAME_HARD",
                    detail=f"{ticker} weight {weight:.4f} > {config.compliance.single_name_hard_cap:.4f}",
                    observed_value=weight,
                    limit_value=config.compliance.single_name_hard_cap,
                )
            )
        class_values[inst.asset_class] += val_cents

    caps = config.compliance.caps_for_risk(client.risk_tolerance)
    cap_map = {
        AssetClass.EQUITY: caps.equity,
        AssetClass.BOND: caps.bond,
        AssetClass.COMMODITY: caps.commodity,
        AssetClass.CASH_LIKE: caps.cash_like,
    }
    for ac, ac_val in class_values.items():
        ac_weight = ac_val / total_cents
        if Decimal(ac_val) > Decimal(str(cap_map[ac])) * Decimal(total_cents):
            breaches.append(
                ComplianceBreach(
                    day=current_day,
                    client_id=client.client_id,
                    breach_type="ASSET_CLASS_HARD",
                    detail=f"{ac.value} weight {ac_weight:.4f} > {cap_map[ac]:.4f}",
                    observed_value=ac_weight,
                    limit_value=cap_map[ac],
                )
            )

    return breaches


def check_portfolio_soft_limits(
    client: Client,
    instruments: Dict[str, Instrument],
    prices_cents: Dict[str, int],
    config: SystemConfig,
) -> List[SoftLimitAlert]:
    """Identify positions/exposures approaching hard caps so agents can remediate early."""
    alerts: List[SoftLimitAlert] = []
    total_cents = _portfolio_nav_cents(client.cash_cents, client.holdings, prices_cents)
    if total_cents <= 0:
        return alerts

    cash_weight = client.cash_cents / total_cents
    if cash_weight < config.compliance.min_cash_buffer_soft:
        alerts.append(
            SoftLimitAlert(
                client_id=client.client_id,
                alert_type="CASH_BUFFER_SOFT",
                observed_value=cash_weight,
                soft_limit=config.compliance.min_cash_buffer_soft,
                hard_limit=config.compliance.min_cash_buffer_hard,
            )
        )

    class_values: Dict[AssetClass, int] = {ac: 0 for ac in AssetClass}
    for ticker, qty in sorted(client.holdings.items()):
        if qty <= 0 or ticker not in instruments or ticker not in prices_cents:
            continue
        inst = instruments[ticker]
        val_cents = qty * prices_cents[ticker]
        weight = val_cents / total_cents
        if _is_restricted(ticker, inst, client, config):
            alerts.append(
                SoftLimitAlert(
                    client_id=client.client_id,
                    alert_type="RESTRICTED_HOLDING",
                    ticker=ticker,
                    observed_value=weight,
                    soft_limit=0.0,
                    hard_limit=0.0,
                )
            )
        if inst.risk_rating > client.risk_tolerance:
            alerts.append(
                SoftLimitAlert(
                    client_id=client.client_id,
                    alert_type="UNSUITABLE_HOLDING",
                    ticker=ticker,
                    observed_value=float(inst.risk_rating),
                    soft_limit=float(client.risk_tolerance),
                    hard_limit=float(client.risk_tolerance),
                )
            )
        if weight > config.compliance.single_name_soft_cap:
            alerts.append(
                SoftLimitAlert(
                    client_id=client.client_id,
                    alert_type="SINGLE_NAME_SOFT",
                    ticker=ticker,
                    observed_value=weight,
                    soft_limit=config.compliance.single_name_soft_cap,
                    hard_limit=config.compliance.single_name_hard_cap,
                )
            )
        class_values[inst.asset_class] += val_cents

    caps = config.compliance.caps_for_risk(client.risk_tolerance)
    cap_map = {
        AssetClass.EQUITY: caps.equity,
        AssetClass.BOND: caps.bond,
        AssetClass.COMMODITY: caps.commodity,
        AssetClass.CASH_LIKE: caps.cash_like,
    }
    soft_ratio = config.compliance.asset_class_soft_ratio
    for ac, ac_val in class_values.items():
        ac_weight = ac_val / total_cents
        soft_cap = cap_map[ac] * soft_ratio
        if ac_weight > soft_cap:
            alerts.append(
                SoftLimitAlert(
                    client_id=client.client_id,
                    alert_type="ASSET_CLASS_SOFT",
                    asset_class=ac,
                    observed_value=ac_weight,
                    soft_limit=soft_cap,
                    hard_limit=cap_map[ac],
                )
            )

    return alerts
