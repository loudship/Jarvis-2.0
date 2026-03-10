from __future__ import annotations

from PyQt6.QtCore import Qt, pyqtSlot
from PyQt6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QProgressBar,
    QVBoxLayout,
    QWidget,
)

from core.jarvis.ui.matrix.theme import ACCENT, BORDER, MUTED_TEXT, SUCCESS, WARNING


class TelemetryPanel(QWidget):
    MAX_EVENT_LINES = 200

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._event_lines: list[str] = []
        self._core_labels: list[QLabel] = []
        self._core_bars: list[QProgressBar] = []

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(12)

        heading = QLabel("Telemetry", self)
        heading.setStyleSheet("font-size: 18px; font-weight: 700;")
        root.addWidget(heading)

        self.status_label = QLabel("Worker idle", self)
        self.status_label.setStyleSheet(f"color: {MUTED_TEXT}; font-size: 11px;")
        root.addWidget(self.status_label)

        vram_card = QFrame(self)
        vram_card.setObjectName("Card")
        vram_layout = QVBoxLayout(vram_card)
        vram_layout.setContentsMargins(10, 10, 10, 10)
        vram_layout.setSpacing(6)
        root.addWidget(vram_card)

        vram_title = QLabel("VRAM Summary", vram_card)
        vram_title.setObjectName("SectionLabel")
        vram_layout.addWidget(vram_title)

        self.vram_summary = QLabel("Awaiting VRAM telemetry", vram_card)
        self.vram_summary.setWordWrap(True)
        self.vram_summary.setStyleSheet("font-size: 13px; font-weight: 600;")
        vram_layout.addWidget(self.vram_summary)

        self.ccd_summary = QLabel("CCD0: 0.0% | CCD1: 0.0%", vram_card)
        self.ccd_summary.setStyleSheet(f"color: {MUTED_TEXT};")
        vram_layout.addWidget(self.ccd_summary)

        cpu_card = QFrame(self)
        cpu_card.setObjectName("Card")
        cpu_layout = QVBoxLayout(cpu_card)
        cpu_layout.setContentsMargins(10, 10, 10, 10)
        cpu_layout.setSpacing(8)
        root.addWidget(cpu_card)

        cpu_title = QLabel("9950X Core Activity", cpu_card)
        cpu_title.setObjectName("SectionLabel")
        cpu_layout.addWidget(cpu_title)

        core_grid = QGridLayout()
        core_grid.setHorizontalSpacing(10)
        core_grid.setVerticalSpacing(8)
        cpu_layout.addLayout(core_grid)

        for index in range(16):
            host = QWidget(cpu_card)
            host_layout = QVBoxLayout(host)
            host_layout.setContentsMargins(0, 0, 0, 0)
            host_layout.setSpacing(4)

            label = QLabel(f"Core {index:02d}  0%", host)
            label.setStyleSheet("font-size: 11px; font-weight: 600;")
            host_layout.addWidget(label)

            bar = QProgressBar(host)
            bar.setRange(0, 100)
            bar.setValue(0)
            bar.setTextVisible(False)
            bar.setFixedHeight(10)
            bar.setStyleSheet(self._bar_style(active=False))
            host_layout.addWidget(bar)

            self._core_labels.append(label)
            self._core_bars.append(bar)
            core_grid.addWidget(host, index // 2, index % 2)

        stream_card = QFrame(self)
        stream_card.setObjectName("Card")
        stream_layout = QVBoxLayout(stream_card)
        stream_layout.setContentsMargins(10, 10, 10, 10)
        stream_layout.setSpacing(8)
        root.addWidget(stream_card, 1)

        stream_header = QHBoxLayout()
        stream_title = QLabel("system_events Tail", stream_card)
        stream_title.setObjectName("SectionLabel")
        stream_header.addWidget(stream_title)
        stream_header.addStretch(1)

        self.buffer_label = QLabel("0 buffered", stream_card)
        self.buffer_label.setStyleSheet(f"color: {MUTED_TEXT}; font-size: 11px;")
        stream_header.addWidget(self.buffer_label)
        stream_layout.addLayout(stream_header)

        self.event_stream = QPlainTextEdit(stream_card)
        self.event_stream.setReadOnly(True)
        self.event_stream.setPlaceholderText("system_events will appear here.")
        stream_layout.addWidget(self.event_stream, 1)

    @pyqtSlot(dict)
    def update_cpu_sample(self, data: dict) -> None:
        cores = list(data.get("cores", []))
        active = list(data.get("active", []))
        for index in range(16):
            usage = int(round(float(cores[index]) if index < len(cores) else 0.0))
            is_active = bool(active[index]) if index < len(active) else False
            self._core_labels[index].setText(f"Core {index:02d}  {usage:>3d}%")
            self._core_labels[index].setStyleSheet(
                f"font-size: 11px; font-weight: 600; color: {SUCCESS if is_active else '#ECECEC'};"
            )
            self._core_bars[index].setValue(max(0, min(100, usage)))
            self._core_bars[index].setStyleSheet(self._bar_style(active=is_active))

        ccd0 = float(data.get("ccd0_avg", 0.0) or 0.0)
        ccd1 = float(data.get("ccd1_avg", 0.0) or 0.0)
        self.ccd_summary.setText(f"CCD0: {ccd0:.1f}% | CCD1: {ccd1:.1f}%")

    @pyqtSlot(dict)
    def update_vram_sample(self, data: dict) -> None:
        usage = int(data.get("usage_mb", 0) or 0)
        budget = int(data.get("budget_mb", data.get("functional_cap_mb", 11488)) or 11488)
        risk = str(data.get("risk_name", data.get("raw", "UNKNOWN")) or "UNKNOWN").upper()
        summary = f"{risk}  |  {usage}MB / {budget}MB"
        self.vram_summary.setText(summary)
        self.vram_summary.setStyleSheet(
            f"font-size: 13px; font-weight: 700; color: {WARNING if risk not in {'LOW', 'SAFE', 'STABLE'} else ACCENT};"
        )

    @pyqtSlot(list)
    def append_events(self, rows: list) -> None:
        for row in rows:
            event_type = str(row.get("event_type", "UNKNOWN")).strip() or "UNKNOWN"
            payload = str(row.get("payload", "")).strip()
            self._event_lines.append(f"{event_type} :: {payload}" if payload else event_type)
        if len(self._event_lines) > self.MAX_EVENT_LINES:
            self._event_lines = self._event_lines[-self.MAX_EVENT_LINES :]
        self.event_stream.setPlainText("\n".join(self._event_lines))
        scroll_bar = self.event_stream.verticalScrollBar()
        if scroll_bar is not None:
            scroll_bar.setValue(scroll_bar.maximum())
        self.buffer_label.setText(f"{len(self._event_lines)} buffered")

    @pyqtSlot(str)
    def set_status_message(self, text: str) -> None:
        self.status_label.setText(text.strip() or "Telemetry worker idle")

    @staticmethod
    def _bar_style(active: bool) -> str:
        chunk = ACCENT if active else BORDER
        return (
            "QProgressBar {"
            f"background-color: #171717; border: 1px solid {BORDER}; border-radius: 6px;"
            "}"
            "QProgressBar::chunk {"
            f"background-color: {chunk}; border-radius: 5px;"
            "}"
        )


__all__ = ["TelemetryPanel"]
