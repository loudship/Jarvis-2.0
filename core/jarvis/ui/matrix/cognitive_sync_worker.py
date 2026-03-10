from __future__ import annotations

import json
import threading
import time
from typing import Any

from PyQt6.QtCore import QThread, pyqtSignal

from core.jarvis.umb.umb_daemon import umb


class CognitiveSyncWorker(QThread):
    execution_status_updated = pyqtSignal(dict)
    node_status_updated = pyqtSignal(dict)
    node_result_received = pyqtSignal(dict)
    worker_status = pyqtSignal(str)
    faulted = pyqtSignal(str)

    def __init__(self, ui_session_id: str, poll_ms: int = 500, parent=None):
        super().__init__(parent)
        self.ui_session_id = ui_session_id
        self.poll_ms = max(250, int(poll_ms))
        self._active = True
        self._state_lock = threading.Lock()
        self._execution_id: str | None = None
        self._execution_signature: tuple[Any, ...] | None = None
        self._node_signatures: dict[str, tuple[Any, ...]] = {}
        self._last_result_id = 0

    def track_execution(self, execution_id: str | None) -> None:
        with self._state_lock:
            if execution_id != self._execution_id:
                self._execution_id = execution_id or None
                self._execution_signature = None
                self._node_signatures = {}
                self._last_result_id = 0

    def stop(self) -> None:
        self._active = False
        self.requestInterruption()

    def run(self) -> None:
        self.worker_status.emit("Cognitive sync online.")
        while self._active and not self.isInterruptionRequested():
            try:
                with self._state_lock:
                    execution_id = self._execution_id
                if execution_id:
                    self._poll_execution(execution_id)
            except Exception as exc:
                self.faulted.emit(f"Cognitive sync fault: {exc}")
            self.msleep(self.poll_ms)
        self.worker_status.emit("Cognitive sync stopped.")

    def _poll_execution(self, execution_id: str) -> None:
        execution_rows = umb.execute_read(
            """
            SELECT execution_id, status, current_node_id, error, started_at, finished_at, updated_at
            FROM pipeline_executions
            WHERE execution_id = ? AND ui_session_id = ?
            LIMIT 1
            """,
            (execution_id, self.ui_session_id),
        )
        if execution_rows:
            row = execution_rows[0]
            signature = tuple(row[key] for key in ("status", "current_node_id", "error", "started_at", "finished_at", "updated_at"))
            if signature != self._execution_signature:
                self._execution_signature = signature
                self.execution_status_updated.emit(
                    {
                        "execution_id": str(row["execution_id"] or execution_id),
                        "status": str(row["status"] or "unknown"),
                        "current_node_id": str(row["current_node_id"] or ""),
                        "error": str(row["error"] or ""),
                        "started_at": row["started_at"],
                        "finished_at": row["finished_at"],
                        "updated_at": row["updated_at"],
                    }
                )

        node_rows = umb.execute_read(
            """
            SELECT node_id, template_id, ordinal, status, summary, error, started_at, finished_at, updated_at
            FROM pipeline_node_runs
            WHERE execution_id = ?
            ORDER BY ordinal ASC
            """,
            (execution_id,),
        )
        for row in node_rows:
            node_id = str(row["node_id"] or "")
            signature = tuple(row[key] for key in ("status", "summary", "error", "started_at", "finished_at", "updated_at"))
            if self._node_signatures.get(node_id) == signature:
                continue
            self._node_signatures[node_id] = signature
            self.node_status_updated.emit(
                {
                    "execution_id": execution_id,
                    "node_id": node_id,
                    "template_id": str(row["template_id"] or ""),
                    "ordinal": int(row["ordinal"] or 0),
                    "status": str(row["status"] or "unknown"),
                    "summary": str(row["summary"] or ""),
                    "error": str(row["error"] or ""),
                    "started_at": row["started_at"],
                    "finished_at": row["finished_at"],
                    "updated_at": row["updated_at"],
                }
            )

        result_rows = umb.execute_read(
            """
            SELECT id, execution_id, node_id, output_port_id, payload_type, file_path, summary, metadata_json, timestamp
            FROM pipeline_results
            WHERE execution_id = ? AND ui_session_id = ? AND id > ?
            ORDER BY id ASC
            """,
            (execution_id, self.ui_session_id, self._last_result_id),
        )
        for row in result_rows:
            self._last_result_id = max(self._last_result_id, int(row["id"] or 0))
            metadata = row["metadata_json"]
            try:
                parsed_metadata = json.loads(str(metadata)) if metadata else {}
            except Exception:
                parsed_metadata = {"raw": str(metadata)}
            self.node_result_received.emit(
                {
                    "id": int(row["id"] or 0),
                    "execution_id": str(row["execution_id"] or execution_id),
                    "node_id": str(row["node_id"] or ""),
                    "output_port_id": str(row["output_port_id"] or "output"),
                    "payload_type": str(row["payload_type"] or "text"),
                    "file_path": str(row["file_path"] or ""),
                    "summary": str(row["summary"] or ""),
                    "metadata": parsed_metadata,
                    "timestamp": row["timestamp"],
                }
            )


__all__ = ["CognitiveSyncWorker"]
