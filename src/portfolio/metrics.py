"""Quantitative performance, risk, turnover, and gate-latency metrics."""

from __future__ import annotations

from typing import List, Sequence

import numpy as np

from portfolio.models import GateLatencyMetrics


def compute_twr_returns(
    navs: Sequence[float],
    cash_flows: Sequence[float],
) -> np.ndarray:
    """Compute daily time-weighted returns net of external cash flows."""
    if len(navs) < 2:
        return np.array([], dtype=np.float64)
    rets = np.zeros(len(navs) - 1, dtype=np.float64)
    for idx in range(1, len(navs)):
        prev = navs[idx - 1]
        if prev <= 0.0:
            rets[idx - 1] = 0.0
        else:
            rets[idx - 1] = (navs[idx] - cash_flows[idx]) / prev - 1.0
    return rets


def total_return_pct(returns: np.ndarray) -> float:
    if returns.size == 0:
        return 0.0
    return float((np.prod(1.0 + returns) - 1.0) * 100.0)


def annualized_sharpe(returns: np.ndarray, trading_days_per_year: int = 252) -> float:
    if returns.size < 2:
        return 0.0
    std = float(np.std(returns, ddof=1))
    if std <= 1e-12:
        return 0.0
    mean = float(np.mean(returns))
    return float((mean / std) * np.sqrt(float(trading_days_per_year)))


def max_drawdown_pct(returns: np.ndarray) -> float:
    """Return max drawdown as a negative percentage (e.g. -8.7 for -8.7%)."""
    if returns.size == 0:
        return 0.0
    wealth = np.concatenate(([1.0], np.cumprod(1.0 + returns)))
    peaks = np.maximum.accumulate(wealth)
    drawdowns = (wealth - peaks) / np.maximum(peaks, 1e-12)
    return float(np.min(drawdowns) * 100.0)


def annualized_turnover(
    total_traded_notional_dollars: float,
    avg_nav_dollars: float,
    days: int,
    trading_days_per_year: int = 252,
) -> float:
    if avg_nav_dollars <= 0.0 or days <= 0:
        return 0.0
    # Standard one-way annualized turnover = (traded_notional / 2 / avg_nav) * (252 / days)
    return float(((total_traded_notional_dollars / 2.0) / avg_nav_dollars) * (trading_days_per_year / days))


def compute_gate_latency(latencies_ns: List[int], total_wall_seconds: float) -> GateLatencyMetrics:
    if not latencies_ns:
        return GateLatencyMetrics(decisions_per_sec=0.0, p50_us=0.0, p95_us=0.0, p99_us=0.0)
    arr_us = np.array(latencies_ns, dtype=np.float64) / 1_000.0
    total_eval_sec = float(np.sum(latencies_ns)) / 1e9
    denom = max(total_eval_sec, 1e-9)
    return GateLatencyMetrics(
        decisions_per_sec=round(len(latencies_ns) / denom, 1),
        p50_us=round(float(np.percentile(arr_us, 50)), 2),
        p95_us=round(float(np.percentile(arr_us, 95)), 2),
        p99_us=round(float(np.percentile(arr_us, 99)), 2),
    )
