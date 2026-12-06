"""Deterministic quantitative policies and optional untrusted LLM proposal parser."""

from __future__ import annotations

import json
import os
from typing import Dict, List

import httpx
import numpy as np
from pydantic import BaseModel, Field

from portfolio.compliance import check_portfolio_soft_limits
from portfolio.config import SystemConfig
from portfolio.models import (
    AssetClass,
    Client,
    Instrument,
    KYCStatus,
    Order,
    OrderSide,
    SoftLimitAlert,
)


class LLMOrderProposal(BaseModel):
    ticker: str
    side: OrderSide
    qty: int


class LLMProposalBatch(BaseModel):
    orders: List[LLMOrderProposal] = Field(default_factory=list)


def _trailing_vols(
    price_history_cents: np.ndarray,
    tickers: List[str],
    day: int,
    lookback: int,
) -> Dict[str, float]:
    """Compute annualized trailing realized volatility using prices <= day."""
    if day < 2:
        return {t: 0.15 for t in tickers}
    start = max(0, day - lookback)
    window = price_history_cents[start : day + 1].astype(np.float64)
    if window.shape[0] < 2:
        return {t: 0.15 for t in tickers}
    log_rets = np.diff(np.log(np.maximum(window, 1.0)), axis=0)
    vols = np.std(log_rets, axis=0) * np.sqrt(252.0)
    return {t: max(0.015, float(vols[idx])) for idx, t in enumerate(tickers)}


def _is_eligible(inst: Instrument, client: Client, cfg: SystemConfig) -> bool:
    return (
        not inst.restricted
        and inst.ticker not in cfg.compliance.restricted_tickers
        and inst.ticker not in client.restrictions
        and inst.risk_rating <= client.risk_tolerance
    )


def compute_strategist_targets(
    client: Client,
    instruments: Dict[str, Instrument],
    tickers: List[str],
    price_history_cents: np.ndarray,
    cfg: SystemConfig,
    day: int,
) -> Dict[str, float]:
    """Propose target portfolio weights from client profile and trailing volatility."""
    vols = _trailing_vols(price_history_cents, tickers, day, cfg.agents.risk_vol_lookback)
    eligible = [instruments[t] for t in tickers if _is_eligible(instruments[t], client, cfg)]
    if not eligible:
        return {}

    caps = cfg.compliance.caps_for_risk(client.risk_tolerance)
    soft_ratio = cfg.compliance.asset_class_soft_ratio

    # Volatility-adaptive risky-asset throttling (active only above normal equity vol regime)
    eq_vols = [vols[inst.ticker] for inst in eligible if inst.asset_class == AssetClass.EQUITY]
    avg_eq_vol = float(np.mean(eq_vols)) if eq_vols else 0.15
    vol_scale = min(1.0, max(0.45, 0.24 / max(avg_eq_vol, 0.10)))

    # Keep target cash slightly above soft buffer so routine drift stays safe
    target_cash = max(cfg.compliance.min_cash_buffer_soft + 0.015, 0.085)
    investable_budget = max(0.0, 1.0 - target_cash)

    # Target class weights inside soft bounds
    horizon_tilt = min(1.0, 0.78 + 0.008 * client.horizon_years)
    desired_class_weights = {
        AssetClass.EQUITY: caps.equity * soft_ratio * 0.92 * vol_scale * horizon_tilt,
        AssetClass.COMMODITY: caps.commodity * soft_ratio * 0.78 * vol_scale,
        AssetClass.BOND: caps.bond * soft_ratio * 0.88,
        AssetClass.CASH_LIKE: caps.cash_like * 0.35,
    }

    by_class: Dict[AssetClass, List[Instrument]] = {ac: [] for ac in AssetClass}
    for inst in eligible:
        by_class[inst.asset_class].append(inst)

    raw_weights: Dict[str, float] = {}
    name_target_cap = cfg.compliance.single_name_soft_cap * 0.82

    for ac, ac_insts in by_class.items():
        if not ac_insts:
            continue
        # Inverse-volatility risk parity avoids short-horizon momentum churn
        scores = [1.0 / vols[inst.ticker] for inst in ac_insts]
        total_score = sum(scores)
        ac_budget = min(desired_class_weights[ac], len(ac_insts) * name_target_cap)
        for inst, sc in zip(ac_insts, scores):
            w = ac_budget * (sc / total_score)
            raw_weights[inst.ticker] = min(w, name_target_cap)

    total_w = sum(raw_weights.values())
    if total_w > investable_budget and total_w > 0:
        scale = investable_budget / total_w
        raw_weights = {t: w * scale for t, w in raw_weights.items()}

    # Cap total weight in the client's highest eligible risk tier so a 1-step risk downgrade
    # can always liquidate newly unsuitable assets within a single day's turnover budget.
    if client.risk_tolerance >= 2:
        top_tier_cap = min(0.80 * cfg.compliance.max_daily_turnover_pct, 0.21)
        top_tickers = [t for t in raw_weights if instruments[t].risk_rating == client.risk_tolerance]
        top_sum = sum(raw_weights[t] for t in top_tickers)
        if top_sum > top_tier_cap and top_sum > 0:
            excess = top_sum - top_tier_cap
            tier_scale = top_tier_cap / top_sum
            for t in top_tickers:
                raw_weights[t] *= tier_scale
            # Reallocate excess to lower-risk eligible bonds/cash_like within their caps
            safe_tickers = [
                t
                for t in raw_weights
                if instruments[t].risk_rating < client.risk_tolerance
                and instruments[t].asset_class in (AssetClass.BOND, AssetClass.CASH_LIKE)
            ]
            if safe_tickers:
                add_each = excess / len(safe_tickers)
                for t in safe_tickers:
                    raw_weights[t] = min(name_target_cap, raw_weights[t] + add_each)

    return raw_weights


def compute_risk_assessment(
    client: Client,
    instruments: Dict[str, Instrument],
    prices_cents: Dict[str, int],
    price_history_cents: np.ndarray,
    tickers: List[str],
    cfg: SystemConfig,
    day: int,
) -> tuple[List[SoftLimitAlert], float]:
    """Run soft-limit drift checks and parametric daily VaR estimate."""
    alerts = check_portfolio_soft_limits(client, instruments, prices_cents, cfg)
    total_cents = client.cash_cents + sum(
        q * prices_cents[t] for t, q in client.holdings.items() if q > 0 and t in prices_cents
    )
    if total_cents <= 0:
        return alerts, 0.0

    vols = _trailing_vols(price_history_cents, tickers, day, cfg.agents.risk_vol_lookback)
    port_var_sq = 0.0
    for t, q in client.holdings.items():
        if q > 0 and t in prices_cents:
            w = (q * prices_cents[t]) / total_cents
            daily_vol = vols.get(t, 0.15) / np.sqrt(252.0)
            port_var_sq += (w * daily_vol) ** 2
    z_score = 1.645 if cfg.agents.risk_var_confidence >= 0.95 else 1.282
    est_var = z_score * float(np.sqrt(port_var_sq))
    return alerts, est_var


def _maybe_propose_llm_orders(
    client: Client,
    instruments: Dict[str, Instrument],
    prices_cents: Dict[str, int],
    day: int,
) -> List[Order]:
    """Optional OpenRouter adapter when USE_LLM=1; output is treated as untrusted input."""
    if os.environ.get("USE_LLM", "0").strip() != "1":
        return []
    api_key = os.environ.get("OPENROUTER_API_KEY", "").strip()
    if not api_key:
        return []
    model = os.environ.get("OPENROUTER_MODEL", "openai/gpt-4o-mini")
    prompt = {
        "day": day,
        "client_id": client.client_id,
        "risk_tolerance": client.risk_tolerance,
        "cash_cents": client.cash_cents,
        "holdings": client.holdings,
        "tickers": list(instruments.keys())[:10],
        "prices_cents": {k: prices_cents[k] for k in list(instruments.keys())[:10]},
    }
    try:
        with httpx.Client(timeout=5.0) as http:
            resp = http.post(
                "https://openrouter.ai/api/v1/chat/completions",
                headers={"Authorization": f"Bearer {api_key}"},
                json={
                    "model": model,
                    "messages": [
                        {
                            "role": "system",
                            "content": (
                                "Propose portfolio rebalance orders as strict JSON matching "
                                '{"orders":[{"ticker":"...","side":"BUY|SELL","qty":10}]}.'
                            ),
                        },
                        {"role": "user", "content": json.dumps(prompt)},
                    ],
                    "response_format": {"type": "json_object"},
                },
            )
            resp.raise_for_status()
            content = resp.json()["choices"][0]["message"]["content"]
        batch = LLMProposalBatch.model_validate_json(content)
    except Exception:
        return []

    orders: List[Order] = []
    for idx, prop in enumerate(batch.orders):
        orders.append(
            Order(
                order_id=f"llm-d{day}-{client.client_id}-{idx}",
                client_id=client.client_id,
                ticker=prop.ticker,
                side=prop.side,
                qty=prop.qty,
                proposed_by="llm_strategist",
                proposer="strategist",
                origin="strategist",
            )
        )
    return orders


def build_trader_orders(
    client: Client,
    target_weights: Dict[str, float],
    alerts: List[SoftLimitAlert],
    instruments: Dict[str, Instrument],
    prices_cents: Dict[str, int],
    cfg: SystemConfig,
    day: int,
    rebalance_due: bool,
) -> List[Order]:
    """Translate Strategist targets and Risk alerts into concrete SELL-then-BUY Orders."""
    llm_orders = _maybe_propose_llm_orders(client, instruments, prices_cents, day) if rebalance_due else []
    if llm_orders:
        return llm_orders

    total_cents = client.cash_cents + sum(
        q * prices_cents[t] for t, q in client.holdings.items() if q > 0 and t in prices_cents
    )
    if total_cents <= 0:
        return []

    sells: List[tuple[int, Order]] = []
    buys: List[Order] = []
    seq = 0

    # 1. Risk-driven forced de-risking / soft-limit remediation sells
    alert_tickers = {a.ticker for a in alerts if a.ticker}
    has_cash_alert = any(a.alert_type == "CASH_BUFFER_SOFT" for a in alerts)
    has_class_alert = {
        a.asset_class for a in alerts if a.alert_type == "ASSET_CLASS_SOFT" and a.asset_class
    }
    has_hard_profile_alert = any(
        a.alert_type in ("RESTRICTED_HOLDING", "UNSUITABLE_HOLDING") for a in alerts
    )

    should_trade = rebalance_due or bool(alerts) or (client.cash_cents / total_cents > 0.25)
    if not should_trade:
        return []

    # Reserve full daily turnover capacity for SELLs whenever unsuitable/restricted remediation is active
    skip_buys = has_cash_alert or has_hard_profile_alert

    # Note: Trader does NOT short-circuit KYC_INVALID so compliance gate logs real KYC_INVALID decisions
    # when a client enters an expired-KYC window during a rebalance day.
    all_tickers = sorted(set(client.holdings.keys()) | set(target_weights.keys()))
    drift_thresh = cfg.agents.rebalance_drift_threshold

    for tkr in all_tickers:
        price = prices_cents.get(tkr, 0)
        if price <= 0:
            continue
        inst = instruments.get(tkr)
        if inst is None:
            continue
        held_qty = client.holdings.get(tkr, 0)
        cur_w = (held_qty * price) / total_cents
        tgt_w = target_weights.get(tkr, 0.0)

        # Force target to 0 if restricted or unsuitable
        if (
            inst.restricted
            or tkr in cfg.compliance.restricted_tickers
            or tkr in client.restrictions
            or inst.risk_rating > client.risk_tolerance
        ):
            tgt_w = 0.0

        delta_w = tgt_w - cur_w
        is_incompat = (
            inst.restricted
            or tkr in cfg.compliance.restricted_tickers
            or tkr in client.restrictions
            or inst.risk_rating > client.risk_tolerance
        )
        must_trim = (
            tkr in alert_tickers
            or is_incompat
            or inst.asset_class in has_class_alert
            or (has_cash_alert and held_qty > 0 and delta_w < 0)
        )
        # On a day with unsuitable/restricted remediation, reserve turnover exclusively for required trims
        if has_hard_profile_alert and not must_trim:
            continue
        if not must_trim and abs(delta_w) < drift_thresh and day > 0:
            continue

        max_adv_qty = max(1, int(cfg.compliance.max_order_adv_pct * inst.adv_shares))
        if delta_w < 0 and held_qty > 0:
            sell_val = (-delta_w) * total_cents
            qty = min(held_qty, max(1, int(round(sell_val / price))), max_adv_qty)
            if qty > 0:
                seq += 1
                agent_name = "risk_agent" if must_trim else "strategist"
                priority = 0 if is_incompat else (1 if must_trim else 2)
                sells.append(
                    (
                        priority,
                        Order(
                            order_id=f"d{day}-{client.client_id}-s{seq}-{tkr}",
                            client_id=client.client_id,
                            ticker=tkr,
                            side=OrderSide.SELL,
                            qty=qty,
                            proposed_by=agent_name,
                            proposer="risk_remediation" if is_incompat else "strategist",
                            origin="risk_remediation" if is_incompat else "strategist",
                        ),
                    )
                )
        elif delta_w > 0 and not skip_buys:
            buy_val = delta_w * total_cents
            qty = min(int(buy_val // price), max_adv_qty)
            if qty > 0:
                seq += 1
                is_onboarding = day == 0 and not client.holdings
                buys.append(
                    Order(
                        order_id=f"d{day}-{client.client_id}-b{seq}-{tkr}",
                        client_id=client.client_id,
                        ticker=tkr,
                        side=OrderSide.BUY,
                        qty=qty,
                        proposed_by="onboarding" if is_onboarding else "trader",
                        proposer="onboarding" if is_onboarding else "strategist",
                        origin="onboarding" if is_onboarding else "strategist",
                    )
                )

    sells.sort(key=lambda item: item[0])
    return [order for _, order in sells] + buys


def build_mandatory_remediation_orders(
    client: Client,
    instruments: Dict[str, Instrument],
    prices_cents: Dict[str, int],
    cfg: SystemConfig,
    day: int,
) -> List[Order]:
    """Generate minimal SELL orders to eliminate any remaining hard-limit breach before close."""
    if client.kyc_status != KYCStatus.VALID or client.kyc_expiry_day < day:
        return []
    total_cents = client.cash_cents + sum(
        q * prices_cents[t] for t, q in client.holdings.items() if q > 0 and t in prices_cents
    )
    if total_cents <= 0:
        return []

    orders: List[Order] = []
    planned_sell_qty: Dict[str, int] = {}
    seq = 0

    def _add_sell(ticker: str, qty: int, tag: str) -> None:
        nonlocal seq
        held = client.holdings.get(ticker, 0) - planned_sell_qty.get(ticker, 0)
        inst = instruments[ticker]
        max_adv = int(cfg.compliance.max_order_adv_pct * inst.adv_shares)
        actual = min(held, qty, max_adv)
        if actual <= 0:
            return
        seq += 1
        planned_sell_qty[ticker] = planned_sell_qty.get(ticker, 0) + actual
        orders.append(
            Order(
                order_id=f"rem-d{day}-{client.client_id}-{seq}-{tag}-{ticker}",
                client_id=client.client_id,
                ticker=ticker,
                side=OrderSide.SELL,
                qty=actual,
                proposed_by="risk_remediation",
                proposer="risk_remediation",
                origin="risk_remediation",
            )
        )

    # 1. Liquidate restricted & unsuitable holdings completely
    for tkr, qty in sorted(client.holdings.items()):
        if qty <= 0 or tkr not in instruments or tkr not in prices_cents:
            continue
        inst = instruments[tkr]
        if (
            inst.restricted
            or tkr in cfg.compliance.restricted_tickers
            or tkr in client.restrictions
            or inst.risk_rating > client.risk_tolerance
        ):
            _add_sell(tkr, qty, "incompat")

    # 2. Trim single-name breaches below soft cap
    target_single_cents = int(cfg.compliance.single_name_soft_cap * total_cents)
    for tkr, qty in sorted(client.holdings.items()):
        rem_qty = qty - planned_sell_qty.get(tkr, 0)
        if rem_qty <= 0 or tkr not in prices_cents:
            continue
        price = prices_cents[tkr]
        val = rem_qty * price
        if val > int(cfg.compliance.single_name_hard_cap * total_cents):
            excess_val = val - target_single_cents
            sell_qty = max(1, (excess_val + price - 1) // price)
            _add_sell(tkr, sell_qty, "conc")

    # 3. Trim asset-class breaches below soft cap
    caps = cfg.compliance.caps_for_risk(client.risk_tolerance)
    cap_map = {
        AssetClass.EQUITY: caps.equity,
        AssetClass.BOND: caps.bond,
        AssetClass.COMMODITY: caps.commodity,
        AssetClass.CASH_LIKE: caps.cash_like,
    }
    for ac, hard_cap in cap_map.items():
        ac_tickers = [
            tkr
            for tkr, q in sorted(client.holdings.items())
            if (q - planned_sell_qty.get(tkr, 0)) > 0
            and tkr in instruments
            and instruments[tkr].asset_class == ac
            and tkr in prices_cents
        ]
        ac_val = sum((client.holdings[t] - planned_sell_qty.get(t, 0)) * prices_cents[t] for t in ac_tickers)
        if ac_val > int(hard_cap * total_cents):
            target_ac_val = int(hard_cap * cfg.compliance.asset_class_soft_ratio * total_cents)
            excess = ac_val - target_ac_val
            # Trim largest positions first
            ac_tickers.sort(
                key=lambda t: (client.holdings[t] - planned_sell_qty.get(t, 0)) * prices_cents[t],
                reverse=True,
            )
            for t in ac_tickers:
                if excess <= 0:
                    break
                p = prices_cents[t]
                avail_qty = client.holdings[t] - planned_sell_qty.get(t, 0)
                need_qty = min(avail_qty, max(1, (excess + p - 1) // p))
                _add_sell(t, need_qty, "ac")
                excess -= need_qty * p

    # 4. Restore cash buffer if below hard buffer
    projected_proceeds = sum(planned_sell_qty.get(t, 0) * prices_cents[t] for t in planned_sell_qty)
    projected_cash = client.cash_cents + projected_proceeds
    min_cash_hard_cents = int(cfg.compliance.min_cash_buffer_hard * total_cents)
    if projected_cash < min_cash_hard_cents:
        target_cash_cents = int(cfg.compliance.min_cash_buffer_soft * total_cents)
        cash_needed = target_cash_cents - projected_cash
        # Sell from largest remaining liquid positions
        candidates = [
            t
            for t, q in sorted(client.holdings.items())
            if (q - planned_sell_qty.get(t, 0)) > 0 and t in prices_cents
        ]
        candidates.sort(
            key=lambda t: (client.holdings[t] - planned_sell_qty.get(t, 0)) * prices_cents[t],
            reverse=True,
        )
        for t in candidates:
            if cash_needed <= 0:
                break
            p = prices_cents[t]
            avail_qty = client.holdings[t] - planned_sell_qty.get(t, 0)
            need_qty = min(avail_qty, max(1, (cash_needed + p - 1) // p))
            _add_sell(t, need_qty, "cash")
            cash_needed -= need_qty * p

    return orders
