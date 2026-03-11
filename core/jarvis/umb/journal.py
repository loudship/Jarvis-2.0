from __future__ import annotations

import json
import sqlite3
import threading
import time
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any, Callable


class MemoryBusJournal:
    def __init__(self, db_path: str):
        self.db_path = str(db_path)
        self._db_file = Path(self.db_path)
        self._db_file.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._subscribers: list[Callable[[dict[str, Any]], None]] = []
        self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self._configure(self._conn)
        self._bootstrap()

    @staticmethod
    def _configure(conn: sqlite3.Connection) -> None:
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        conn.execute("PRAGMA busy_timeout=5000;")
        conn.row_factory = sqlite3.Row

    def _bootstrap(self) -> None:
        with self._lock:
            with self._conn:
                self._conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS memory_bus_journal (
                        sequence_id INTEGER PRIMARY KEY AUTOINCREMENT,
                        stream TEXT NOT NULL,
                        event_type TEXT NOT NULL,
                        aggregate_id TEXT NOT NULL,
                        payload TEXT NOT NULL,
                        causation_id TEXT,
                        correlation_id TEXT,
                        created_at REAL NOT NULL
                    )
                    """
                )
                self._conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_memory_bus_stream_seq ON memory_bus_journal(stream, sequence_id)"
                )
                self._conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_memory_bus_event_type_seq ON memory_bus_journal(event_type, sequence_id)"
                )
                self._conn.execute(
                    """
                    CREATE VIEW IF NOT EXISTS memory_bus_journal_latest AS
                    SELECT stream, aggregate_id, MAX(sequence_id) AS latest_sequence_id
                    FROM memory_bus_journal
                    GROUP BY stream, aggregate_id
                    """
                )

    def append(
        self,
        stream: str,
        event_type: str,
        aggregate_id: str,
        payload: Mapping[str, Any],
        *,
        causation_id: str | None = None,
        correlation_id: str | None = None,
    ) -> int:
        encoded = json.dumps(dict(payload), ensure_ascii=False, sort_keys=True)
        created_at = float(time.time())
        with self._lock:
            with self._conn:
                cursor = self._conn.execute(
                    """
                    INSERT INTO memory_bus_journal (
                        stream, event_type, aggregate_id, payload, causation_id, correlation_id, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        str(stream),
                        str(event_type),
                        str(aggregate_id),
                        encoded,
                        causation_id,
                        correlation_id,
                        created_at,
                    ),
                )
                sequence_id = int(cursor.lastrowid)

        self._notify_subscribers(
            {
                "sequence_id": sequence_id,
                "stream": str(stream),
                "event_type": str(event_type),
                "aggregate_id": str(aggregate_id),
                "payload": dict(payload),
                "causation_id": causation_id,
                "correlation_id": correlation_id,
                "created_at": created_at,
            }
        )
        return sequence_id

    def read_since(self, sequence_id: int = 0, stream: str | None = None) -> Iterable[sqlite3.Row]:
        if stream:
            query = """
                SELECT sequence_id, stream, event_type, aggregate_id, payload, causation_id, correlation_id, created_at
                FROM memory_bus_journal
                WHERE sequence_id > ? AND stream = ?
                ORDER BY sequence_id ASC
            """
            params = (int(sequence_id), str(stream))
        else:
            query = """
                SELECT sequence_id, stream, event_type, aggregate_id, payload, causation_id, correlation_id, created_at
                FROM memory_bus_journal
                WHERE sequence_id > ?
                ORDER BY sequence_id ASC
            """
            params = (int(sequence_id),)
        with self._lock:
            cursor = self._conn.execute(query, params)
            return cursor.fetchall()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def subscribe(self, callback: Callable[[dict[str, Any]], None]) -> Callable[[dict[str, Any]], None]:
        with self._lock:
            self._subscribers.append(callback)
        return callback

    def unsubscribe(self, callback: Callable[[dict[str, Any]], None]) -> None:
        with self._lock:
            self._subscribers = [subscriber for subscriber in self._subscribers if subscriber is not callback]

    def _notify_subscribers(self, event: dict[str, Any]) -> None:
        with self._lock:
            subscribers = list(self._subscribers)
        for subscriber in subscribers:
            try:
                subscriber(dict(event))
            except Exception:
                continue
