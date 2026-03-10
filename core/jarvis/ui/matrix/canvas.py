from __future__ import annotations

import math
from typing import Any

from PyQt6.QtCore import QPoint, QPointF, QRectF, Qt, pyqtSignal, pyqtSlot
from PyQt6.QtGui import QColor, QFont, QKeySequence, QPainter, QPainterPath, QPen, QShortcut
from PyQt6.QtWidgets import (
    QGraphicsItem,
    QGraphicsObject,
    QGraphicsPathItem,
    QGraphicsScene,
    QGraphicsView,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from core.jarvis.ui.matrix.node_catalog import NodeTemplate, get_node_template
from core.jarvis.ui.matrix.pipeline_blueprint import PipelineBlueprintBuilder, PortSpec, PortType, is_port_compatible
from core.jarvis.ui.matrix.theme import ACCENT, BORDER, CARD_BG, ERROR, GRID, MUTED_TEXT, SUCCESS, TEXT, WINDOW_BG


def _port_color(port_type: PortType) -> str:
    if port_type == PortType.TEXT:
        return ACCENT
    if port_type == PortType.JSON:
        return "#84DCC6"
    if port_type == PortType.COMMAND:
        return "#F2C94C"
    return "#B0B7C3"


def _status_color(status: str) -> str:
    mapping = {
        "idle": MUTED_TEXT,
        "queued": "#F2C94C",
        "running": ACCENT,
        "succeeded": SUCCESS,
        "failed": ERROR,
        "cancelled": "#F2994A",
    }
    return mapping.get(str(status or "").lower(), MUTED_TEXT)


class EdgeItem(QGraphicsPathItem):
    def __init__(self, source_anchor: "PortAnchorItem", target_anchor: "PortAnchorItem | None" = None):
        super().__init__()
        self.source_anchor = source_anchor
        self.target_anchor = target_anchor
        self.port_type = source_anchor.spec.port_type
        self._preview_end = source_anchor.connection_pos()
        self.setZValue(0)
        self.setPen(self._edge_pen(preview=target_anchor is None))
        self.update_path()

    def _edge_pen(self, preview: bool) -> QPen:
        pen = QPen(QColor(_port_color(self.port_type)), 2.2)
        if preview:
            pen.setStyle(Qt.PenStyle.DashLine)
        return pen

    def set_preview_end(self, scene_pos: QPointF) -> None:
        self._preview_end = scene_pos
        self.update_path()

    def update_path(self) -> None:
        start = self.source_anchor.connection_pos()
        end = self.target_anchor.connection_pos() if self.target_anchor is not None else self._preview_end
        dx = max(60.0, abs(end.x() - start.x()) * 0.5)
        path = QPainterPath(start)
        path.cubicTo(
            QPointF(start.x() + dx, start.y()),
            QPointF(end.x() - dx, end.y()),
            end,
        )
        self.setPath(path)


class PortAnchorItem(QGraphicsObject):
    RADIUS = 7.0

    def __init__(self, node_item: "NodeItem", spec: PortSpec):
        super().__init__(node_item)
        self.node_item = node_item
        self.spec = spec
        self._hovered = False
        self.setAcceptedMouseButtons(Qt.MouseButton.LeftButton)
        self.setAcceptHoverEvents(True)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setZValue(3)

    def boundingRect(self) -> QRectF:
        radius = self.RADIUS
        return QRectF(-radius, -radius, radius * 2.0, radius * 2.0)

    def paint(self, painter: QPainter, _option, _widget=None) -> None:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = self.boundingRect()
        base_color = QColor(_port_color(self.spec.port_type))
        fill_color = QColor(base_color)
        if self._hovered:
            fill_color = fill_color.lighter(130)
        painter.setPen(QPen(QColor(BORDER), 1.4))
        painter.setBrush(fill_color)
        painter.drawEllipse(rect)

        inner = rect.adjusted(3.0, 3.0, -3.0, -3.0)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(WINDOW_BG if self.spec.direction == "input" else CARD_BG))
        painter.drawEllipse(inner)

    def connection_pos(self) -> QPointF:
        return self.mapToScene(QPointF(0.0, 0.0))

    def hoverEnterEvent(self, event) -> None:
        self._hovered = True
        self.update()
        super().hoverEnterEvent(event)

    def hoverLeaveEvent(self, event) -> None:
        self._hovered = False
        self.update()
        super().hoverLeaveEvent(event)

    def mousePressEvent(self, event) -> None:
        scene = self.scene()
        if event.button() == Qt.MouseButton.LeftButton and isinstance(scene, NodeCanvasScene):
            if self.spec.direction == "output":
                scene.begin_connection(self)
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        scene = self.scene()
        if event.button() == Qt.MouseButton.LeftButton and isinstance(scene, NodeCanvasScene):
            if self.spec.direction == "input":
                scene.complete_connection(self)
                event.accept()
                return
        super().mouseReleaseEvent(event)


class NodeItem(QGraphicsObject):
    def __init__(self, template: NodeTemplate, node_id: str, creation_index: int):
        super().__init__()
        self.template = template
        self.node_id = node_id
        self.template_id = template.template_id
        self.title = template.title
        self.creation_index = creation_index
        self.config = dict(template.config)
        self.runtime = dict(template.runtime)
        self.accent = QColor(template.accent)
        self.width = float(template.default_size[0])
        self.height = float(template.default_size[1])
        self._header_height = 40.0
        self.runtime_status = "idle"
        self.runtime_summary = "Awaiting execution."
        self._input_anchors: list[PortAnchorItem] = [PortAnchorItem(self, spec) for spec in template.inputs]
        self._output_anchors: list[PortAnchorItem] = [PortAnchorItem(self, spec) for spec in template.outputs]
        self._sync_geometry()

        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsMovable, True)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable, True)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemSendsGeometryChanges, True)
        self.setCacheMode(QGraphicsItem.CacheMode.DeviceCoordinateCache)
        self.setZValue(2)

    def _sync_geometry(self) -> None:
        port_rows = max(len(self._input_anchors), len(self._output_anchors), 1)
        self.height = max(self.height, 86.0 + (port_rows * 24.0))
        self._layout_ports()

    def _layout_ports(self) -> None:
        for index, anchor in enumerate(self._input_anchors):
            anchor.setPos(0.0, 66.0 + (index * 24.0))
        for index, anchor in enumerate(self._output_anchors):
            anchor.setPos(self.width, 66.0 + (index * 24.0))

    def set_runtime_status(self, status: str, summary: str = "") -> None:
        self.runtime_status = str(status or "idle").lower()
        if summary:
            self.runtime_summary = str(summary)
        self.update()

    def boundingRect(self) -> QRectF:
        return QRectF(0.0, 0.0, self.width, self.height)

    def paint(self, painter: QPainter, _option, _widget=None) -> None:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = self.boundingRect()

        border_color = QColor(self.accent if self.isSelected() else BORDER)
        body_color = QColor(CARD_BG)
        body_color.setAlpha(245)
        painter.setPen(QPen(border_color, 1.5))
        painter.setBrush(body_color)
        painter.drawRoundedRect(rect, 12.0, 12.0)

        header_rect = QRectF(0.0, 0.0, self.width, self._header_height)
        header_color = QColor(self.accent)
        header_color.setAlpha(34)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(header_color)
        painter.drawRoundedRect(header_rect, 12.0, 12.0)
        painter.setBrush(QColor(CARD_BG))
        painter.drawRect(QRectF(0.0, self._header_height - 10.0, self.width, 10.0))

        painter.setPen(QColor(TEXT))
        title_font = QFont("Segoe UI", 11)
        title_font.setBold(True)
        painter.setFont(title_font)
        painter.drawText(QRectF(16.0, 10.0, self.width - 110.0, 18.0), self.title)

        status_rect = QRectF(self.width - 86.0, 12.0, 70.0, 16.0)
        painter.setBrush(QColor(_status_color(self.runtime_status)))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawRoundedRect(status_rect, 8.0, 8.0)
        painter.setPen(QColor(WINDOW_BG))
        painter.setFont(QFont("Segoe UI", 7))
        painter.drawText(status_rect, int(Qt.AlignmentFlag.AlignCenter), self.runtime_status.upper())

        painter.setPen(QColor(MUTED_TEXT))
        meta_font = QFont("Segoe UI", 8)
        painter.setFont(meta_font)
        painter.drawText(QRectF(16.0, 24.0, self.width - 32.0, 14.0), f"{self.template_id}  |  {self.node_id}")

        label_font = QFont("Segoe UI", 9)
        painter.setFont(label_font)
        for anchor in self._input_anchors:
            pos = anchor.pos()
            painter.setPen(QColor(MUTED_TEXT))
            painter.drawText(QRectF(14.0, pos.y() - 10.0, (self.width / 2.0) - 18.0, 20.0), anchor.spec.label)

        for anchor in self._output_anchors:
            pos = anchor.pos()
            painter.setPen(QColor(MUTED_TEXT))
            painter.drawText(
                QRectF((self.width / 2.0), pos.y() - 10.0, (self.width / 2.0) - 18.0, 20.0),
                int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter),
                anchor.spec.label,
            )

        painter.setPen(QColor(_status_color(self.runtime_status)))
        painter.setFont(QFont("Segoe UI", 8))
        painter.drawText(QRectF(14.0, self.height - 24.0, self.width - 28.0, 16.0), self.runtime_summary[:88])

    def itemChange(self, change, value):
        if change == QGraphicsItem.GraphicsItemChange.ItemPositionHasChanged:
            scene = self.scene()
            if isinstance(scene, NodeCanvasScene):
                scene.handle_node_moved(self)
        return super().itemChange(change, value)

    def iter_ports(self) -> tuple[PortAnchorItem, ...]:
        return tuple(self._input_anchors + self._output_anchors)

    def export_config(self) -> dict[str, object]:
        return dict(self.config)

    def export_runtime(self) -> dict[str, object]:
        return dict(self.runtime)


class NodeCanvasScene(QGraphicsScene):
    graph_changed = pyqtSignal()
    interaction_message = pyqtSignal(str, str)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setSceneRect(QRectF(-800.0, -500.0, 2400.0, 1800.0))
        self._node_counter = 0
        self._preview_source_anchor: PortAnchorItem | None = None
        self._preview_edge: EdgeItem | None = None
        self._release_consumed = False

    def iter_node_items(self) -> list[NodeItem]:
        nodes = [item for item in self.items() if isinstance(item, NodeItem)]
        return sorted(nodes, key=lambda item: item.creation_index)

    def iter_edge_items(self) -> list[EdgeItem]:
        edges = [
            item
            for item in self.items()
            if isinstance(item, EdgeItem) and item.source_anchor is not None and item.target_anchor is not None
        ]
        return sorted(
            edges,
            key=lambda item: (
                item.source_anchor.node_item.creation_index,
                item.target_anchor.node_item.creation_index,
                item.source_anchor.spec.port_id,
                item.target_anchor.spec.port_id,
            ),
        )

    def find_node_item(self, node_id: str) -> NodeItem | None:
        return next((item for item in self.iter_node_items() if item.node_id == node_id), None)

    def add_node(self, template_id: str, scene_pos: QPointF | None = None) -> NodeItem:
        template = get_node_template(template_id)
        self._node_counter += 1
        node = NodeItem(template=template, node_id=f"{template_id}_{self._node_counter:03d}", creation_index=self._node_counter)
        self.addItem(node)
        node.setPos(scene_pos if scene_pos is not None else self.sceneRect().center())
        self.clearSelection()
        node.setSelected(True)
        self.graph_changed.emit()
        self.interaction_message.emit(f"Added {template.title} to canvas.", "info")
        return node

    def clear_graph(self) -> None:
        self.cancel_preview()
        for item in list(self.iter_edge_items()) + list(self.iter_node_items()):
            self.removeItem(item)
        self.graph_changed.emit()
        self.interaction_message.emit("Canvas cleared.", "info")

    def remove_selected_items(self) -> None:
        selected = list(self.selectedItems())
        if not selected:
            self.interaction_message.emit("Nothing selected.", "warning")
            return

        removal: set[QGraphicsItem] = set()
        for item in selected:
            if isinstance(item, NodeItem):
                removal.add(item)
                for edge in self.connected_edges_for_node(item):
                    removal.add(edge)
            elif isinstance(item, EdgeItem):
                removal.add(item)

        for item in removal:
            self.removeItem(item)

        self.graph_changed.emit()
        self.interaction_message.emit(f"Removed {len(removal)} canvas item(s).", "info")

    def begin_connection(self, source_anchor: PortAnchorItem) -> None:
        self.cancel_preview()
        self._preview_source_anchor = source_anchor
        self._preview_edge = EdgeItem(source_anchor, None)
        self.addItem(self._preview_edge)
        self._preview_edge.set_preview_end(source_anchor.connection_pos())
        self._release_consumed = False
        self.interaction_message.emit(f"Connecting from {source_anchor.spec.label}...", "info")

    def complete_connection(self, target_anchor: PortAnchorItem) -> bool:
        if self._preview_source_anchor is None:
            return False

        source_anchor = self._preview_source_anchor
        allowed, message = self.can_connect(source_anchor, target_anchor)
        if not allowed:
            self.cancel_preview()
            self.interaction_message.emit(message, "error")
            return False

        self.cancel_preview()
        edge = EdgeItem(source_anchor, target_anchor)
        self.addItem(edge)
        self._release_consumed = True
        self.graph_changed.emit()
        self.interaction_message.emit(message, "success")
        return True

    def can_connect(self, source_anchor: PortAnchorItem, target_anchor: PortAnchorItem) -> tuple[bool, str]:
        if source_anchor.spec.direction != "output":
            return False, "Connections must start from an output port."
        if target_anchor.spec.direction != "input":
            return False, "Connections must end on an input port."
        if source_anchor.node_item is target_anchor.node_item:
            return False, "Self-referential edges are not allowed."
        if not is_port_compatible(source_anchor.spec.port_type, target_anchor.spec.port_type):
            return False, "Port types are incompatible."
        for edge in self.iter_edge_items():
            if edge.source_anchor is source_anchor and edge.target_anchor is target_anchor:
                return False, "That edge already exists."
            if edge.target_anchor is target_anchor:
                return False, "Each input port accepts a single upstream edge."
        return True, "Connection added."

    def cancel_preview(self) -> None:
        if self._preview_edge is not None:
            self.removeItem(self._preview_edge)
        self._preview_source_anchor = None
        self._preview_edge = None
        self._release_consumed = False

    def connected_edges_for_node(self, node_item: NodeItem) -> list[EdgeItem]:
        connected: list[EdgeItem] = []
        for edge in self.iter_edge_items():
            if edge.source_anchor.node_item is node_item or edge.target_anchor.node_item is node_item:
                connected.append(edge)
        return connected

    def handle_node_moved(self, node_item: NodeItem) -> None:
        for edge in self.connected_edges_for_node(node_item):
            edge.update_path()

    def mouseMoveEvent(self, event) -> None:
        if self._preview_edge is not None:
            self._preview_edge.set_preview_end(event.scenePos())
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        super().mouseReleaseEvent(event)
        if self._preview_edge is None:
            return
        if self._release_consumed:
            self._release_consumed = False
            return
        self.cancel_preview()
        self.interaction_message.emit("Connection cancelled.", "warning")


class NodeCanvasView(QGraphicsView):
    def __init__(self, scene: NodeCanvasScene, parent: QWidget | None = None):
        super().__init__(scene, parent)
        self._is_panning = False
        self._pan_origin = QPoint()
        self._min_zoom = 0.35
        self._max_zoom = 2.75
        self._grid_spacing = 40

        self.setRenderHints(
            QPainter.RenderHint.Antialiasing
            | QPainter.RenderHint.TextAntialiasing
            | QPainter.RenderHint.SmoothPixmapTransform
        )
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setViewportUpdateMode(QGraphicsView.ViewportUpdateMode.BoundingRectViewportUpdate)
        self.setCacheMode(QGraphicsView.CacheModeFlag.CacheBackground)
        self.setOptimizationFlag(QGraphicsView.OptimizationFlag.DontAdjustForAntialiasing, True)
        self.setDragMode(QGraphicsView.DragMode.RubberBandDrag)
        self.setBackgroundBrush(QColor(WINDOW_BG))

    def drawBackground(self, painter: QPainter, rect: QRectF) -> None:
        painter.fillRect(rect, QColor(WINDOW_BG))
        pen = QPen(QColor(GRID), 1.0)
        painter.setPen(pen)
        spacing = self._grid_spacing
        left = int(math.floor(rect.left() / spacing) * spacing)
        top = int(math.floor(rect.top() / spacing) * spacing)
        right = int(math.ceil(rect.right()))
        bottom = int(math.ceil(rect.bottom()))
        for x in range(left, right + spacing, spacing):
            for y in range(top, bottom + spacing, spacing):
                painter.drawPoint(x, y)

    def wheelEvent(self, event) -> None:
        delta = event.angleDelta().y()
        if delta == 0:
            event.ignore()
            return
        step = 1.12 if delta > 0 else (1.0 / 1.12)
        projected = self.transform().m11() * step
        if projected < self._min_zoom or projected > self._max_zoom:
            event.accept()
            return
        self.scale(step, step)
        event.accept()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.MiddleButton:
            self._is_panning = True
            self._pan_origin = event.pos()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._is_panning:
            delta = event.pos() - self._pan_origin
            self._pan_origin = event.pos()
            self.horizontalScrollBar().setValue(self.horizontalScrollBar().value() - delta.x())
            self.verticalScrollBar().setValue(self.verticalScrollBar().value() - delta.y())
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.MiddleButton and self._is_panning:
            self._is_panning = False
            self.setCursor(Qt.CursorShape.ArrowCursor)
            event.accept()
            return
        super().mouseReleaseEvent(event)


class NodeCanvasPage(QWidget):
    blueprint_submitted = pyqtSignal(dict)
    back_requested = pyqtSignal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.canvas_scene = NodeCanvasScene(self)
        self.canvas_view = NodeCanvasView(self.canvas_scene, self)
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

    def add_node(self, template_id: str) -> NodeItem:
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
            self._set_status(f"Execution {status}: {current_node or 'waiting'}", _status_color(status))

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


__all__ = [
    "EdgeItem",
    "NodeCanvasPage",
    "NodeCanvasScene",
    "NodeCanvasView",
    "NodeItem",
    "PortAnchorItem",
]
