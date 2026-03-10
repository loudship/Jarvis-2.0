from __future__ import annotations

from PyQt6.QtCore import Qt, pyqtSignal, pyqtSlot
from PyQt6.QtGui import QTextCursor
from PyQt6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)


class OmniAgentChatPage(QWidget):
    open_canvas_requested = pyqtSignal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("Card")
        self._active_stream_key: str | None = None

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 20, 20, 20)
        root.setSpacing(14)

        heading = QLabel("Omni-Agent Chat", self)
        heading.setStyleSheet("font-size: 22px; font-weight: 700;")
        root.addWidget(heading)

        subheading = QLabel(
            "This lightweight local shell is the default landing page. "
            "Open the node canvas when you want to build a pipeline blueprint.",
            self,
        )
        subheading.setWordWrap(True)
        subheading.setStyleSheet("color: #9E9E9E;")
        root.addWidget(subheading)

        self.transcript = QPlainTextEdit(self)
        self.transcript.setReadOnly(True)
        self.transcript.setPlaceholderText("Local chat notes will appear here.")
        self.transcript.setPlainText(
            "[system] Matrix Dashboard online.\n"
            "[system] UI process locked to visualization and blueprint generation only.\n"
        )
        root.addWidget(self.transcript, 1)

        controls = QHBoxLayout()
        controls.setSpacing(10)

        self.input = QLineEdit(self)
        self.input.setPlaceholderText("Log a local note or capture intent...")
        self.input.returnPressed.connect(self._submit_note)
        controls.addWidget(self.input, 1)

        self.submit_button = QPushButton("Add Note", self)
        self.submit_button.clicked.connect(self._submit_note)
        controls.addWidget(self.submit_button)

        self.open_canvas_button = QPushButton("Open Node Canvas", self)
        self.open_canvas_button.setObjectName("AccentButton")
        self.open_canvas_button.clicked.connect(self.open_canvas_requested.emit)
        controls.addWidget(self.open_canvas_button)

        root.addLayout(controls)

        footer = QLabel("Use the right roster to drop agents directly into the canvas.", self)
        footer.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        footer.setStyleSheet("color: #9E9E9E; font-size: 11px;")
        root.addWidget(footer)

    def _submit_note(self) -> None:
        text = self.input.text().strip()
        if not text:
            return
        self.transcript.appendPlainText(f"[local] {text}")
        self.input.clear()

    def _move_to_end(self) -> None:
        self.transcript.moveCursor(QTextCursor.MoveOperation.End)
        self.transcript.ensureCursorVisible()

    @pyqtSlot(dict)
    def append_execution_status(self, payload: dict) -> None:
        status = str(payload.get("status") or "unknown").upper()
        execution_id = str(payload.get("execution_id") or "")[:8]
        current_node = str(payload.get("current_node_id") or "")
        error = str(payload.get("error") or "")
        if error:
            self.transcript.appendPlainText(f"[pipeline] {status} {execution_id} | {current_node} | {error}")
        else:
            self.transcript.appendPlainText(f"[pipeline] {status} {execution_id} | {current_node or 'waiting'}")

    @pyqtSlot(dict)
    def append_node_status(self, payload: dict) -> None:
        node_id = str(payload.get("node_id") or "")
        status = str(payload.get("status") or "unknown").upper()
        summary = str(payload.get("summary") or "")
        self.transcript.appendPlainText(f"[node] {status} {node_id} | {summary}")

    @pyqtSlot(dict)
    def append_node_result(self, payload: dict) -> None:
        node_id = str(payload.get("node_id") or "")
        port_id = str(payload.get("output_port_id") or "output")
        summary = str(payload.get("summary") or "result ready")
        file_path = str(payload.get("file_path") or "")
        metadata = payload.get("metadata") or {}
        event = str(metadata.get("event") or "")
        stream_key = f"{node_id}.{port_id}"

        if event == "stream_chunk":
            self._move_to_end()
            if self._active_stream_key != stream_key:
                if self._active_stream_key is not None:
                    self.transcript.insertPlainText("\n")
                self.transcript.insertPlainText(f"[stream] {stream_key} | ")
                self._active_stream_key = stream_key
            self.transcript.insertPlainText(summary)
            self.transcript.ensureCursorVisible()
            return

        if self._active_stream_key is not None:
            self._move_to_end()
            self.transcript.insertPlainText("\n")
            self._active_stream_key = None
        self.transcript.appendPlainText(f"[result] {stream_key} | {summary} | {file_path}")


__all__ = ["OmniAgentChatPage"]
