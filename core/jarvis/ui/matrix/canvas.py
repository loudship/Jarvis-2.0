from __future__ import annotations

from typing import Any

from PyQt6.QtCore import pyqtSignal, pyqtSlot
from PyQt6.QtGui import QKeySequence, QShortcut
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from core.jarvis.plugins.base import PluginConfigField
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
from core.jarvis.ui.theme import BORDER, ERROR, MUTED_TEXT, SUCCESS


class NodeInspectorPanel(QWidget):
    config_changed = pyqtSignal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._node_item: JarvisNodeItem | None = None
        self._rows: list[QWidget] = []
        self.setObjectName("Card")
        self.setMinimumWidth(320)

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 14, 14, 14)
        root.setSpacing(10)

        title = QLabel("Node Inspector", self)
        title.setStyleSheet("font-size: 16px; font-weight: 700;")
        root.addWidget(title)

        self.subtitle = QLabel("Select a node to inspect its settings.", self)
        self.subtitle.setWordWrap(True)
        self.subtitle.setStyleSheet(f"color: {MUTED_TEXT}; font-size: 11px;")
        root.addWidget(self.subtitle)

        self.empty_label = QLabel("No node selected.", self)
        self.empty_label.setWordWrap(True)
        self.empty_label.setStyleSheet(f"color: {MUTED_TEXT};")
        root.addWidget(self.empty_label)

        self.scroll = QScrollArea(self)
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        root.addWidget(self.scroll, 1)

        self.body = QWidget(self.scroll)
        self.form = QFormLayout(self.body)
        self.form.setContentsMargins(0, 0, 0, 0)
        self.form.setSpacing(10)
        self.scroll.setWidget(self.body)

    def set_node(self, node_item: JarvisNodeItem | None) -> None:
        self._node_item = node_item
        self._clear_rows()
        if node_item is None:
            self.subtitle.setText("Select a node to inspect its settings.")
            self.empty_label.setText("No node selected.")
            self.empty_label.show()
            return

        self.subtitle.setText(f"{node_item.title} | {node_item.node_id}")
        schema = tuple(node_item.template.config_schema or ())
        if not schema:
            if node_item.config:
                self.empty_label.hide()
                for key, value in sorted(node_item.config.items()):
                    value_label = QLabel(str(value), self.body)
                    value_label.setWordWrap(True)
                    self.form.addRow(f"{key}:", value_label)
                    self._rows.append(value_label)
                return
            self.empty_label.setText("This node does not expose configurable controls yet.")
            self.empty_label.show()
            return

        self.empty_label.hide()
        for field in schema:
            editor = self._build_editor(field, node_item.config.get(field.field_id, field.normalized_default()))
            help_label = None
            if field.help_text:
                help_label = QLabel(field.help_text, self.body)
                help_label.setWordWrap(True)
                help_label.setStyleSheet(f"color: {MUTED_TEXT}; font-size: 10px;")
                wrapper = QWidget(self.body)
                wrapper_layout = QVBoxLayout(wrapper)
                wrapper_layout.setContentsMargins(0, 0, 0, 0)
                wrapper_layout.setSpacing(4)
                wrapper_layout.addWidget(editor)
                wrapper_layout.addWidget(help_label)
                self.form.addRow(f"{field.label}:", wrapper)
                self._rows.extend([wrapper, editor, help_label])
            else:
                self.form.addRow(f"{field.label}:", editor)
                self._rows.append(editor)

    def _clear_rows(self) -> None:
        while self.form.rowCount() > 0:
            self.form.removeRow(0)
        self._rows = []
        self.empty_label.hide()

    def _build_editor(self, field: PluginConfigField, value: Any) -> QWidget:
        if field.field_type == "bool":
            editor = QCheckBox(self.body)
            editor.setChecked(bool(value))
            editor.toggled.connect(lambda checked, field_id=field.field_id: self._set_value(field_id, bool(checked)))
            return editor

        if field.field_type == "select":
            editor = QComboBox(self.body)
            for option_value, option_label in field.options:
                editor.addItem(option_label, option_value)
            index = max(0, editor.findData(str(value)))
            editor.setCurrentIndex(index)
            editor.currentIndexChanged.connect(
                lambda _index, combo=editor, field_id=field.field_id: self._set_value(field_id, combo.currentData())
            )
            return editor

        if field.field_type == "int":
            editor = QSpinBox(self.body)
            editor.setRange(int(field.minimum if field.minimum is not None else -999999), int(field.maximum if field.maximum is not None else 999999))
            editor.setSingleStep(int(field.step if field.step is not None else 1))
            editor.setValue(int(value if value is not None else field.normalized_default()))
            editor.valueChanged.connect(lambda new_value, field_id=field.field_id: self._set_value(field_id, int(new_value)))
            return editor

        if field.field_type == "float":
            editor = QDoubleSpinBox(self.body)
            editor.setDecimals(2)
            editor.setRange(float(field.minimum if field.minimum is not None else -999999.0), float(field.maximum if field.maximum is not None else 999999.0))
            editor.setSingleStep(float(field.step if field.step is not None else 0.05))
            editor.setValue(float(value if value is not None else field.normalized_default()))
            editor.valueChanged.connect(lambda new_value, field_id=field.field_id: self._set_value(field_id, float(new_value)))
            return editor

        editor = QLineEdit(self.body)
        editor.setPlaceholderText(field.placeholder)
        editor.setText(str(value if value is not None else field.normalized_default()))
        editor.textChanged.connect(lambda text, field_id=field.field_id: self._set_value(field_id, str(text)))
        return editor

    def _set_value(self, field_id: str, value: Any) -> None:
        if self._node_item is None:
            return
        self._node_item.config[str(field_id)] = value
        self.config_changed.emit()


class NodeCanvasPage(QWidget):
    blueprint_submitted = pyqtSignal(dict)
    back_requested = pyqtSignal()
    cancel_requested = pyqtSignal(str)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.canvas_scene = JarvisCanvasScene(self)
        self.canvas_view = JarvisCanvasView(self.canvas_scene, self)
        self.inspector = NodeInspectorPanel(self)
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

        self.stop_button = QPushButton("Stop Pipeline", self)
        self.stop_button.setEnabled(False)
        self.stop_button.clicked.connect(self._emit_cancel_requested)
        toolbar.addWidget(self.stop_button)

        toolbar.addStretch(1)

        self.validation_label = QLabel("Canvas idle. Add a roster item to start a pipeline.", self)
        self.validation_label.setStyleSheet(f"color: {MUTED_TEXT}; font-size: 11px;")
        toolbar.addWidget(self.validation_label)

        content = QHBoxLayout()
        content.setSpacing(12)
        content.addWidget(self.canvas_view, 1)
        content.addWidget(self.inspector)
        root.addLayout(content, 1)

        self.canvas_scene.graph_changed.connect(self._refresh_validation)
        self.canvas_scene.graph_changed.connect(self._sync_inspector)
        self.canvas_scene.selectionChanged.connect(self._sync_inspector)
        self.canvas_scene.interaction_message.connect(self._handle_scene_message)
        self.inspector.config_changed.connect(self._refresh_validation)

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
        self._sync_inspector()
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
        self.set_can_cancel(bool(self._current_execution_id))
        for node_item in self.canvas_scene.iter_node_items():
            node_item.set_runtime_status("queued", "Queued for execution.")
        self.blueprint_submitted.emit(payload)
        self._set_status(
            f"Blueprint queued: {len(payload['nodes'])} node(s), {len(payload['edges'])} edge(s).",
            SUCCESS,
        )

    def set_can_cancel(self, can_cancel: bool) -> None:
        self.stop_button.setEnabled(bool(can_cancel))

    @pyqtSlot(dict)
    def handle_execution_status(self, payload: dict) -> None:
        if not self._matches_current_execution(payload):
            return
        status = str(payload.get("status") or "unknown").lower()
        current_node = str(payload.get("current_node_id") or "")
        error = str(payload.get("error") or "")
        if status in {"succeeded", "failed", "cancelled"}:
            self.set_can_cancel(False)
            self._current_execution_id = ""
        else:
            self.set_can_cancel(True)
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

    def _sync_inspector(self) -> None:
        self.inspector.set_node(self.canvas_scene.selected_node_item())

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

    def _emit_cancel_requested(self) -> None:
        if not self._current_execution_id:
            return
        self.cancel_requested.emit(self._current_execution_id)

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
    "NodeInspectorPanel",
    "NodeItem",
    "PortAnchorItem",
]


