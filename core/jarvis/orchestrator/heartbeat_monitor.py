from __future__ import annotations

import logging
import threading
import time
from typing import Any, Callable

from core.jarvis.umb.umb_daemon import umb

logger = logging.getLogger("Matrix_HeartbeatMonitor")


class HeartbeatMonitor:
    def __init__(
        self,
        get_active_execution: Callable[[], dict[str, Any] | None],
        on_stale: Callable[[str, str], None],
        *,
        stale_after_seconds: float = 5.0,
        poll_interval_seconds: float = 1.0,
    ):
        self._get_active_execution = get_active_execution
        self._on_stale = on_stale
        self.stale_after_seconds = max(1.0, float(stale_after_seconds))
        self.poll_interval_seconds = max(0.25, float(poll_interval_seconds))
        self._active = False
        self._thread: threading.Thread | None = None
        self._last_faulted_execution = ""

    def start(self) -> None:
        if self._active:
            return
        self._active = True
        self._thread = threading.Thread(target=self._loop, daemon=True, name="Pipeline_HeartbeatMonitor")
        self._thread.start()

    def stop(self) -> None:
        self._active = False
        if self._thread is not None:
            self._thread.join(timeout=1.5)
            self._thread = None

    def _loop(self) -> None:
        while self._active:
            try:
                active = self._get_active_execution()
                if not active:
                    self._last_faulted_execution = ""
                    time.sleep(self.poll_interval_seconds)
                    continue

                execution_id = str(active.get("execution_id") or "")
                heartbeat_key = str(active.get("heartbeat_key") or "")
                if not execution_id or not heartbeat_key:
                    time.sleep(self.poll_interval_seconds)
                    continue

                row = umb.get_ui_heartbeat(heartbeat_key)
                updated_at = float(row["updated_at"]) if row and row["updated_at"] is not None else 0.0
                age = max(0.0, time.time() - updated_at) if updated_at else float("inf")
                if age > self.stale_after_seconds and execution_id != self._last_faulted_execution:
                    self._last_faulted_execution = execution_id
                    umb.log_event(
                        "PIPELINE_HEARTBEAT_STALE",
                        {
                            "execution_id": execution_id,
                            "heartbeat_key": heartbeat_key,
                            "age_seconds": round(age, 3),
                            "timestamp": time.time(),
                        },
                    )
                    self._on_stale(execution_id, "stale_ui_heartbeat")
            except Exception as exc:
                logger.debug("Heartbeat monitor fault: %s", exc)

            time.sleep(self.poll_interval_seconds)


__all__ = ["HeartbeatMonitor"]
