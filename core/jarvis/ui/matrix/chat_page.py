from __future__ import annotations

import html
import re

from PyQt6.QtCore import Qt, pyqtSignal, pyqtSlot
from PyQt6.QtGui import QTextCursor, QTextDocument
from PyQt6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from core.jarvis.ui.matrix.chat_controller import OmniAgentChatController


class _ControllerBoundTranscript(QTextBrowser):
    def __init__(self, placeholder: str, parent: QWidget | None = None):
        super().__init__(parent)
        self._controller: OmniAgentChatController | None = None
        self.setReadOnly(True)
        self.setPlaceholderText(placeholder)
        self.setOpenExternalLinks(True)
        self.setOpenLinks(False)

    def bind_controller(self, controller: OmniAgentChatController | None) -> None:
        if self._controller is controller:
            return
        if self._controller is not None:
            try:
                self._controller.snapshot_ready.disconnect(self.apply_snapshot)
            except TypeError:
                pass
        self._controller = controller
        if controller is not None:
            controller.snapshot_ready.connect(self.apply_snapshot)
            self.apply_snapshot(controller.snapshot())
        else:
            self.clear()

    @pyqtSlot(list)
    def apply_snapshot(self, operations: list[dict]) -> None:
        self.setHtml(self._render_snapshot(operations))
        self.moveCursor(QTextCursor.MoveOperation.End)
        self.ensureCursorVisible()

    @classmethod
    def _render_snapshot(cls, operations: list[dict]) -> str:
        parts = ["<html><body>"]
        active_stream_key: str | None = None
        active_stream_chunks: list[str] = []

        def flush_stream() -> None:
            nonlocal active_stream_key, active_stream_chunks
            if active_stream_key is None:
                return
            stream_text = f"[stream] {active_stream_key} | {''.join(active_stream_chunks)}"
            parts.append(cls._plain_block(stream_text))
            active_stream_key = None
            active_stream_chunks = []

        for operation in operations:
            kind = str(operation.get("type") or "line")
            if kind == "line":
                flush_stream()
                parts.append(cls._plain_block(str(operation.get("text") or "")))
                continue
            if kind == "stream_start":
                flush_stream()
                active_stream_key = str(operation.get("stream_key") or "")
                active_stream_chunks = []
                continue
            if kind == "stream_text":
                stream_key = str(operation.get("stream_key") or "")
                if active_stream_key != stream_key:
                    flush_stream()
                    active_stream_key = stream_key
                    active_stream_chunks = []
                active_stream_chunks.append(str(operation.get("text") or ""))
                continue
            if kind == "stream_end":
                flush_stream()
                continue
            if kind == "markdown":
                flush_stream()
                parts.append(cls._markdown_block(str(operation.get("text") or "")))
        flush_stream()
        parts.append("</body></html>")
        return "".join(parts)

    @staticmethod
    def _plain_block(text: str) -> str:
        escaped = html.escape(str(text or ""))
        return f'<div style="white-space: pre-wrap; margin: 0 0 8px 0;">{escaped}</div>'

    @classmethod
    def _markdown_block(cls, markdown_text: str) -> str:
        document = QTextDocument()
        document.setMarkdown(str(markdown_text or ""))
        rendered = document.toHtml()
        match = re.search(r"<body[^>]*>(.*)</body>", rendered, flags=re.IGNORECASE | re.DOTALL)
        body = match.group(1) if match else rendered
        return f'<div style="margin: 0 0 8px 0;">{body}</div>'


class OmniAgentChatPage(QWidget):
    open_canvas_requested = pyqtSignal()

    def __init__(self, controller: OmniAgentChatController | None = None, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("Card")
        self._controller = controller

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

        self.transcript = _ControllerBoundTranscript("Local chat notes will appear here.", self)
        self.transcript.bind_controller(controller)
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

    def bind_controller(self, controller: OmniAgentChatController | None) -> None:
        self._controller = controller
        self.transcript.bind_controller(controller)

    def _submit_note(self) -> None:
        text = self.input.text().strip()
        if not text:
            return
        if self._controller is not None:
            self._controller.add_local_note(text)
        else:
            self.transcript.setPlainText(f"[local] {text}")
        self.input.clear()


class OmniAgentChatDockPanel(QWidget):
    def __init__(self, controller: OmniAgentChatController | None = None, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("Card")
        self._controller = controller

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(10)

        heading = QLabel("Omni-Agent Chat", self)
        heading.setStyleSheet("font-size: 16px; font-weight: 700;")
        root.addWidget(heading)

        hint = QLabel("Type a prompt and Log to queue a user_input -> Omni-Agent run without leaving the dock.", self)
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #9E9E9E; font-size: 11px;")
        root.addWidget(hint)

        self.transcript = _ControllerBoundTranscript("Streaming transcript will appear here.", self)
        self.transcript.bind_controller(controller)
        root.addWidget(self.transcript, 1)

        controls = QHBoxLayout()
        controls.setSpacing(8)
        self.input = QLineEdit(self)
        self.input.setPlaceholderText("Queue a quick Omni-Agent prompt...")
        self.input.returnPressed.connect(self._submit_note)
        controls.addWidget(self.input, 1)

        self.submit_button = QPushButton("Log", self)
        self.submit_button.clicked.connect(self._submit_note)
        controls.addWidget(self.submit_button)
        root.addLayout(controls)

    def bind_controller(self, controller: OmniAgentChatController | None) -> None:
        self._controller = controller
        self.transcript.bind_controller(controller)

    def _submit_note(self) -> None:
        text = self.input.text().strip()
        if not text:
            return
        if self._controller is not None:
            self._controller.queue_user_prompt(text)
        else:
            self.transcript.setPlainText(f"[local] {text}")
        self.input.clear()


__all__ = ["OmniAgentChatDockPanel", "OmniAgentChatPage"]
