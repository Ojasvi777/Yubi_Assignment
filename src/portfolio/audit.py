"""Append-only SHA-256 hash-chained audit log with tamper detection."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Dict, List, Sequence

from portfolio.models import AuditEntry, AuditEventType

GENESIS_HASH = "0" * 64


def _compute_entry_hash(
    seq: int,
    day: int,
    event_type: AuditEventType,
    payload: Dict[str, Any],
    prev_hash: str,
) -> str:
    body = {
        "seq": seq,
        "day": day,
        "event_type": event_type,
        "payload": payload,
        "prev_hash": prev_hash,
    }
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(f"{prev_hash}:{canonical}".encode("utf-8")).hexdigest()


class AuditLog:
    """Tamper-evident append-only audit chain."""

    def __init__(self) -> None:
        self._entries: List[AuditEntry] = []

    @property
    def entries(self) -> List[AuditEntry]:
        return list(self._entries)

    @property
    def head_hash(self) -> str:
        if not self._entries:
            return GENESIS_HASH
        return self._entries[-1].entry_hash

    def __len__(self) -> int:
        return len(self._entries)

    def append(
        self,
        day: int,
        event_type: AuditEventType,
        payload: Dict[str, Any],
    ) -> AuditEntry:
        seq = len(self._entries)
        prev_hash = self.head_hash
        # Round-trip payload through JSON primitives so hash verification matches serialized JSONL
        normalized_payload = json.loads(json.dumps(payload, sort_keys=True))
        entry_hash = _compute_entry_hash(seq, day, event_type, normalized_payload, prev_hash)
        entry = AuditEntry(
            seq=seq,
            day=day,
            event_type=event_type,
            payload=normalized_payload,
            prev_hash=prev_hash,
            entry_hash=entry_hash,
        )
        self._entries.append(entry)
        return entry

    def to_jsonl(self, path: Path | str) -> None:
        out_path = Path(path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        with out_path.open("w", encoding="utf-8") as fh:
            for entry in self._entries:
                fh.write(entry.model_dump_json() + "\n")

    @classmethod
    def from_jsonl(cls, path: Path | str) -> List[AuditEntry]:
        in_path = Path(path)
        entries: List[AuditEntry] = []
        with in_path.open("r", encoding="utf-8") as fh:
            for line in fh:
                stripped = line.strip()
                if stripped:
                    entries.append(AuditEntry.model_validate_json(stripped))
        return entries

    def verify_chain(self, entries: Sequence[AuditEntry] | None = None) -> tuple[bool, str | None]:
        """Verify linkage and SHA-256 integrity across all audit entries."""
        seq_entries = self._entries if entries is None else entries
        expected_prev = GENESIS_HASH
        for idx, entry in enumerate(seq_entries):
            if entry.seq != idx:
                return False, f"Sequence gap/mismatch at index {idx}: seq={entry.seq}"
            if entry.prev_hash != expected_prev:
                return (
                    False,
                    f"prev_hash mismatch at seq={idx}: expected={expected_prev}, got={entry.prev_hash}",
                )
            recomputed = _compute_entry_hash(
                entry.seq,
                entry.day,
                entry.event_type,
                entry.payload,
                entry.prev_hash,
            )
            if entry.entry_hash != recomputed:
                return (
                    False,
                    f"Hash tampering detected at seq={idx}: expected={recomputed}, got={entry.entry_hash}",
                )
            expected_prev = entry.entry_hash
        return True, None
