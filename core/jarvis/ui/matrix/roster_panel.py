from __future__ import annotations

from functools import partial

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from core.jarvis.ui.matrix.node_catalog import iter_node_templates


class AgentRosterPanel(QWidget):
    template_selected = pyqtSignal(str)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(12)

        heading = QLabel("Roster", self)
        heading.setStyleSheet("font-size: 18px; font-weight: 700;")
        root.addWidget(heading)

        hint = QLabel(
            "Selecting a node flips the center stack to the canvas and inserts it near the viewport center.",
            self,
        )
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #9E9E9E;")
        root.addWidget(hint)

        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        root.addWidget(scroll, 1)

        host = QWidget(scroll)
        host_layout = QVBoxLayout(host)
        host_layout.setContentsMargins(0, 0, 0, 0)
        host_layout.setSpacing(10)
        scroll.setWidget(host)

        for template in iter_node_templates():
            card = QFrame(host)
            card.setObjectName("Card")
            card_layout = QVBoxLayout(card)
            card_layout.setContentsMargins(10, 10, 10, 10)
            card_layout.setSpacing(8)

            label_row = QHBoxLayout()
            label_row.setSpacing(8)

            accent = QLabel(card)
            accent.setFixedSize(12, 12)
            accent.setStyleSheet(
                f"background-color: {template.accent}; border-radius: 6px; border: 1px solid #2B2B2B;"
            )
            label_row.addWidget(accent)

            title = QLabel(template.title, card)
            title.setStyleSheet("font-size: 14px; font-weight: 700;")
            label_row.addWidget(title, 1)
            card_layout.addLayout(label_row)

            description = QLabel(template.description, card)
            description.setWordWrap(True)
            description.setStyleSheet("color: #9E9E9E; font-size: 11px;")
            card_layout.addWidget(description)

            meta = QLabel(
                f"Inputs: {len(template.inputs)}  |  Outputs: {len(template.outputs)}",
                card,
            )
            meta.setStyleSheet("color: #9E9E9E; font-size: 10px;")
            card_layout.addWidget(meta)

            add_button = QPushButton("Add to Canvas", card)
            add_button.clicked.connect(partial(self.template_selected.emit, template.template_id))
            card_layout.addWidget(add_button)

            host_layout.addWidget(card)

        host_layout.addStretch(1)


__all__ = ["AgentRosterPanel"]
