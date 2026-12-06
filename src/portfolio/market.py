"""Seeded correlated multi-asset market simulator with Cholesky GBM and crash regime."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List

import numpy as np

from portfolio.config import MarketConfig
from portfolio.models import AssetClass, Instrument


@dataclass(frozen=True)
class MarketSimulation:
    instruments: Dict[str, Instrument]
    tickers: List[str]
    prices_cents: np.ndarray  # shape: (days + 1, n_instruments), int64
    correlation_matrix: np.ndarray  # shape: (n_instruments, n_instruments)
    crash_start_day: int
    crash_end_day: int

    def prices_on_day(self, day: int) -> Dict[str, int]:
        row = self.prices_cents[day]
        return {ticker: int(row[idx]) for idx, ticker in enumerate(self.tickers)}

    def price_history_df_dict(self, up_to_day: int) -> np.ndarray:
        return self.prices_cents[: up_to_day + 1]


_EQUITY_NAMES = [
    ("EQ_US_CORE", "US Core Equity"),
    ("EQ_TECH_GR", "Tech Growth Leaders"),
    ("EQ_FIN_VAL", "Financial Value"),
    ("EQ_HLTH_DF", "Healthcare Defensive"),
    ("EQ_IND_CYC", "Industrial Cyclicals"),
    ("EQ_CONS_ST", "Consumer Staples"),
    ("EQ_EM_MKT", "Emerging Markets"),
    ("EQ_SM_CAP", "Small Cap Alpha"),
    ("EQ_CLEAN_EN", "Clean Energy"),
    ("EQ_SPEC_AI", "Speculative AI"),
    ("EQ_BIOTECH", "Frontier Biotech"),
    ("EQ_GLOBAL", "Global Developed Equity"),
]

_BOND_NAMES = [
    ("BND_TREAS_S", "Short US Treasury"),
    ("BND_GOVT_M", "Intermediate Govt Bond"),
    ("BND_IG_CORP", "Investment Grade Corp"),
    ("BND_MUNI", "Municipal Bond"),
    ("BND_TIPS", "Inflation Protected Bond"),
    ("BND_HY_CORP", "High Yield Credit"),
]

_COMMODITY_NAMES = [
    ("CMD_GOLD", "Gold Bullion"),
    ("CMD_ENERGY", "Broad Energy Basket"),
    ("CMD_AGRI", "Agriculture Index"),
    ("CMD_METALS", "Industrial Metals"),
]

_CASH_LIKE_NAMES = [
    ("CSH_TBILL", "3M T-Bill ETF"),
    ("CSH_MMKT", "Prime Money Market"),
    ("CSH_ULTRA", "Ultra-Short Liquidity"),
]


def build_universe(n_instruments: int, seed: int) -> List[Instrument]:
    """Generate a parametric multi-asset instrument universe from seed."""
    rng = np.random.default_rng(seed + 101)
    # Allocate counts across asset classes proportionally (always >= 1 each)
    n_cash = max(2, round(n_instruments * 0.10))
    n_comm = max(2, round(n_instruments * 0.15))
    n_bond = max(5, round(n_instruments * 0.25))
    n_eq = max(4, n_instruments - n_cash - n_comm - n_bond)
    while n_eq + n_bond + n_comm + n_cash > n_instruments and n_eq > 2:
        n_eq -= 1
    while n_eq + n_bond + n_comm + n_cash < n_instruments:
        n_eq += 1

    instruments: List[Instrument] = []

    # Bonds: mostly risk 1 so conservative clients can diversify safely
    for i in range(n_bond):
        tkr, nm = _BOND_NAMES[i] if i < len(_BOND_NAMES) else (f"BND_{i+1:02d}", f"Bond Fund {i+1}")
        risk = 1 if i < max(4, n_bond - 1) else 2
        instruments.append(
            Instrument(
                ticker=tkr,
                name=nm,
                asset_class=AssetClass.BOND,
                risk_rating=risk,
                adv_shares=int(rng.integers(250_000, 750_000)),
                initial_price_cents=int(rng.integers(8_000, 12_500)),
                annual_drift=float(0.035 + 0.01 * (risk - 1) + rng.uniform(-0.004, 0.004)),
                annual_vol=float(0.045 + 0.025 * (risk - 1) + rng.uniform(-0.005, 0.005)),
            )
        )

    # Cash-like: risk 1, ultra-low vol
    for i in range(n_cash):
        tkr, nm = _CASH_LIKE_NAMES[i] if i < len(_CASH_LIKE_NAMES) else (f"CSH_{i+1:02d}", f"Liquidity Fund {i+1}")
        instruments.append(
            Instrument(
                ticker=tkr,
                name=nm,
                asset_class=AssetClass.CASH_LIKE,
                risk_rating=1,
                adv_shares=int(rng.integers(500_000, 1_500_000)),
                initial_price_cents=int(rng.integers(9_800, 10_200)),
                annual_drift=float(0.028 + rng.uniform(0.0, 0.008)),
                annual_vol=float(0.010 + rng.uniform(0.0, 0.008)),
            )
        )

    # Equities: span risk ratings 2..5, with final highest-risk equity flagged globally restricted
    for i in range(n_eq):
        tkr, nm = _EQUITY_NAMES[i] if i < len(_EQUITY_NAMES) else (f"EQ_{i+1:02d}", f"Equity Fund {i+1}")
        risk = min(5, 2 + (i * 4) // max(1, n_eq))
        is_restricted = i == n_eq - 1 and n_eq >= 6
        instruments.append(
            Instrument(
                ticker=tkr,
                name=nm,
                asset_class=AssetClass.EQUITY,
                risk_rating=risk,
                adv_shares=int(rng.integers(200_000, 1_200_000)),
                initial_price_cents=int(rng.integers(5_000, 22_000)),
                annual_drift=float(0.065 + 0.015 * (risk - 2) + rng.uniform(-0.01, 0.01)),
                annual_vol=float(0.14 + 0.045 * (risk - 2) + rng.uniform(-0.01, 0.015)),
                restricted=is_restricted,
            )
        )

    # Commodities: risk 3..4
    for i in range(n_comm):
        tkr, nm = _COMMODITY_NAMES[i] if i < len(_COMMODITY_NAMES) else (f"CMD_{i+1:02d}", f"Commodity {i+1}")
        risk = 3 if i < max(1, n_comm // 2) else 4
        instruments.append(
            Instrument(
                ticker=tkr,
                name=nm,
                asset_class=AssetClass.COMMODITY,
                risk_rating=risk,
                adv_shares=int(rng.integers(150_000, 500_000)),
                initial_price_cents=int(rng.integers(4_500, 18_000)),
                annual_drift=float(0.045 + rng.uniform(-0.008, 0.012)),
                annual_vol=float(0.17 + 0.03 * (risk - 3) + rng.uniform(-0.01, 0.01)),
            )
        )

    return instruments[:n_instruments]


def build_correlation_matrix(instruments: List[Instrument]) -> np.ndarray:
    """Build a symmetric positive-definite correlation matrix across asset classes."""
    n = len(instruments)
    pair_corr = {
        (AssetClass.EQUITY, AssetClass.EQUITY): 0.58,
        (AssetClass.BOND, AssetClass.BOND): 0.52,
        (AssetClass.COMMODITY, AssetClass.COMMODITY): 0.42,
        (AssetClass.CASH_LIKE, AssetClass.CASH_LIKE): 0.25,
        (AssetClass.EQUITY, AssetClass.BOND): -0.15,
        (AssetClass.EQUITY, AssetClass.COMMODITY): 0.22,
        (AssetClass.EQUITY, AssetClass.CASH_LIKE): 0.02,
        (AssetClass.BOND, AssetClass.COMMODITY): 0.05,
        (AssetClass.BOND, AssetClass.CASH_LIKE): 0.12,
        (AssetClass.COMMODITY, AssetClass.CASH_LIKE): 0.02,
    }
    corr = np.eye(n, dtype=np.float64)
    for i in range(n):
        for j in range(i + 1, n):
            a, b = instruments[i].asset_class, instruments[j].asset_class
            val = pair_corr.get((a, b), pair_corr.get((b, a), 0.0))
            corr[i, j] = val
            corr[j, i] = val

    # Ensure strict positive-definiteness via eigenvalue clipping + unit diagonal renormalization
    eigvals, eigvecs = np.linalg.eigh(corr)
    eigvals = np.maximum(eigvals, 1e-4)
    psd = (eigvecs * eigvals) @ eigvecs.T
    d = np.sqrt(np.diag(psd))
    corr_psd = psd / np.outer(d, d)
    corr_psd = 0.5 * (corr_psd + corr_psd.T)
    np.fill_diagonal(corr_psd, 1.0)
    return corr_psd


def simulate_market(
    seed: int,
    days: int,
    market_cfg: MarketConfig,
    trading_days_per_year: int = 252,
) -> MarketSimulation:
    """Simulate correlated GBM asset prices with a seeded crash regime window."""
    inst_list = build_universe(market_cfg.n_instruments, seed)
    tickers = [inst.ticker for inst in inst_list]
    instruments = {inst.ticker: inst for inst in inst_list}
    corr = build_correlation_matrix(inst_list)
    chol = np.linalg.cholesky(corr)

    rng = np.random.default_rng(seed)
    n = len(inst_list)
    prices_float = np.zeros((days + 1, n), dtype=np.float64)
    prices_float[0] = np.array([inst.initial_price_cents / 100.0 for inst in inst_list], dtype=np.float64)

    dt = 1.0 / float(trading_days_per_year)
    base_drift = np.array([inst.annual_drift * dt for inst in inst_list], dtype=np.float64)
    base_vol = np.array([inst.annual_vol * np.sqrt(dt) for inst in inst_list], dtype=np.float64)

    crash_start = market_cfg.crash_start_day
    crash_end = crash_start + market_cfg.crash_duration_days

    is_risky = np.array(
        [inst.asset_class in (AssetClass.EQUITY, AssetClass.COMMODITY) for inst in inst_list],
        dtype=bool,
    )

    z_all = rng.standard_normal((days, n))
    correlated_shocks = z_all @ chol.T

    for t in range(1, days + 1):
        drift = base_drift.copy()
        vol = base_vol.copy()
        if crash_start <= t < crash_end:
            drift[is_risky] += market_cfg.crash_drift_shock
            vol[is_risky] *= market_cfg.crash_vol_multiplier
            # Safe-haven assets experience milder vol expansion
            vol[~is_risky] *= 1.25

        log_ret = (drift - 0.5 * (vol ** 2)) + vol * correlated_shocks[t - 1]
        prices_float[t] = prices_float[t - 1] * np.exp(log_ret)

    prices_cents = np.maximum(100, np.rint(prices_float * 100.0)).astype(np.int64)
    return MarketSimulation(
        instruments=instruments,
        tickers=tickers,
        prices_cents=prices_cents,
        correlation_matrix=corr,
        crash_start_day=crash_start,
        crash_end_day=crash_end,
    )
