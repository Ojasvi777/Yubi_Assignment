"""Seeded 50-client portfolio generator and mid-simulation profile event scheduler."""

from __future__ import annotations

from collections import defaultdict
from typing import Dict, List

import numpy as np

from portfolio.models import Client, Instrument, KYCStatus, ProfileEvent


def generate_clients(
    seed: int,
    n_clients: int,
    days: int,
    instruments: Dict[str, Instrument],
) -> tuple[List[Client], Dict[int, List[ProfileEvent]]]:
    """Generate diverse clients and deterministic mid-simulation profile events."""
    rng = np.random.default_rng(seed + 202)
    risk_levels = rng.permutation([((i % 5) + 1) for i in range(n_clients)])

    unrestricted_tickers = sorted([t for t, inst in instruments.items() if not inst.restricted])
    # Prefer equity/commodity tickers for client restrictions so risk-1 bond/cash pools stay deep
    restrictable_pool = sorted(
        [
            t
            for t, inst in instruments.items()
            if not inst.restricted and inst.risk_rating >= 2
        ]
    ) or unrestricted_tickers

    clients: List[Client] = []
    for idx in range(n_clients):
        cid = f"C{idx + 1:03d}"
        risk_tol = int(risk_levels[idx])
        horizon = int(rng.integers(3, 31))
        # Initial AUM between $50,000 and $950,000 (exact integer cents)
        initial_cash_dollars = int(rng.integers(50, 951)) * 1_000
        restrictions: List[str] = []
        if idx % 5 == 0 and restrictable_pool:
            chosen = restrictable_pool[int(rng.integers(0, len(restrictable_pool)))]
            restrictions.append(chosen)

        clients.append(
            Client(
                client_id=cid,
                name=f"Client {cid}",
                risk_tolerance=risk_tol,
                horizon_years=horizon,
                kyc_status=KYCStatus.VALID,
                kyc_expiry_day=days + 180,
                restrictions=restrictions,
                cash_cents=initial_cash_dollars * 100,
                holdings={},
            )
        )

    events_by_day: Dict[int, List[ProfileEvent]] = defaultdict(list)
    if days >= 60 and n_clients >= 5:
        # 1. Risk tolerance downgrades (1-step downgrade so turnover caps remain feasible)
        for offset, idx in enumerate(range(0, min(n_clients, 20), 5)):
            c = clients[idx]
            if c.risk_tolerance > 1:
                ev_day = min(days - 15, 70 + offset * 65)
                events_by_day[ev_day].append(
                    ProfileEvent(
                        day=ev_day,
                        client_id=c.client_id,
                        event_type="RISK_TOLERANCE_CHANGE",
                        value=c.risk_tolerance - 1,
                    )
                )

        # 2. Mid-simulation new ticker restrictions
        for offset, idx in enumerate(range(1, min(n_clients, 20), 6)):
            c = clients[idx]
            candidates = [t for t in restrictable_pool if t not in c.restrictions]
            if candidates:
                tkr = candidates[int(rng.integers(0, len(candidates)))]
                ev_day = min(days - 15, 95 + offset * 75)
                events_by_day[ev_day].append(
                    ProfileEvent(
                        day=ev_day,
                        client_id=c.client_id,
                        event_type="ADD_RESTRICTION",
                        value=tkr,
                    )
                )

        # 3. Cash deposits & withdrawals
        for offset, idx in enumerate(range(2, min(n_clients, 25), 5)):
            c = clients[idx]
            ev_day = min(days - 10, 55 + offset * 70)
            if offset % 2 == 0:
                deposit_cents = int(c.cash_cents * 0.15)
                events_by_day[ev_day].append(
                    ProfileEvent(
                        day=ev_day,
                        client_id=c.client_id,
                        event_type="CASH_DEPOSIT",
                        value=deposit_cents,
                    )
                )
            else:
                withdrawal_cents = int(c.cash_cents * 0.04)
                events_by_day[ev_day].append(
                    ProfileEvent(
                        day=ev_day,
                        client_id=c.client_id,
                        event_type="CASH_WITHDRAWAL",
                        value=withdrawal_cents,
                    )
                )

        # 4. Temporary KYC suspension + renewal (exercises KYC_INVALID gate blocking)
        for offset, idx in enumerate(range(3, min(n_clients, 16), 6)):
            c = clients[idx]
            expire_day = min(days - 20, 130 + offset * 90)
            renew_day = min(days - 10, expire_day + 3)
            events_by_day[expire_day].append(
                ProfileEvent(
                    day=expire_day,
                    client_id=c.client_id,
                    event_type="KYC_STATUS_CHANGE",
                    value=KYCStatus.EXPIRED.value,
                )
            )
            events_by_day[renew_day].append(
                ProfileEvent(
                    day=renew_day,
                    client_id=c.client_id,
                    event_type="KYC_STATUS_CHANGE",
                    value=KYCStatus.VALID.value,
                )
            )

    return clients, dict(events_by_day)
