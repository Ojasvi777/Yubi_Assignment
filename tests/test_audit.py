"""Unit tests for SHA-256 hash-chained AuditLog and tamper detection."""

from __future__ import annotations

from pathlib import Path

from portfolio.audit import GENESIS_HASH, AuditLog


def test_audit_chain_and_jsonl_roundtrip(tmp_path: Path) -> None:
    log = AuditLog()
    assert log.head_hash == GENESIS_HASH

    e0 = log.append(day=0, event_type="PROPOSAL", payload={"order_id": "o1", "qty": 10})
    e1 = log.append(day=0, event_type="DECISION", payload={"order_id": "o1", "status": "APPROVE"})
    e2 = log.append(day=0, event_type="EXECUTION", payload={"order_id": "o1", "executed": True})

    assert e0.prev_hash == GENESIS_HASH
    assert e1.prev_hash == e0.entry_hash
    assert e2.prev_hash == e1.entry_hash
    assert log.head_hash == e2.entry_hash

    ok, err = log.verify_chain()
    assert ok is True and err is None

    jsonl_path = tmp_path / "audit.jsonl"
    log.to_jsonl(jsonl_path)
    loaded = AuditLog.from_jsonl(jsonl_path)
    assert len(loaded) == 3
    ok_disk, err_disk = log.verify_chain(loaded)
    assert ok_disk is True and err_disk is None


def test_audit_tamper_detection() -> None:
    log = AuditLog()
    log.append(day=0, event_type="PROPOSAL", payload={"order_id": "o1", "qty": 10})
    log.append(day=0, event_type="DECISION", payload={"order_id": "o1", "status": "APPROVE"})
    log.append(day=0, event_type="EXECUTION", payload={"order_id": "o1", "executed": True})

    # 1. Payload tampering
    tampered_payload = [e.model_copy(deep=True) for e in log.entries]
    tampered_payload[1].payload["status"] = "REJECT"
    ok, err = log.verify_chain(tampered_payload)
    assert ok is False and "tampering" in (err or "").lower()

    # 2. Entry deletion
    deleted = [e.model_copy(deep=True) for e in log.entries]
    del deleted[1]
    ok_del, _ = log.verify_chain(deleted)
    assert ok_del is False

    # 3. Link tampering
    bad_link = [e.model_copy(deep=True) for e in log.entries]
    bad_link[2].prev_hash = "f" * 64
    ok_link, _ = log.verify_chain(bad_link)
    assert ok_link is False
