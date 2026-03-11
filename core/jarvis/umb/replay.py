from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterable
from typing import Any


def replay_events(rows: Iterable[sqlite3.Row]) -> list[dict[str, Any]]:
    replayed: list[dict[str, Any]] = []
    for row in rows:
        payload_raw = row["payload"] if "payload" in row.keys() else row[4]
        try:
            payload = json.loads(payload_raw)
        except Exception:
            payload = {"raw": payload_raw}
        replayed.append(
            {
                "sequence_id": int(row["sequence_id"]),
                "stream": str(row["stream"]),
                "event_type": str(row["event_type"]),
                "aggregate_id": str(row["aggregate_id"]),
                "payload": payload,
                "causation_id": row["causation_id"],
                "correlation_id": row["correlation_id"],
                "created_at": float(row["created_at"]),
            }
        )
    return replayed
