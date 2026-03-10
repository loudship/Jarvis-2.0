import json
import logging
import threading
import time
from typing import Any, Optional

try:
    import psutil
except Exception:  # pragma: no cover
    psutil = None  # type: ignore[assignment]

try:
    from PySide6.QtCore import QThread, Signal
except ImportError:  # pragma: no cover
    try:
        from PyQt6.QtCore import QThread, pyqtSignal as Signal
    except ImportError:  # pragma: no cover
        class Signal:  # type: ignore[override]
            def __init__(self, *_args, **_kwargs):
                self._callbacks = []

            def connect(self, callback):
                self._callbacks.append(callback)

            def emit(self, *args, **kwargs):
                for callback in list(self._callbacks):
                    try:
                        callback(*args, **kwargs)
                    except Exception:
                        pass

        class QThread:  # type: ignore[override]
            def __init__(self, _parent: Optional[Any] = None):
                self._parent = _parent
                self._thread: Optional[threading.Thread] = None

            def start(self):
                if self.isRunning():
                    return
                self._thread = threading.Thread(
                    target=self.run,
                    daemon=True,
                    name=self.__class__.__name__,
                )
                self._thread.start()

            def wait(self, timeout: Optional[int] = None):
                if self._thread is None:
                    return
                join_timeout = None if timeout is None else max(0, int(timeout)) / 1000.0
                self._thread.join(join_timeout)

            def isRunning(self) -> bool:
                return bool(self._thread and self._thread.is_alive())

            @staticmethod
            def msleep(ms: int):
                time.sleep(max(0, int(ms)) / 1000.0)

            def run(self):
                return

from core.jarvis.umb.umb_daemon import umb

logger = logging.getLogger("Telemetry_Bridge")


class TelemetryWatcher(QThread):
    """
    Watches the UMB Journal for hardware and logic events.
    Fires signals to the UI for real-time state updates.
    """

    vram_update = Signal(dict)
    core_update = Signal(dict)
    agent_state_change = Signal(dict)
    event_logged = Signal(str, str)

    def __init__(self, poll_interval_ms: int = 250, parent: Optional[Any] = None):
        super().__init__(parent)
        self.poll_interval_ms = max(50, int(poll_interval_ms))
        self._active = True

    def stop(self):
        """Signals the watcher loop to stop at the next polling boundary."""
        self._active = False

    @staticmethod
    def _decode_payload(raw_payload: Any) -> Any:
        if raw_payload is None:
            return None

        if isinstance(raw_payload, (bytes, bytearray)):
            raw_text = raw_payload.decode("utf-8", errors="replace")
        else:
            raw_text = str(raw_payload)

        try:
            return json.loads(raw_text)
        except Exception:
            return raw_text

    @staticmethod
    def _sample_core_activity() -> dict:
        if psutil is None:
            return {
                "cores": [0.0] * 16,
                "active": [False] * 16,
                "ccd0_avg": 0.0,
                "ccd1_avg": 0.0,
                "timestamp": time.time(),
            }

        try:
            logical = list(psutil.cpu_percent(interval=None, percpu=True))
        except Exception:
            logical = []

        if not logical:
            cores = [0.0] * 16
        elif len(logical) >= 32:
            # Collapse SMT siblings into 16 physical-core activity buckets.
            cores = [
                float(logical[idx] + logical[idx + 16]) / 2.0
                for idx in range(16)
            ]
        elif len(logical) >= 16:
            cores = [float(v) for v in logical[:16]]
        else:
            cores = [float(v) for v in logical]
            if len(cores) < 16:
                cores.extend([0.0] * (16 - len(cores)))

        ccd0 = cores[:8]
        ccd1 = cores[8:16]
        active = [usage >= 12.0 for usage in cores]

        return {
            "cores": [round(value, 2) for value in cores[:16]],
            "active": active[:16],
            "ccd0_avg": round(sum(ccd0) / max(1, len(ccd0)), 2),
            "ccd1_avg": round(sum(ccd1) / max(1, len(ccd1)), 2),
            "timestamp": time.time(),
        }

    def run(self):
        last_event_id = 0
        last_vram_event_id = 0

        while self._active:
            try:
                self.core_update.emit(self._sample_core_activity())
            except Exception:
                pass

            try:
                vram_rows = umb.execute_read(
                    """
                    SELECT id, payload
                    FROM system_events
                    WHERE event_type = 'VRAM_ARBITER_ALERT'
                    ORDER BY id DESC
                    LIMIT 1
                    """
                )

                if vram_rows:
                    vram_row = vram_rows[0]
                    vram_event_id = int(vram_row["id"])
                    if vram_event_id != last_vram_event_id:
                        vram_payload = self._decode_payload(vram_row["payload"])
                        if isinstance(vram_payload, dict):
                            self.vram_update.emit(vram_payload)
                        else:
                            self.vram_update.emit({"raw": str(vram_payload)})
                        last_vram_event_id = vram_event_id

            except Exception as exc:
                logger.debug("Telemetry bridge VRAM read fault: %s", exc)

            try:
                new_events = umb.execute_read(
                    """
                    SELECT id, event_type, payload
                    FROM system_events
                    WHERE id > ?
                    ORDER BY id ASC
                    """,
                    (last_event_id,),
                )

                for row in new_events:
                    event_id = int(row["id"])
                    event_type = str(row["event_type"] or "")
                    payload_value = self._decode_payload(row["payload"])
                    if isinstance(payload_value, str):
                        payload_text = payload_value
                    else:
                        payload_text = json.dumps(payload_value, ensure_ascii=False)

                    if event_type == "AGENT_STATE_CHANGE" and isinstance(payload_value, dict):
                        self.agent_state_change.emit(payload_value)

                    self.event_logged.emit(event_type, payload_text)
                    last_event_id = event_id

            except Exception as exc:
                logger.debug("Telemetry bridge event read fault: %s", exc)

            self.msleep(self.poll_interval_ms)


__all__ = ["TelemetryWatcher"]
