from __future__ import annotations

from collections import deque
import threading
from typing import Any

from PyQt6.QtCore import QObject, QTimer, pyqtSignal, pyqtSlot


class StreamBuffer(QObject):
    flushed = pyqtSignal(list)

    def __init__(self, flush_interval_ms: int = 16, parent=None):
        super().__init__(parent)
        self._pending: deque[dict[str, Any]] = deque()
        self._lock = threading.Lock()
        self._sequence = 0
        self._timer = QTimer(self)
        self._timer.setInterval(max(1, int(flush_interval_ms)))
        self._timer.timeout.connect(self._flush_tick)
        self._timer.start()

    def enqueue(self, stream_key: str, text: str, metadata: dict | None = None) -> None:
        self._push(
            {
                "kind": "chunk",
                "stream_key": str(stream_key),
                "text": str(text),
                "metadata": dict(metadata or {}),
            }
        )

    def end_stream(self, stream_key: str) -> None:
        self._push({"kind": "end", "stream_key": str(stream_key)})

    def clear(self) -> None:
        with self._lock:
            self._pending.clear()

    def drop_stream(self, stream_key: str) -> None:
        target = str(stream_key or "")
        with self._lock:
            self._pending = deque(
                item for item in self._pending if str(item.get("stream_key") or "") != target
            )

    def _push(self, payload: dict[str, Any]) -> None:
        with self._lock:
            self._sequence += 1
            queued = dict(payload)
            queued["sequence"] = self._sequence
            self._pending.append(queued)

    @pyqtSlot()
    def _flush_tick(self) -> None:
        with self._lock:
            if not self._pending:
                return
            batch = list(self._pending)
            self._pending.clear()
        self.flushed.emit(batch)


__all__ = ["StreamBuffer"]

