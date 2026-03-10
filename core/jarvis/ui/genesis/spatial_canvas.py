import json
import logging
import math
from pathlib import Path

from PyQt6.QtCore import QPoint, QRectF, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QPainter, QPen
from PyQt6.QtWidgets import (
    QGraphicsItem,
    QGraphicsRectItem,
    QGraphicsScene,
    QGraphicsTextItem,
    QGraphicsView,
)

logger = logging.getLogger("Spatial_Canvas")


class CanvasNodeItem(QGraphicsRectItem):
    """Selectable lore card with cyan highlight state."""

    def __init__(self, node_id: str, node_text: str, width: float, height: float):
        super().__init__(0.0, 0.0, width, height)
        self.node_id = node_id
        self.node_text = node_text

        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable, True)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsFocusable, True)
        self.setAcceptedMouseButtons(Qt.MouseButton.LeftButton)
        self.setZValue(10)

    def paint(self, painter: QPainter, option, widget=None):
        rect = self.rect()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        if self.isSelected():
            glow_pen = QPen(QColor(0, 180, 216, 95), 3.0)
            painter.setPen(glow_pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(rect.adjusted(-2, -2, 2, 2), 8, 8)

        border_color = QColor("#00B4D8") if self.isSelected() else QColor("#2D2D35")
        painter.setPen(QPen(border_color, 1.4))
        painter.setBrush(QColor("#121216"))
        painter.drawRoundedRect(rect, 7, 7)


class SpatialCanvasView(QGraphicsView):
    """
    Native .canvas renderer with middle-mouse panning and wheel zoom.
    Emits node_selected on card selection to synchronize detail panels.
    """

    node_selected = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._scene = QGraphicsScene(self)
        self.setScene(self._scene)

        self._is_panning = False
        self._pan_origin = QPoint()
        self._min_zoom = 0.30
        self._max_zoom = 2.80
        self._grid_spacing = 50
        self._loaded_path: Path | None = None
        self._node_items_by_id: dict[str, CanvasNodeItem] = {}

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
        self.setDragMode(QGraphicsView.DragMode.NoDrag)
        self.setBackgroundBrush(QColor("#0A0A0C"))
        self.setStyleSheet("background-color: #0A0A0C; border: 1px solid #2D2D35;")

        self._scene.selectionChanged.connect(self._emit_selection)
        self._scene.setSceneRect(QRectF(-400, -250, 2200, 1400))

    def load_canvas(self, filepath: str | Path) -> bool:
        path = Path(filepath)
        self._loaded_path = path
        self._scene.clear()
        self._node_items_by_id.clear()

        if not path.exists():
            logger.warning("Canvas file not found: %s", path)
            self._scene.setSceneRect(QRectF(-400, -250, 2200, 1400))
            return False

        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except Exception as exc:
            logger.error("Failed to parse canvas JSON %s: %s", path, exc)
            self._scene.setSceneRect(QRectF(-400, -250, 2200, 1400))
            return False

        nodes = payload.get("nodes", [])
        if not isinstance(nodes, list):
            nodes = []

        bounds: QRectF | None = None
        for i, node in enumerate(nodes):
            if not isinstance(node, dict):
                continue

            node_id = str(node.get("id") or f"node_{i}")
            text = str(node.get("text") or "")
            x = float(node.get("x", 0))
            y = float(node.get("y", 0))
            width = max(140.0, float(node.get("width", 360)))
            height = max(90.0, float(node.get("height", 180)))

            card = CanvasNodeItem(node_id=node_id, node_text=text, width=width, height=height)
            card.setPos(x, y)
            self._scene.addItem(card)
            self._node_items_by_id[node_id] = card

            text_item = QGraphicsTextItem(text, card)
            text_item.setDefaultTextColor(QColor("#DCDCDC"))
            text_item.setFont(QFont("Georgia", 10))
            text_item.setTextWidth(width - 22)
            text_item.setPos(11, 10)
            text_item.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
            text_item.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable, False)
            text_item.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
            text_item.setZValue(card.zValue() + 1)

            rect = card.sceneBoundingRect()
            bounds = rect if bounds is None else bounds.united(rect)

        if bounds is None:
            self._scene.setSceneRect(QRectF(-400, -250, 2200, 1400))
        else:
            self._scene.setSceneRect(bounds.adjusted(-220, -180, 220, 180))

        self.resetTransform()
        self.centerOn(self._scene.sceneRect().center())
        return True

    def drawBackground(self, painter: QPainter, rect: QRectF):
        painter.fillRect(rect, QColor("#0A0A0C"))

        pen = QPen(QColor("#1A1A20"))
        pen.setWidth(1)
        painter.setPen(pen)

        spacing = self._grid_spacing
        left = int(math.floor(rect.left() / spacing) * spacing)
        top = int(math.floor(rect.top() / spacing) * spacing)
        right = int(math.ceil(rect.right()))
        bottom = int(math.ceil(rect.bottom()))

        for x in range(left, right + spacing, spacing):
            for y in range(top, bottom + spacing, spacing):
                painter.drawPoint(x, y)

    def wheelEvent(self, event):
        delta = event.angleDelta().y()
        if delta == 0:
            event.ignore()
            return

        step = 1.14 if delta > 0 else (1.0 / 1.14)
        current_zoom = self.transform().m11()
        projected = current_zoom * step

        if projected < self._min_zoom or projected > self._max_zoom:
            event.accept()
            return

        self.scale(step, step)
        event.accept()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.MiddleButton:
            self._is_panning = True
            self._pan_origin = event.pos()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._is_panning:
            delta = event.pos() - self._pan_origin
            self._pan_origin = event.pos()
            self.horizontalScrollBar().setValue(self.horizontalScrollBar().value() - delta.x())
            self.verticalScrollBar().setValue(self.verticalScrollBar().value() - delta.y())
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.MiddleButton and self._is_panning:
            self._is_panning = False
            self.setCursor(Qt.CursorShape.ArrowCursor)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def _emit_selection(self):
        selected = self._scene.selectedItems()
        if not selected:
            return

        item = selected[-1]
        if isinstance(item, CanvasNodeItem):
            payload = item.node_text.strip() or item.node_id
            self.node_selected.emit(payload)

