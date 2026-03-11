from __future__ import annotations

from PyQt6.QtGui import QColor, QPalette
from PyQt6.QtWidgets import QApplication

WINDOW_BG = "#121212"
SURFACE_BG = "#181818"
CARD_BG = "#1D1D1D"
PANEL_BG = "#202020"
INPUT_BG = "#171717"
BORDER = "#2B2B2B"
TEXT = "#ECECEC"
MUTED_TEXT = "#9E9E9E"
ACCENT = "#6EC1FF"
SUCCESS = "#58C27D"
WARNING = "#F2C94C"
ERROR = "#EB5757"
GRID = "#252525"

COSY_SPACE_STYLESHEET = f"""
QMainWindow {{
    background-color: {WINDOW_BG};
    color: {TEXT};
    font-family: \"Segoe UI\", \"Inter\", sans-serif;
}}
QWidget {{
    background-color: {WINDOW_BG};
    color: {TEXT};
}}
QStatusBar {{
    background-color: {SURFACE_BG};
    color: {MUTED_TEXT};
    border-top: 1px solid {BORDER};
}}
QMenuBar {{
    background-color: {WINDOW_BG};
    color: {TEXT};
}}
QMenuBar::item:selected,
QMenu::item:selected {{
    background-color: {CARD_BG};
}}
QMenu {{
    background-color: {SURFACE_BG};
    color: {TEXT};
    border: 1px solid {BORDER};
}}
QLabel#SectionLabel {{
    color: {MUTED_TEXT};
    font-size: 10px;
    font-weight: 700;
    letter-spacing: 0.6px;
    text-transform: uppercase;
}}
QFrame#Card,
QWidget#Card {{
    background-color: {CARD_BG};
    border: 1px solid {BORDER};
    border-radius: 12px;
}}
QPlainTextEdit,
QTextEdit,
QLineEdit,
QListWidget,
QTreeWidget,
QAbstractItemView {{
    background-color: {INPUT_BG};
    color: {TEXT};
    border: 1px solid {BORDER};
    border-radius: 10px;
    selection-background-color: {ACCENT};
    selection-color: {WINDOW_BG};
}}
QPlainTextEdit:focus,
QTextEdit:focus,
QLineEdit:focus,
QListWidget:focus,
QTreeWidget:focus,
QAbstractItemView:focus {{
    border: 1px solid {ACCENT};
}}
QPushButton {{
    background-color: {SURFACE_BG};
    color: {TEXT};
    border: 1px solid {BORDER};
    border-radius: 10px;
    padding: 8px 12px;
}}
QPushButton:hover {{
    border: 1px solid {ACCENT};
    background-color: {CARD_BG};
}}
QPushButton:pressed {{
    background-color: {INPUT_BG};
}}
QPushButton:disabled {{
    color: {MUTED_TEXT};
    border-color: {BORDER};
}}
QPushButton#AccentButton {{
    background-color: {ACCENT};
    color: {WINDOW_BG};
    border: 1px solid {ACCENT};
    font-weight: 700;
}}
QPushButton#AccentButton:hover {{
    background-color: #8bcfff;
    border-color: #8bcfff;
}}
QProgressBar {{
    background-color: {INPUT_BG};
    color: {TEXT};
    border: 1px solid {BORDER};
    border-radius: 7px;
    text-align: center;
}}
QProgressBar::chunk {{
    background-color: {ACCENT};
    border-radius: 6px;
}}
QScrollBar:vertical,
QScrollBar:horizontal {{
    background: transparent;
    margin: 0px;
}}
QScrollBar:vertical {{
    width: 10px;
}}
QScrollBar:horizontal {{
    height: 10px;
}}
QScrollBar::handle:vertical,
QScrollBar::handle:horizontal {{
    background-color: {BORDER};
    border-radius: 5px;
}}
QScrollBar::handle:vertical:hover,
QScrollBar::handle:horizontal:hover {{
    background-color: {ACCENT};
}}
QScrollBar::add-line,
QScrollBar::sub-line,
QScrollBar::add-page,
QScrollBar::sub-page {{
    background: transparent;
    border: none;
}}
QDockWidget {{
    background-color: {WINDOW_BG};
    color: {TEXT};
    border: 1px solid {BORDER};
}}
QGraphicsView {{
    background-color: {WINDOW_BG};
    border: 1px solid {BORDER};
    border-radius: 12px;
}}
"""


def apply_cosy_space_theme(app: QApplication) -> None:
    palette = QPalette()
    palette.setColor(QPalette.ColorRole.Window, QColor(WINDOW_BG))
    palette.setColor(QPalette.ColorRole.WindowText, QColor(TEXT))
    palette.setColor(QPalette.ColorRole.Base, QColor(INPUT_BG))
    palette.setColor(QPalette.ColorRole.AlternateBase, QColor(SURFACE_BG))
    palette.setColor(QPalette.ColorRole.ToolTipBase, QColor(SURFACE_BG))
    palette.setColor(QPalette.ColorRole.ToolTipText, QColor(TEXT))
    palette.setColor(QPalette.ColorRole.Text, QColor(TEXT))
    palette.setColor(QPalette.ColorRole.Button, QColor(SURFACE_BG))
    palette.setColor(QPalette.ColorRole.ButtonText, QColor(TEXT))
    palette.setColor(QPalette.ColorRole.BrightText, QColor(TEXT))
    palette.setColor(QPalette.ColorRole.Highlight, QColor(ACCENT))
    palette.setColor(QPalette.ColorRole.HighlightedText, QColor(WINDOW_BG))
    palette.setColor(QPalette.ColorRole.PlaceholderText, QColor(MUTED_TEXT))
    palette.setColor(QPalette.ColorRole.Link, QColor(ACCENT))
    app.setPalette(palette)
    app.setStyleSheet(COSY_SPACE_STYLESHEET)


__all__ = [
    "ACCENT",
    "BORDER",
    "CARD_BG",
    "COSY_SPACE_STYLESHEET",
    "ERROR",
    "GRID",
    "INPUT_BG",
    "MUTED_TEXT",
    "PANEL_BG",
    "SUCCESS",
    "SURFACE_BG",
    "TEXT",
    "WARNING",
    "WINDOW_BG",
    "apply_cosy_space_theme",
]
