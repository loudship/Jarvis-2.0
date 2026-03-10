from __future__ import annotations

import os
import threading
import time

from PyQt6.QtCore import QThread, pyqtSignal

from core.jarvis.umb.umb_daemon import umb


class UIHeartbeatWorker(QThread):
    worker_status = pyqtSignal(str)
    faulted = pyqtSignal(str)

    def __init__(self, ui_session_id: str, heartbeat_key: str, interval_ms: int = 1000, parent=None):
        super().__init__(parent)
        self.ui_session_id = ui_session_id
        self.heartbeat_key = heartbeat_key
        self.interval_seconds = max(0.5, int(interval_ms) / 1000.0)
        self._active = True
        self._state_lock = threading.Lock()
        self._execution_id: str | None = None

    def set_execution_id(self, execution_id: str | None) -> None:
        with self._state_lock:
            self._execution_id = execution_id or None

    def stop(self) -> None:
        self._active = False
        self.requestInterruption()

    def run(self) -> None:
        self.worker_status.emit("UI heartbeat online.")
        while self._active and not self.isInterruptionRequested():
            try:
                with self._state_lock:
                    execution_id = self._execution_id
                umb.upsert_ui_heartbeat(
                    self.heartbeat_key,
                    self.ui_session_id,
                    execution_id=execution_id,
                    payload={
                        "surface": "matrix_window",
                        "pid": os.getpid(),
                        "timestamp": time.time(),
                    },
                )
            except Exception as exc:
                self.faulted.emit(f"UI heartbeat fault: {exc}")
            self.msleep(int(self.interval_seconds * 1000))
        self.worker_status.emit("UI heartbeat stopped.")


__all__ = ["UIHeartbeatWorker"]
