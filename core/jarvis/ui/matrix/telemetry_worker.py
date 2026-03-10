from __future__ import annotations

import json
import time
from typing import Any

import psutil
from PyQt6.QtCore import QObject, QTimer, pyqtSignal, pyqtSlot

from core.jarvis.umb.umb_daemon import umb


class TelemetryWorker(QObject):
    cpu_sample_ready = pyqtSignal(dict)
    vram_sample_ready = pyqtSignal(dict)
    events_ready = pyqtSignal(list)
    worker_status = pyqtSignal(str)
    faulted = pyqtSignal(str)

    def __init__(self, cpu_poll_ms: int = 250, umb_poll_ms: int = 500, parent: QObject | None = None):
        super().__init__(parent)
        self.cpu_poll_ms = max(100, int(cpu_poll_ms))
        self.umb_poll_ms = max(200, int(umb_poll_ms))
        self._cpu_timer: QTimer | None = None
        self._umb_timer: QTimer | None = None
        self._active = False
        self._last_event_id = 0
        self._last_vram_event_id = 0

    @pyqtSlot()
    def start(self) -> None:
        if self._active:
            return

        self._active = True
        self._prime_from_umb()

        self._cpu_timer = QTimer(self)
        self._cpu_timer.setInterval(self.cpu_poll_ms)
        self._cpu_timer.timeout.connect(self._poll_cpu)
        self._cpu_timer.start()

        self._umb_timer = QTimer(self)
        self._umb_timer.setInterval(self.umb_poll_ms)
        self._umb_timer.timeout.connect(self._poll_umb)
        self._umb_timer.start()

        self.worker_status.emit("Telemetry worker online.")
        self._poll_cpu()
        self._poll_umb()

    @pyqtSlot()
    def stop(self) -> None:
        self._active = False
        for timer in (self._cpu_timer, self._umb_timer):
            if timer is not None and timer.isActive():
                timer.stop()
        self.worker_status.emit("Telemetry worker stopped.")

    def _prime_from_umb(self) -> None:
        try:
            rows = umb.execute_read(
                """
                SELECT id, event_type, payload
                FROM system_events
                ORDER BY id DESC
                LIMIT 40
                """
            )
            if rows:
                ordered_rows = list(reversed(rows))
                self._last_event_id = int(ordered_rows[-1]["id"])
                self.events_ready.emit([self._format_event_row(row) for row in ordered_rows])
        except Exception as exc:
            self.faulted.emit(f"Telemetry prime failed: {exc}")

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
                self._last_vram_event_id = int(vram_rows[0]["id"])
                payload = self._decode_payload(vram_rows[0]["payload"])
                if isinstance(payload, dict):
                    self.vram_sample_ready.emit(payload)
        except Exception as exc:
            self.faulted.emit(f"VRAM prime failed: {exc}")

    def _poll_cpu(self) -> None:
        if not self._active:
            return
        try:
            self.cpu_sample_ready.emit(self._sample_cpu_activity())
        except Exception as exc:
            self.faulted.emit(f"CPU telemetry fault: {exc}")

    def _poll_umb(self) -> None:
        if not self._active:
            return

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
                row = vram_rows[0]
                row_id = int(row["id"])
                if row_id != self._last_vram_event_id:
                    self._last_vram_event_id = row_id
                    payload = self._decode_payload(row["payload"])
                    if isinstance(payload, dict):
                        self.vram_sample_ready.emit(payload)
                    else:
                        self.vram_sample_ready.emit({"raw": str(payload)})
        except Exception as exc:
            self.faulted.emit(f"VRAM telemetry fault: {exc}")

        try:
            rows = umb.execute_read(
                """
                SELECT id, event_type, payload
                FROM system_events
                WHERE id > ?
                ORDER BY id ASC
                LIMIT 60
                """,
                (self._last_event_id,),
            )
            if rows:
                self._last_event_id = int(rows[-1]["id"])
                self.events_ready.emit([self._format_event_row(row) for row in rows])
        except Exception as exc:
            self.faulted.emit(f"Event stream fault: {exc}")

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

    @classmethod
    def _format_event_row(cls, row: Any) -> dict[str, Any]:
        payload = cls._decode_payload(row["payload"])
        if isinstance(payload, str):
            payload_text = payload
        else:
            payload_text = json.dumps(payload, ensure_ascii=False, sort_keys=True)
        return {
            "id": int(row["id"]),
            "event_type": str(row["event_type"] or "UNKNOWN"),
            "payload": payload_text,
        }

    @staticmethod
    def _sample_cpu_activity() -> dict[str, Any]:
        logical = list(psutil.cpu_percent(interval=None, percpu=True))
        if not logical:
            cores = [0.0] * 16
        elif len(logical) >= 32:
            cores = [float(logical[index] + logical[index + 16]) / 2.0 for index in range(16)]
        elif len(logical) >= 16:
            cores = [float(value) for value in logical[:16]]
        else:
            cores = [float(value) for value in logical]
            cores.extend([0.0] * (16 - len(cores)))

        cores = cores[:16]
        active = [value >= 12.0 for value in cores]
        ccd0 = cores[:8]
        ccd1 = cores[8:16]
        return {
            "cores": [round(value, 2) for value in cores],
            "active": active,
            "ccd0_avg": round(sum(ccd0) / max(1, len(ccd0)), 2),
            "ccd1_avg": round(sum(ccd1) / max(1, len(ccd1)), 2),
            "timestamp": time.time(),
        }


__all__ = ["TelemetryWorker"]
