"""Unit tests for seeded correlated market simulator."""

from __future__ import annotations

import numpy as np

from portfolio.config import load_config
from portfolio.market import simulate_market
from portfolio.models import AssetClass


def test_market_determinism_and_shape() -> None:
    cfg = load_config()
    m1 = simulate_market(seed=42, days=504, market_cfg=cfg.market)
    m2 = simulate_market(seed=42, days=504, market_cfg=cfg.market)
    m3 = simulate_market(seed=99, days=504, market_cfg=cfg.market)

    assert len(m1.instruments) == 20
    assert m1.prices_cents.shape == (505, 20)
    assert np.array_equal(m1.prices_cents, m2.prices_cents)
    assert not np.array_equal(m1.prices_cents, m3.prices_cents)
    assert np.all(m1.prices_cents >= 100)


def test_market_correlation_psd_and_crash_regime() -> None:
    cfg = load_config()
    m = simulate_market(seed=42, days=504, market_cfg=cfg.market)

    eigvals = np.linalg.eigvalsh(m.correlation_matrix)
    assert np.all(eigvals > 0)
    assert np.allclose(np.diag(m.correlation_matrix), 1.0)

    # Verify equity volatility during crash window exceeds calm window
    eq_indices = [i for i, t in enumerate(m.tickers) if m.instruments[t].asset_class == AssetClass.EQUITY]
    prices = m.prices_cents.astype(np.float64)
    log_rets = np.diff(np.log(prices[:, eq_indices]), axis=0)
    calm_vol = np.std(log_rets[:150])
    crash_vol = np.std(log_rets[m.crash_start_day : m.crash_end_day])
    assert crash_vol > calm_vol * 1.4
