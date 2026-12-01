"""Tamper-evident append-only JSONL ledger for ARENA 50 paper rounds."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

_GENESIS = "0" * 64


def _canonical(value: dict[str, Any]) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


class RoundLedger:
    def __init__(self, round_id: str):
        if not round_id:
            raise ValueError("round_id is required")
        self.round_id = round_id
        self.events: list[dict[str, Any]] = []

    def append(self, event_type: str, timestamp: str,
               payload: dict[str, Any]) -> dict[str, Any]:
        if not event_type or not isinstance(payload, dict):
            raise ValueError("event_type and object payload are required")
        from datetime import datetime
        parsed = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            raise ValueError("Ledger timestamps must include a timezone")
        previous = self.events[-1]["event_hash"] if self.events else _GENESIS
        body = {
            "sequence": len(self.events) + 1,
            "round_id": self.round_id,
            "event_type": event_type,
            "timestamp": timestamp,
            "previous_hash": previous,
            "payload": payload,
        }
        digest = hashlib.sha256(_canonical(body).encode("utf-8")).hexdigest()
        event = {**body, "event_hash": digest}
        _canonical(event)
        self.events.append(event)
        return event

    def to_jsonl(self) -> str:
        return "".join(_canonical(event) + "\n" for event in self.events)

    def export_jsonl(self, path: str | Path) -> Path:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(self.to_jsonl(), encoding="utf-8")
        return target

    @staticmethod
    def verify_jsonl(content: str) -> tuple[bool, str]:
        previous = _GENESIS
        expected_sequence = 1
        for line_number, line in enumerate(content.splitlines(), start=1):
            if not line.strip():
                return False, f"Blank ledger line at {line_number}"
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                return False, f"Invalid JSON at line {line_number}"
            required = {
                "sequence", "round_id", "event_type", "timestamp",
                "previous_hash", "payload", "event_hash",
            }
            if not isinstance(event, dict) or set(event) != required:
                return False, f"Invalid event shape at line {line_number}"
            if event["sequence"] != expected_sequence:
                return False, f"Sequence mismatch at line {line_number}"
            if event["previous_hash"] != previous:
                return False, f"Previous hash mismatch at line {line_number}"
            body = {key: event[key] for key in (
                "sequence", "round_id", "event_type", "timestamp",
                "previous_hash", "payload",
            )}
            try:
                digest = hashlib.sha256(_canonical(body).encode("utf-8")).hexdigest()
            except (TypeError, ValueError):
                return False, f"Non-canonical event data at line {line_number}"
            if event["event_hash"] != digest:
                return False, f"Event hash mismatch at line {line_number}"
            previous = digest
            expected_sequence += 1
        if expected_sequence == 1:
            return False, "Ledger is empty"
        return True, f"Verified {expected_sequence - 1} chained events"
