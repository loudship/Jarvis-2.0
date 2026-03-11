from __future__ import annotations

from PyQt6.QtCore import pyqtSignal, pyqtSlot
from PyQt6.QtGui import QKeySequence, QShortcut
from PyQt6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from core.jarvis.ui.matrix.graphics import (
    EdgeItem,
    JarvisCanvasScene,
    JarvisCanvasView,
    JarvisEdgeItem,
    JarvisNodeItem,
    JarvisPortAnchorItem,
    NodeCanvasScene,
    NodeCanvasView,
    NodeItem,
    PortAnchorItem,
)
from core.jarvis.ui.matrix.pipeline_blueprint import PipelineBlueprintBuilder
from core.jarvis.ui.theme import ERROR, MUTED_TEXT, SUCCESS


class NodeCanvasPage(QWidget):
    blueprint_submitted = pyqtSignal(dict)
    back_requested = pyqtSignal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.canvas_scene = JarvisCanvasScene(self)
        self.canvas_view = JarvisCanvasView(self.canvas_scene, self)
        self._ui_session_id = ""
        self._heartbeat_key = ""
        self._chat_session_id = ""
        self._workspace_root = "C:/Jarvis"
        self._current_execution_id = ""

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(12)

        toolbar = QHBoxLayout()
        toolbar.setSpacing(8)
        root.addLayout(toolbar)

        self.back_button = QPushButton("Back to Chat", self)
        self.back_button.clicked.connect(self.back_requested.emit)
        toolbar.addWidget(self.back_button)

        self.delete_button = QPushButton("Delete Selected", self)
        self.delete_button.clicked.connect(self.canvas_scene.remove_selected_items)
        toolbar.addWidget(self.delete_button)

        self.clear_button = QPushButton("Clear Canvas", self)
        self.clear_button.clicked.connect(self.canvas_scene.clear_graph)
        toolbar.addWidget(self.clear_button)

        self.queue_button = QPushButton("Queue Blueprint", self)
        self.queue_button.setObjectName("AccentButton")
        self.queue_button.clicked.connect(self.queue_blueprint)
        toolbar.addWidget(self.queue_button)

        toolbar.addStretch(1)

        self.validation_label = QLabel("Canvas idle. Add a roster item to start a pipeline.", self)
        self.validation_label.setStyleSheet(f"color: {MUTED_TEXT}; font-size: 11px;")
        toolbar.addWidget(self.validation_label)

        root.addWidget(self.canvas_view, 1)

        self.canvas_scene.graph_changed.connect(self._refresh_validation)
        self.canvas_scene.interaction_message.connect(self._handle_scene_message)

        delete_shortcut = QShortcut(QKeySequence("Delete"), self)
        delete_shortcut.activated.connect(self.canvas_scene.remove_selected_items)
        back_shortcut = QShortcut(QKeySequence("Escape"), self)
        back_shortcut.activated.connect(self.back_requested.emit)

    def configure_submission_context(
        self,
        *,
        ui_session_id: str,
        heartbeat_key: str,
        chat_session_id: str,
        workspace_root: str,
    ) -> None:
        self._ui_session_id = ui_session_id
        self._heartbeat_key = heartbeat_key
        self._chat_session_id = chat_session_id
        self._workspace_root = workspace_root

    def add_node(self, template_id: str) -> JarvisNodeItem:
        center = self.canvas_view.mapToScene(self.canvas_view.viewport().rect().center())
        node = self.canvas_scene.add_node(template_id, center)
        self._refresh_validation()
        return node

    def queue_blueprint(self) -> None:
        try:
            blueprint = PipelineBlueprintBuilder.build(
                self.canvas_scene,
                self._ui_context(),
                ui_session_id=self._ui_session_id,
                heartbeat_key=self._heartbeat_key,
            )
        except ValueError as exc:
            self._set_status(str(exc), ERROR)
            return

        payload = blueprint.to_dict()
        self._current_execution_id = str(payload.get("execution_id") or "")
        for node_item in self.canvas_scene.iter_node_items():
            node_item.set_runtime_status("queued", "Queued for execution.")
        self.blueprint_submitted.emit(payload)
        self._set_status(
            f"Blueprint queued: {len(payload['nodes'])} node(s), {len(payload['edges'])} edge(s).",
            SUCCESS,
        )

    @pyqtSlot(dict)
    def handle_execution_status(self, payload: dict) -> None:
        if not self._matches_current_execution(payload):
            return
        status = str(payload.get("status") or "unknown").lower()
        current_node = str(payload.get("current_node_id") or "")
        error = str(payload.get("error") or "")
        if error:
            self._set_status(f"Execution {status}: {current_node} | {error}", ERROR if status == "failed" else MUTED_TEXT)
        else:
            self._set_status(f"Execution {status}: {current_node or 'waiting'}", self._status_color(status))

    @pyqtSlot(dict)
    def handle_node_status(self, payload: dict) -> None:
        if not self._matches_current_execution(payload):
            return
        node_item = self.canvas_scene.find_node_item(str(payload.get("node_id") or ""))
        if node_item is None:
            return
        summary = str(payload.get("summary") or payload.get("error") or "")
        node_item.set_runtime_status(str(payload.get("status") or "unknown"), summary)

    @pyqtSlot(dict)
    def handle_node_result(self, payload: dict) -> None:
        if not self._matches_current_execution(payload):
            return
        node_item = self.canvas_scene.find_node_item(str(payload.get("node_id") or ""))
        if node_item is None:
            return
        summary = str(payload.get("summary") or "Result ready.")
        node_item.set_runtime_status(node_item.runtime_status or "succeeded", summary)

    def _matches_current_execution(self, payload: dict) -> bool:
        execution_id = str(payload.get("execution_id") or "")
        return not self._current_execution_id or execution_id == self._current_execution_id

    def _refresh_validation(self) -> None:
        node_count = len(self.canvas_scene.iter_node_items())
        edge_count = len(self.canvas_scene.iter_edge_items())
        if node_count == 0:
            self._set_status("Canvas idle. Add a roster item to start a pipeline.", MUTED_TEXT)
            return
        try:
            blueprint = PipelineBlueprintBuilder.build(
                self.canvas_scene,
                self._ui_context(),
                ui_session_id=self._ui_session_id or "preview-session",
                heartbeat_key=self._heartbeat_key or "matrix_ui:preview-session",
            )
            self._set_status(
                f"DAG valid: {node_count} node(s), {edge_count} edge(s), order={blueprint.topological_order}",
                SUCCESS,
            )
        except ValueError as exc:
            self._set_status(str(exc), ERROR)

    def _ui_context(self) -> dict[str, object]:
        return {
            "source": "matrix_window",
            "surface": "matrix_window",
            "submitted_from": "node_canvas",
            "chat_session_id": self._chat_session_id,
            "workspace_root": self._workspace_root,
            "node_count": len(self.canvas_scene.iter_node_items()),
            "edge_count": len(self.canvas_scene.iter_edge_items()),
            "zoom": round(self.canvas_view.transform().m11(), 3),
        }

    def _handle_scene_message(self, text: str, tone: str) -> None:
        tone_color = {"error": ERROR, "success": SUCCESS, "warning": "#F2C94C"}.get(tone, MUTED_TEXT)
        self._set_status(text, tone_color)

    def _set_status(self, text: str, color: str) -> None:
        self.validation_label.setText(text)
        self.validation_label.setStyleSheet(f"color: {color}; font-size: 11px;")

    @staticmethod
    def _status_color(status: str) -> str:
        mapping = {
            "idle": MUTED_TEXT,
            "queued": "#F2C94C",
            "running": "#6EC1FF",
            "succeeded": SUCCESS,
            "failed": ERROR,
            "cancelled": "#F2994A",
        }
        return mapping.get(str(status or "").lower(), MUTED_TEXT)


__all__ = [
    "EdgeItem",
    "JarvisCanvasScene",
    "JarvisCanvasView",
    "JarvisEdgeItem",
    "JarvisNodeItem",
    "JarvisPortAnchorItem",
    "NodeCanvasPage",
    "NodeCanvasScene",
    "NodeCanvasView",
    "NodeItem",
    "PortAnchorItem",
]
