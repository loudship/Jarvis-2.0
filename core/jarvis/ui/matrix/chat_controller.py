from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from PyQt6.QtCore import QObject, QTimer, pyqtSignal, pyqtSlot

from core.jarvis.ui.matrix.node_catalog import get_node_template
from core.jarvis.ui.matrix.stream_buffer import StreamBuffer
from core.jarvis.umb.umb_daemon import umb


class OmniAgentChatController(QObject):
    snapshot_ready = pyqtSignal(list)
    operations_ready = pyqtSignal(list)
    blueprint_requested = pyqtSignal(dict)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.stream_buffer = StreamBuffer(parent=self)
        self.stream_buffer.flushed.connect(self._handle_stream_batch)
        self._history: list[dict[str, Any]] = self._default_history()
        self._active_stream_key: str | None = None
        self._ui_session_id = "preview-session"
        self._heartbeat_key = "matrix_ui:preview-session"
        self._chat_session_id = ""
        self._workspace_root = "C:/Jarvis"
        self._last_voice_event_id = self._bootstrap_voice_cursor()

        self._voice_event_timer = QTimer(self)
        self._voice_event_timer.setInterval(750)
        self._voice_event_timer.timeout.connect(self._poll_voice_transcriptions)
        self._voice_event_timer.start()

    def configure_pipeline_context(
        self,
        *,
        ui_session_id: str,
        heartbeat_key: str,
        chat_session_id: str,
        workspace_root: str,
    ) -> None:
        self._ui_session_id = str(ui_session_id or "preview-session")
        self._heartbeat_key = str(heartbeat_key or "matrix_ui:preview-session")
        self._chat_session_id = str(chat_session_id or "")
        self._workspace_root = str(workspace_root or "C:/Jarvis")

    def snapshot(self) -> list[dict[str, Any]]:
        return [dict(operation) for operation in self._history]

    @pyqtSlot()
    def reset(self) -> None:
        self.stream_buffer.clear()
        self._active_stream_key = None
        self._history = self._default_history()
        self.snapshot_ready.emit(self.snapshot())

    @pyqtSlot(str)
    def add_local_note(self, text: str) -> None:
        note = str(text or "").strip()
        if not note:
            return
        operations = self._close_active_stream()
        operations.append({"type": "line", "text": f"[local] {note}"})
        self._append_operations(operations)

    @pyqtSlot(str)
    def queue_user_prompt(self, text: str) -> None:
        prompt = str(text or "").strip()
        if not prompt:
            return
        operations = self._close_active_stream()
        operations.append({"type": "line", "text": f"[local] {prompt}"})
        self._append_operations(operations)
        self.blueprint_requested.emit(self._build_user_input_blueprint(prompt))

    @pyqtSlot(dict)
    def handle_execution_status(self, payload: dict) -> None:
        status = str(payload.get("status") or "unknown").upper()
        execution_id = str(payload.get("execution_id") or "")[:8]
        current_node = str(payload.get("current_node_id") or "")
        error = str(payload.get("error") or "")
        if error:
            text = f"[pipeline] {status} {execution_id} | {current_node} | {error}"
        else:
            text = f"[pipeline] {status} {execution_id} | {current_node or 'waiting'}"
        operations = self._close_active_stream()
        operations.append({"type": "line", "text": text})
        self._append_operations(operations)

    @pyqtSlot(dict)
    def handle_node_status(self, payload: dict) -> None:
        node_id = str(payload.get("node_id") or "")
        status = str(payload.get("status") or "unknown").upper()
        summary = str(payload.get("summary") or payload.get("error") or "")
        operations = self._close_active_stream()
        operations.append({"type": "line", "text": f"[node] {status} {node_id} | {summary}"})
        self._append_operations(operations)

    @pyqtSlot(dict)
    def handle_node_result(self, payload: dict) -> None:
        node_id = str(payload.get("node_id") or "")
        port_id = str(payload.get("output_port_id") or "output")
        summary = str(payload.get("summary") or "result ready")
        file_path = str(payload.get("file_path") or "")
        metadata = payload.get("metadata") or {}
        event = str(metadata.get("event") or "")
        stream_key = f"{node_id}.{port_id}"

        if event == "stream_chunk":
            self.stream_buffer.enqueue(stream_key, summary, metadata)
            return
        if event == "stream_end":
            self.stream_buffer.end_stream(stream_key)
            return

        render_as = str(metadata.get("render_as") or "").strip().lower()
        if render_as == "markdown" and file_path:
            replace_stream_key = str(metadata.get("replace_stream_key") or stream_key)
            self._discard_stream_history(replace_stream_key)
            markdown_text = self._read_markdown_payload(file_path, summary=summary)
            self._append_operations(
                [
                    {
                        "type": "markdown",
                        "text": markdown_text,
                        "stream_key": replace_stream_key,
                        "file_path": file_path,
                    }
                ]
            )
            return

        operations = self._close_active_stream()
        operations.append({"type": "line", "text": f"[result] {stream_key} | {summary} | {file_path}"})
        self._append_operations(operations)

    @pyqtSlot(list)
    def _handle_stream_batch(self, batch: list[dict[str, Any]]) -> None:
        operations: list[dict[str, Any]] = []
        for item in batch:
            stream_key = str(item.get("stream_key") or "")
            kind = str(item.get("kind") or "chunk")
            if kind == "end":
                if self._active_stream_key == stream_key:
                    operations.extend(self._close_active_stream())
                continue
            if self._active_stream_key != stream_key:
                operations.extend(self._close_active_stream())
                operations.append({"type": "stream_start", "stream_key": stream_key})
                self._active_stream_key = stream_key
            operations.append({"type": "stream_text", "stream_key": stream_key, "text": str(item.get("text") or "")})
        self._append_operations(operations)

    @pyqtSlot()
    def _poll_voice_transcriptions(self) -> None:
        try:
            rows = umb.execute_write(
                """
                UPDATE system_events
                SET claimed_by = ?
                WHERE event_type = 'voice_transcription'
                  AND id > ?
                  AND claimed_by IS NULL
                RETURNING text_payload, id
                """,
                (self._ui_session_id, self._last_voice_event_id),
            )
        except Exception:
            return

        max_event_id = self._last_voice_event_id
        for row in rows:
            row_id = int(row["id"] or 0)
            max_event_id = max(max_event_id, row_id)
            text = self._extract_voice_text(row["text_payload"])
            if text:
                self.queue_user_prompt(text)
        self._last_voice_event_id = max_event_id

    def _build_user_input_blueprint(self, prompt: str) -> dict[str, Any]:
        user_template = get_node_template("user_input")
        omni_template = get_node_template("omni_agent")
        execution_id = str(uuid4())
        submitted_at = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        graph_id = f"chat_graph_{uuid4().hex[:12]}"
        user_node_id = "user_input_001"
        omni_node_id = "omni_agent_001"

        user_config = dict(user_template.config)
        user_config.update({"prompt": prompt, "source": "omni_agent_chat_dock"})
        omni_config = dict(omni_template.config)

        return {
            "schema_version": "3.0",
            "execution_id": execution_id,
            "graph_id": graph_id,
            "ui_session_id": self._ui_session_id,
            "heartbeat_key": self._heartbeat_key,
            "submitted_at": submitted_at,
            "topological_order": [user_node_id, omni_node_id],
            "nodes": [
                self._build_node_payload(user_template, user_node_id, -140.0, 0.0, user_config),
                self._build_node_payload(omni_template, omni_node_id, 180.0, 0.0, omni_config),
            ],
            "edges": [
                {
                    "id": f"{user_node_id}:prompt->{omni_node_id}:prompt",
                    "source_node_id": user_node_id,
                    "source_port_id": "prompt",
                    "target_node_id": omni_node_id,
                    "target_port_id": "prompt",
                    "port_type": "text",
                }
            ],
            "ui_context": {
                "source": "matrix_window",
                "surface": "omni_agent_chat_dock",
                "submitted_from": "chat_dock_log",
                "chat_session_id": self._chat_session_id,
                "workspace_root": self._workspace_root,
                "node_count": 2,
                "edge_count": 1,
                "entrypoint": "user_input_log",
            },
        }

    @staticmethod
    def _build_node_payload(template, node_id: str, x: float, y: float, config: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": node_id,
            "template_id": template.template_id,
            "title": template.title,
            "position": {"x": float(x), "y": float(y)},
            "size": {"width": float(template.default_size[0]), "height": float(template.default_size[1])},
            "ports": [port.to_dict() for port in template.all_ports()],
            "config": dict(config),
            "runtime": dict(template.runtime),
        }

    def _close_active_stream(self) -> list[dict[str, Any]]:
        if self._active_stream_key is None:
            return []
        operation = {"type": "stream_end", "stream_key": self._active_stream_key}
        self._active_stream_key = None
        return [operation]

    def _discard_stream_history(self, stream_key: str) -> None:
        target = str(stream_key or "").strip()
        if not target:
            return
        self.stream_buffer.drop_stream(target)
        if self._active_stream_key == target:
            self._active_stream_key = None
        self._history = [
            dict(operation)
            for operation in self._history
            if str(operation.get("stream_key") or "") != target
        ]

    def _append_operations(self, operations: list[dict[str, Any]]) -> None:
        if not operations:
            self.snapshot_ready.emit(self.snapshot())
            return
        normalized = [dict(operation) for operation in operations]
        self._history.extend(normalized)
        self.operations_ready.emit(normalized)
        self.snapshot_ready.emit(self.snapshot())

    def _bootstrap_voice_cursor(self) -> int:
        try:
            rows = umb.execute_read(
                """
                SELECT COALESCE(MAX(id), 0) AS max_id
                FROM system_events
                WHERE event_type = 'voice_transcription'
                """
            )
        except Exception:
            return 0
        if not rows:
            return 0
        return int(rows[0]["max_id"] or 0)

    @staticmethod
    def _extract_voice_text(payload: Any) -> str:
        if isinstance(payload, bytes):
            payload = payload.decode("utf-8", errors="ignore")
        if isinstance(payload, str):
            raw = payload.strip()
            if not raw:
                return ""
            try:
                parsed = json.loads(raw)
            except Exception:
                return raw
        elif isinstance(payload, dict):
            parsed = payload
        else:
            return str(payload or "").strip()
        return str(parsed.get("text") or "").strip()

    @staticmethod
    def _read_markdown_payload(file_path: str, *, summary: str) -> str:
        try:
            return Path(file_path).read_text(encoding="utf-8").strip()
        except Exception:
            return str(summary or "").strip()

    @staticmethod
    def _default_history() -> list[dict[str, Any]]:
        return [
            {"type": "line", "text": "[system] Matrix Dashboard online."},
            {"type": "line", "text": "[system] UI process locked to visualization and blueprint generation only."},
        ]


__all__ = ["OmniAgentChatController"]
