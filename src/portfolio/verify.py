"""Independent replay auditor reading audit.jsonl with zero imports from compliance.py."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any, Dict, List, Sequence, Set

from portfolio.config import SystemConfig
from portfolio.models import AuditEntry

GENESIS_HASH = "0" * 64


@dataclass
class IndependentAuditResult:
    chain_valid: bool
    chain_error: str | None
    first_invalid_seq: int | None
    expected_hash: str | None
    actual_hash: str | None
    hard_breaches: int
    unsuitable_trades: int
    unapproved_executions: int
    negative_states: int
    duplicate_executions: int
    days_checked: int
    clients_checked: int
    breach_details: List[str] = field(default_factory=list)


def _compute_entry_hash(entry: AuditEntry) -> str:
    body = {
        "seq": entry.seq,
        "day": entry.day,
        "event_type": entry.event_type,
        "payload": entry.payload,
        "prev_hash": entry.prev_hash,
    }
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(f"{entry.prev_hash}:{canonical}".encode("utf-8")).hexdigest()


def verify_hash_chain_entries(
    entries: Sequence[AuditEntry],
) -> tuple[bool, str | None, int | None, str | None, str | None]:
    """Independently verify SHA-256 hash chain linkage and return mismatch diagnostics."""
    expected_prev = GENESIS_HASH
    for idx, entry in enumerate(entries):
        if entry.seq != idx:
            return (
                False,
                f"Sequence mismatch at index {idx}: seq={entry.seq}",
                idx,
                str(idx),
                str(entry.seq),
            )
        if entry.prev_hash != expected_prev:
            return (
                False,
                f"prev_hash mismatch at seq={idx}",
                idx,
                expected_prev,
                entry.prev_hash,
            )
        recomputed = _compute_entry_hash(entry)
        if entry.entry_hash != recomputed:
            return (
                False,
                f"Hash tampering detected at seq={idx}",
                idx,
                recomputed,
                entry.entry_hash,
            )
        expected_prev = entry.entry_hash
    return True, None, None, None, None


def replay_audit_entries(
    entries: Sequence[AuditEntry],
    config: SystemConfig,
) -> IndependentAuditResult:
    """Replay every execution and daily close independently from audit entries alone."""
    chain_ok, chain_err, bad_seq, exp_h, act_h = verify_hash_chain_entries(entries)

    instruments: Dict[str, Dict[str, Any]] = {}
    clients: Dict[str, Dict[str, Any]] = {}
    decisions: Dict[str, str] = {}
    executed_ids: Set[str] = set()

    hard_breaches = 0
    unsuitable_trades = 0
    unapproved_executions = 0
    negative_states = 0
    duplicate_executions = 0
    days_checked = 0
    breach_details: List[str] = []

    single_cap = Decimal(str(config.compliance.single_name_hard_cap))
    min_cash_cap = Decimal(str(config.compliance.min_cash_buffer_hard))
    global_restricted = set(config.compliance.restricted_tickers)

    for entry in entries:
        et = entry.event_type
        p = entry.payload

        if et == "UNIVERSE_SNAPSHOT":
            instruments = dict(p.get("instruments", {}))
            continue

        if et == "CLIENT_INIT":
            cid = str(p["client_id"])
            clients[cid] = {
                "cash_cents": int(p["cash_cents"]),
                "risk_tolerance": int(p["risk_tolerance"]),
                "restrictions": set(p.get("restrictions", [])),
                "holdings": {},
            }
            continue

        if et == "PROFILE_EVENT":
            cid = str(p["client_id"])
            if cid not in clients:
                continue
            ev_type = p.get("event_type")
            if ev_type == "RISK_TOLERANCE_CHANGE":
                clients[cid]["risk_tolerance"] = int(p["value"])
            elif ev_type == "ADD_RESTRICTION":
                clients[cid]["restrictions"].add(str(p["value"]))
            elif ev_type in ("CASH_DEPOSIT", "CASH_WITHDRAWAL"):
                delta = int(p.get("applied_delta_cents", p["value"] if ev_type == "CASH_DEPOSIT" else -int(p["value"])))
                clients[cid]["cash_cents"] += delta
                if clients[cid]["cash_cents"] < 0:
                    negative_states += 1
                    hard_breaches += 1
                    breach_details.append(f"Day {entry.day} {cid}: negative cash {clients[cid]['cash_cents']}")
            continue

        if et == "DECISION":
            decisions[str(p["order_id"])] = str(p["status"])
            continue

        if et == "EXECUTION":
            if not p.get("executed", False):
                continue
            oid = str(p["order_id"])
            cid = str(p["client_id"])
            ticker = str(p["ticker"])
            side = str(p["side"])
            qty = int(p["qty"])
            notional = int(p["notional_cents"])

            if decisions.get(oid) != "APPROVE":
                unapproved_executions += 1
                breach_details.append(f"Day {entry.day} {cid}: executed {oid} with decision={decisions.get(oid)}")
            if oid in executed_ids:
                duplicate_executions += 1
                breach_details.append(f"Day {entry.day} {cid}: duplicate execution {oid}")
            executed_ids.add(oid)

            if cid not in clients:
                continue
            c = clients[cid]
            inst = instruments.get(ticker)
            if side == "BUY":
                if inst is None or int(inst["risk_rating"]) > c["risk_tolerance"]:
                    unsuitable_trades += 1
                    breach_details.append(f"Day {entry.day} {cid}: unsuitable BUY {ticker}")
                c["cash_cents"] -= notional
                c["holdings"][ticker] = c["holdings"].get(ticker, 0) + qty
            elif side == "SELL":
                c["cash_cents"] += notional
                new_q = c["holdings"].get(ticker, 0) - qty
                c["holdings"][ticker] = new_q

            if c["cash_cents"] < 0 or c["holdings"].get(ticker, 0) < 0:
                negative_states += 1
                hard_breaches += 1
                breach_details.append(f"Day {entry.day} {cid}: negative post-trade balance on {ticker}")
            if c["holdings"].get(ticker, 0) == 0:
                c["holdings"].pop(ticker, None)
            continue

        if et == "MARKET_PRICES":
            days_checked += 1
            prices = {k: int(v) for k, v in p.get("prices_cents", {}).items()}
            for cid, c in sorted(clients.items()):
                cash = c["cash_cents"]
                if cash < 0:
                    hard_breaches += 1
                    negative_states += 1
                    breach_details.append(f"Day {entry.day} {cid}: negative cash at close")
                nav = cash + sum(
                    q * prices[t]
                    for t, q in c["holdings"].items()
                    if q > 0 and t in prices
                )
                if nav <= 0:
                    continue
                if Decimal(cash) < min_cash_cap * Decimal(nav):
                    hard_breaches += 1
                    breach_details.append(f"Day {entry.day} {cid}: cash buffer breach")

                ac_vals = {"equity": 0, "bond": 0, "commodity": 0, "cash_like": 0}
                for t, q in c["holdings"].items():
                    if q < 0:
                        hard_breaches += 1
                        negative_states += 1
                        breach_details.append(f"Day {entry.day} {cid}: negative holding {t}={q}")
                        continue
                    if q == 0 or t not in instruments or t not in prices:
                        continue
                    inst = instruments[t]
                    if inst.get("restricted") or t in global_restricted or t in c["restrictions"]:
                        hard_breaches += 1
                        breach_details.append(f"Day {entry.day} {cid}: holds restricted {t}")
                    if int(inst["risk_rating"]) > c["risk_tolerance"]:
                        hard_breaches += 1
                        breach_details.append(f"Day {entry.day} {cid}: holds unsuitable {t}")
                    pos_val = q * prices[t]
                    if Decimal(pos_val) > single_cap * Decimal(nav):
                        hard_breaches += 1
                        breach_details.append(f"Day {entry.day} {cid}: single-name cap breach on {t}")
                    ac = str(inst["asset_class"])
                    if ac in ac_vals:
                        ac_vals[ac] += pos_val

                caps = config.compliance.caps_for_risk(c["risk_tolerance"])
                cap_map = {
                    "equity": Decimal(str(caps.equity)),
                    "bond": Decimal(str(caps.bond)),
                    "commodity": Decimal(str(caps.commodity)),
                    "cash_like": Decimal(str(caps.cash_like)),
                }
                for ac, ac_val in ac_vals.items():
                    if Decimal(ac_val) > cap_map[ac] * Decimal(nav):
                        hard_breaches += 1
                        breach_details.append(f"Day {entry.day} {cid}: asset-class cap breach on {ac}")

    return IndependentAuditResult(
        chain_valid=chain_ok,
        chain_error=chain_err,
        first_invalid_seq=bad_seq,
        expected_hash=exp_h,
        actual_hash=act_h,
        hard_breaches=hard_breaches,
        unsuitable_trades=unsuitable_trades,
        unapproved_executions=unapproved_executions,
        negative_states=negative_states,
        duplicate_executions=duplicate_executions,
        days_checked=days_checked,
        clients_checked=len(clients),
        breach_details=breach_details,
    )


def independent_audit_file(
    audit_jsonl_path: Path | str,
    config: SystemConfig,
) -> IndependentAuditResult:
    """Load results/audit.jsonl and run full independent replay verification."""
    path = Path(audit_jsonl_path)
    entries: List[AuditEntry] = []
    with path.open("r", encoding="utf-8") as fh:
        for line in fh:
            s = line.strip()
            if s:
                entries.append(AuditEntry.model_validate_json(s))
    return replay_audit_entries(entries, config)
