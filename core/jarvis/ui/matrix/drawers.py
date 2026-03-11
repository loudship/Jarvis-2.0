from __future__ import annotations

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import QDockWidget, QHBoxLayout, QLabel, QPushButton, QWidget

from core.jarvis.ui.matrix.roster_panel import AgentRosterPanel
from core.jarvis.ui.matrix.telemetry_panel import TelemetryPanel
from core.jarvis.ui.theme import BORDER, CARD_BG, SURFACE_BG, TEXT


class MatrixDockTitleBar(QWidget):
    toggle_requested = pyqtSignal()

    def __init__(self, title: str, side: Qt.DockWidgetArea, parent: QWidget | None = None):
        super().__init__(parent)
        self._side = side
        self._title = title

        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(8)

        self.title_label = QLabel(title, self)
        self.title_label.setStyleSheet(f"color: {TEXT}; font-size: 12px; font-weight: 700;")
        layout.addWidget(self.title_label)
        layout.addStretch(1)

        self.toggle_button = QPushButton(self)
        self.toggle_button.setFixedSize(24, 24)
        self.toggle_button.clicked.connect(self.toggle_requested.emit)
        layout.addWidget(self.toggle_button)

        self.setStyleSheet(
            "QWidget {"
            f"background-color: {SURFACE_BG}; border-bottom: 1px solid {BORDER};"
            "}"
        )
        self.set_collapsed(False)

    def set_collapsed(self, collapsed: bool) -> None:
        if self._side == Qt.DockWidgetArea.LeftDockWidgetArea:
            glyph = ">" if collapsed else "<"
        elif self._side == Qt.DockWidgetArea.RightDockWidgetArea:
            glyph = "<" if collapsed else ">"
        elif self._side == Qt.DockWidgetArea.BottomDockWidgetArea:
            glyph = "^" if collapsed else "v"
        else:
            glyph = "v" if collapsed else "^"
        self.toggle_button.setText(glyph)
        self.title_label.setVisible(not collapsed)
        self.toggle_button.setToolTip(f"Toggle {self._title}")


class CollapsibleDock(QDockWidget):
    def __init__(
        self,
        title: str,
        dock_area: Qt.DockWidgetArea,
        expanded_width: int,
        collapsed_width: int,
        parent=None,
    ):
        super().__init__(title, parent)
        self._dock_area = dock_area
        self.expanded_width = int(expanded_width)
        self.collapsed_width = int(collapsed_width)
        self._collapsed = False
        self._panel: QWidget | None = None

        self.setFeatures(QDockWidget.DockWidgetFeature.NoDockWidgetFeatures)
        self.setAllowedAreas(dock_area)
        self.title_bar = MatrixDockTitleBar(title, dock_area, self)
        self.title_bar.toggle_requested.connect(self.toggle_collapsed)
        self.setTitleBarWidget(self.title_bar)
        self.setStyleSheet(
            "QDockWidget {"
            f"background-color: {CARD_BG}; border: 1px solid {BORDER};"
            "}"
        )

    @property
    def panel(self) -> QWidget | None:
        return self._panel

    def set_panel(self, panel: QWidget) -> None:
        self._panel = panel
        self.setWidget(panel)
        self.set_collapsed(False)

    def toggle_collapsed(self) -> None:
        self.set_collapsed(not self._collapsed)

    def set_collapsed(self, collapsed: bool) -> None:
        self._collapsed = bool(collapsed)
        self.title_bar.set_collapsed(self._collapsed)
        if self._panel is not None:
            self._panel.setVisible(not self._collapsed)

        extent = self.collapsed_width if self._collapsed else self.expanded_width
        if self._dock_area in {Qt.DockWidgetArea.TopDockWidgetArea, Qt.DockWidgetArea.BottomDockWidgetArea}:
            self.setMinimumHeight(extent)
            self.setMaximumHeight(extent)
            self.resize(self.width(), extent)
        else:
            self.setMinimumWidth(extent)
            self.setMaximumWidth(extent)
            self.resize(extent, self.height())

    def resizeEvent(self, event) -> None:
        if not self._collapsed:
            if self._dock_area in {Qt.DockWidgetArea.TopDockWidgetArea, Qt.DockWidgetArea.BottomDockWidgetArea}:
                if self.height() > self.collapsed_width:
                    self.expanded_width = self.height()
            elif self.width() > self.collapsed_width:
                self.expanded_width = self.width()
        super().resizeEvent(event)


class TelemetryDock(CollapsibleDock):
    def __init__(self, parent=None):
        super().__init__(
            title="Telemetry",
            dock_area=Qt.DockWidgetArea.LeftDockWidgetArea,
            expanded_width=340,
            collapsed_width=44,
            parent=parent,
        )
        self.telemetry_panel = TelemetryPanel(self)
        self.set_panel(self.telemetry_panel)


class RosterDock(CollapsibleDock):
    def __init__(self, parent=None):
        super().__init__(
            title="Roster",
            dock_area=Qt.DockWidgetArea.RightDockWidgetArea,
            expanded_width=300,
            collapsed_width=44,
            parent=parent,
        )
        self.roster_panel = AgentRosterPanel(self)
        self.set_panel(self.roster_panel)


__all__ = ["CollapsibleDock", "MatrixDockTitleBar", "RosterDock", "TelemetryDock"]
