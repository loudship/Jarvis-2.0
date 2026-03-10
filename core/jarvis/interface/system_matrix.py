import json
from typing import Any, Dict, List, Optional, Tuple

try:
    from PySide6.QtCore import QPoint, QRect, QRectF, QSize, Qt, QTimer
    from PySide6.QtGui import QColor, QFont, QPainter, QPen
    from PySide6.QtWidgets import (
        QFrame,
        QHBoxLayout,
        QLabel,
        QPlainTextEdit,
        QSizePolicy,
        QVBoxLayout,
        QWidget,
    )
except ImportError:  # pragma: no cover
    try:
        from PyQt6.QtCore import QPoint, QRect, QRectF, QSize, Qt, QTimer
        from PyQt6.QtGui import QColor, QFont, QPainter, QPen
        from PyQt6.QtWidgets import (
            QFrame,
            QHBoxLayout,
            QLabel,
            QPlainTextEdit,
            QSizePolicy,
            QVBoxLayout,
            QWidget,
        )
    except ImportError:  # pragma: no cover
        QFrame = object  # type: ignore[assignment]
        QHBoxLayout = object  # type: ignore[assignment]
        QLabel = object  # type: ignore[assignment]
        QPlainTextEdit = object  # type: ignore[assignment]
        QSizePolicy = object  # type: ignore[assignment]
        QVBoxLayout = object  # type: ignore[assignment]
        QWidget = object  # type: ignore[assignment]
        QTimer = object  # type: ignore[assignment]
        QPainter = object  # type: ignore[assignment]
        QColor = object  # type: ignore[assignment]
        QPen = object  # type: ignore[assignment]
        QFont = object  # type: ignore[assignment]
        QPoint = object  # type: ignore[assignment]
        QRect = object  # type: ignore[assignment]
        QRectF = object  # type: ignore[assignment]
        QSize = object  # type: ignore[assignment]
        Qt = object  # type: ignore[assignment]


class HardwareOccupancyMap(QWidget):
    """Custom widget for VRAM segmentation and 16-core activity visualization."""

    def __init__(self, safe_vram_budget_mb: int = 11488, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.safe_vram_budget_mb = max(1, int(safe_vram_budget_mb))
        self.os_reserved_mb = 800
        self.usage_mb = 0
        self.risk_name = "UNKNOWN"

        self.model_residency: List[Dict[str, Any]] = []
        self.batch_lease_active = False
        self.cores: List[float] = [0.0] * 16
        self.active: List[bool] = [False] * 16
        self.pulse_on = True

        self.pulse_timer = QTimer(self)
        self.pulse_timer.setInterval(250)
        self.pulse_timer.timeout.connect(self._advance_pulse)
        self.pulse_timer.start()

        self.setMinimumHeight(298)

    def _advance_pulse(self):
        self.pulse_on = not self.pulse_on
        self.update()

    def update_vram(self, data: Dict[str, Any]):
        self.usage_mb = int(data.get("usage_mb", 0) or 0)
        self.risk_name = str(data.get("risk_name", "UNKNOWN") or "UNKNOWN")
        self.update()

    def update_core_activity(self, data: Dict[str, Any]):
        incoming_cores = data.get("cores", [])
        incoming_active = data.get("active", [])

        if isinstance(incoming_cores, list):
            merged = [float(value) for value in incoming_cores[:16]]
            if len(merged) < 16:
                merged.extend([0.0] * (16 - len(merged)))
            self.cores = merged

        if isinstance(incoming_active, list):
            merged_active = [bool(value) for value in incoming_active[:16]]
            if len(merged_active) < 16:
                merged_active.extend([False] * (16 - len(merged_active)))
            self.active = merged_active

        self.update()

    def set_model_residency(self, residency: List[Dict[str, Any]]):
        self.model_residency = list(residency)
        self.update()

    def set_batch_lease_active(self, active: bool):
        self.batch_lease_active = bool(active)
        self.update()

    def _compute_model_bus_segments(self) -> List[Tuple[str, bool, str]]:
        realtime_active = False
        batch_active = bool(self.batch_lease_active)

        for meta in self.model_residency:
            lane = str(meta.get("lane", "batch")).lower()
            if lane == "realtime":
                realtime_active = True
            elif lane == "batch":
                batch_active = True

        return [
            ("REALTIME", realtime_active, "#2DD4BF"),
            ("BATCH", batch_active, "#FBBF24"),
        ]

    def _compute_vram_segments(self) -> List[Tuple[str, int, str]]:
        total = self.safe_vram_budget_mb
        usage = max(0, min(self.usage_mb, total))

        os_reserved = max(0, min(self.os_reserved_mb, total))
        ai_usage = max(0, usage - os_reserved)

        elysium_mb = 0
        genesis_mb = 0
        for meta in self.model_residency:
            target = str(meta.get("target", "gpu")).lower()
            if target != "gpu":
                continue

            footprint = int(meta.get("footprint_mb", 0) or 0)
            lane = str(meta.get("lane", "batch")).lower()
            if lane == "realtime":
                elysium_mb += max(0, footprint)
            else:
                genesis_mb += max(0, footprint)

        modeled_usage = elysium_mb + genesis_mb
        if modeled_usage <= 0 and ai_usage > 0:
            genesis_mb = ai_usage
        elif modeled_usage > ai_usage > 0:
            scale = float(ai_usage) / float(modeled_usage)
            elysium_mb = int(round(elysium_mb * scale))
            genesis_mb = max(0, ai_usage - elysium_mb)

        free_mb = max(0, total - os_reserved - elysium_mb - genesis_mb)

        return [
            ("OS RESERVED", os_reserved, "#3B364F"),
            ("ELYSIUM", max(0, elysium_mb), "#2DD4BF"),
            ("GENESIS", max(0, genesis_mb), "#8B5CF6"),
            ("FREE BUFFER", free_mb, "#10131C"),
        ]

    def paintEvent(self, _event):  # type: ignore[override]
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        painter.fillRect(self.rect(), QColor("#15161E"))

        margin = 14
        width = max(10, self.width() - (margin * 2))

        title_font = QFont("Consolas", 10)
        title_font.setBold(True)
        painter.setFont(title_font)
        painter.setPen(QColor("#E2E8F0"))
        painter.drawText(margin, 20, "SOVEREIGN OCCUPANCY MAP")

        subtitle_font = QFont("Consolas", 8)
        painter.setFont(subtitle_font)
        painter.setPen(QColor("#8892B0"))
        painter.drawText(
            margin,
            36,
            f"VRAM RISK: {self.risk_name} | USAGE: {self.usage_mb}MB / {self.safe_vram_budget_mb}MB",
        )

        bar_y = 46
        bar_h = 24
        bar_rect = QRectF(float(margin), float(bar_y), float(width), float(bar_h))
        painter.setPen(QPen(QColor("#2A263D"), 1.0))
        painter.setBrush(QColor("#0B0C12"))
        painter.drawRoundedRect(bar_rect, 4.0, 4.0)

        segments = self._compute_vram_segments()
        total = float(self.safe_vram_budget_mb)
        draw_x = float(margin)
        for _label, size_mb, color in segments:
            if size_mb <= 0:
                continue
            seg_w = (float(size_mb) / total) * float(width)
            if seg_w <= 0.75:
                continue
            seg_rect = QRectF(draw_x, float(bar_y), seg_w, float(bar_h))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(color))
            painter.drawRoundedRect(seg_rect, 3.5, 3.5)
            draw_x += seg_w

        legend_y = bar_y + bar_h + 18
        legend_x = margin
        for label, size_mb, color in segments:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(color))
            painter.drawRect(legend_x, legend_y - 8, 10, 10)
            painter.setPen(QColor("#E2E8F0"))
            painter.drawText(legend_x + 15, legend_y, f"{label} {size_mb}MB")
            legend_x += 165

        bus_label_y = legend_y + 24
        painter.setPen(QColor("#8892B0"))
        painter.drawText(margin, bus_label_y, "MODEL BUS")

        bus_y = bus_label_y + 8
        bus_h = 20
        bus_gap = 10
        bus_w = max(96, int((width - bus_gap) / 2))
        for idx, (label, active, color) in enumerate(self._compute_model_bus_segments()):
            x = margin + idx * (bus_w + bus_gap)
            fill_color = QColor(color) if active else QColor("#1B1D29")
            if active and self.pulse_on:
                fill_color = fill_color.lighter(112)
            border_color = QColor(color) if active else QColor("#2A263D")
            text_color = QColor("#0B0C12") if active else QColor("#8892B0")

            painter.setPen(QPen(border_color, 1.0))
            painter.setBrush(fill_color)
            painter.drawRoundedRect(QRectF(float(x), float(bus_y), float(bus_w), float(bus_h)), 4.0, 4.0)
            painter.setPen(text_color)
            painter.drawText(
                QRectF(float(x), float(bus_y), float(bus_w), float(bus_h)),
                Qt.AlignmentFlag.AlignCenter,
                label,
            )

        grid_top = bus_y + bus_h + 28
        block_gap = 8
        block_w = max(24, int((width - (block_gap * 7)) / 8))
        block_h = 34

        painter.setPen(QColor("#2DD4BF"))
        painter.drawText(margin, grid_top - 6, "CCD0 (0-7) - REALTIME")
        painter.setPen(QColor("#8B5CF6"))
        painter.drawText(margin, grid_top + block_h + 22, "CCD1 (8-15) - BACKGROUND")

        for idx in range(16):
            row = 0 if idx < 8 else 1
            col = idx if idx < 8 else idx - 8
            x = margin + col * (block_w + block_gap)
            y = grid_top + row * (block_h + 28)

            usage = max(0.0, min(100.0, float(self.cores[idx])))
            active = bool(self.active[idx] or usage >= 10.0)
            pulse_boost = 5 if self.pulse_on and active else 0
            usage_boost = int(round(usage * 0.12))

            if idx < 8:
                fill = QColor("#2DD4BF") if active else QColor("#114b43")
                outline = QColor("#2DD4BF") if active else QColor("#1C6B60")
            else:
                fill = QColor("#8B5CF6") if active else QColor("#2a1f4a")
                outline = QColor("#8B5CF6") if active else QColor("#51387F")

            fill = fill.lighter(100 + usage_boost + pulse_boost)
            outline = outline.lighter(100 + int(usage * 0.05))

            if active:
                bloom = QColor(fill)
                bloom.setAlpha(52)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(bloom)
                painter.drawRoundedRect(
                    QRectF(float(x) - 2.5, float(y) - 2.5, float(block_w) + 5.0, float(block_h) + 5.0),
                    6.0,
                    6.0,
                )

            painter.setPen(QPen(outline, 1.0))
            painter.setBrush(fill)
            painter.drawRoundedRect(QRectF(float(x), float(y), float(block_w), float(block_h)), 4.0, 4.0)

            painter.setPen(QColor("#0B0C12") if active else QColor("#E2E8F0"))
            painter.setFont(QFont("Consolas", 7))
            painter.drawText(
                QRectF(float(x), float(y), float(block_w), float(block_h)),
                Qt.AlignmentFlag.AlignCenter,
                f"{idx}\n{usage:.0f}%",
            )


class SystemMatrixWidget(QWidget):
    """Hardware telemetry surface with occupancy map and raw UMB event stream."""

    MAX_EVENT_LINES = 240

    def __init__(self, safe_vram_budget_mb: int = 11488, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.safe_vram_budget_mb = max(1, int(safe_vram_budget_mb))
        self._event_lines: List[str] = []

        self.setObjectName("SystemMatrixWidget")
        self.setStyleSheet(
            """
            QWidget#SystemMatrixWidget {
                background-color: #0B0C12;
                color: #E2E8F0;
                font-family: 'Segoe UI', 'Inter', 'Helvetica Neue', sans-serif;
            }
            QFrame#MatrixCard {
                background-color: #15161E;
                border: 1px solid #2A263D;
                border-radius: 8px;
            }
            QLabel {
                color: #E2E8F0;
            }
            QPlainTextEdit {
                background-color: #0B0C12;
                color: #9ED9CF;
                border: 1px solid #2A263D;
                border-radius: 8px;
                padding: 10px;
                font-family: Consolas, 'Cascadia Code', 'Courier New', monospace;
                font-size: 10pt;
                selection-background-color: #6366F1;
                selection-color: #E2E8F0;
            }
            """
        )

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 18, 18, 18)
        root.setSpacing(16)

        occupancy_card = QFrame(self)
        occupancy_card.setObjectName("MatrixCard")
        occupancy_layout = QVBoxLayout(occupancy_card)
        occupancy_layout.setContentsMargins(14, 14, 14, 14)
        occupancy_layout.setSpacing(10)

        occupancy_title = QLabel("System Matrix", occupancy_card)
        occupancy_title.setStyleSheet("font-size: 13px; font-weight: 700; color: #E2E8F0;")
        occupancy_layout.addWidget(occupancy_title)

        self.occupancy_map = HardwareOccupancyMap(
            safe_vram_budget_mb=self.safe_vram_budget_mb,
            parent=occupancy_card,
        )
        occupancy_layout.addWidget(self.occupancy_map)

        root.addWidget(occupancy_card, 0)

        stream_card = QFrame(self)
        stream_card.setObjectName("MatrixCard")
        stream_layout = QVBoxLayout(stream_card)
        stream_layout.setContentsMargins(14, 14, 14, 14)
        stream_layout.setSpacing(10)

        stream_header = QHBoxLayout()
        stream_label = QLabel("UMB Event Stream", stream_card)
        stream_label.setStyleSheet("font-size: 12px; font-weight: 700; color: #E2E8F0;")
        stream_header.addWidget(stream_label)
        stream_header.addStretch(1)

        self.stream_state_label = QLabel("Awaiting system events", stream_card)
        self.stream_state_label.setStyleSheet("font-size: 9px; color: #8892B0;")
        stream_header.addWidget(self.stream_state_label)
        stream_layout.addLayout(stream_header)

        self.event_stream = QPlainTextEdit(stream_card)
        self.event_stream.setReadOnly(True)
        self.event_stream.setPlaceholderText("Raw system_events will stream into the matrix.")
        stream_layout.addWidget(self.event_stream, 1)

        root.addWidget(stream_card, 1)

    def handle_vram_update(self, data: Dict[str, Any]):
        self.occupancy_map.update_vram(data)

    def handle_core_update(self, data: Dict[str, Any]):
        self.occupancy_map.update_core_activity(data)

    def set_model_residency(self, residency: List[Dict[str, Any]]):
        self.occupancy_map.set_model_residency(residency)

    def set_batch_active(self, active: bool):
        self.occupancy_map.set_batch_lease_active(active)

    def append_system_event(self, event_type: str, payload: str):
        normalized_type = str(event_type or "UNKNOWN").strip() or "UNKNOWN"
        normalized_payload = str(payload or "").strip()

        pretty_payload = normalized_payload
        if normalized_payload:
            try:
                pretty_payload = json.dumps(json.loads(normalized_payload), ensure_ascii=False, sort_keys=True)
            except Exception:
                pretty_payload = normalized_payload

        line = f"{normalized_type} :: {pretty_payload}" if pretty_payload else normalized_type
        self._event_lines.append(line)
        if len(self._event_lines) > self.MAX_EVENT_LINES:
            self._event_lines = self._event_lines[-self.MAX_EVENT_LINES :]

        self.event_stream.setPlainText("\n".join(self._event_lines))
        scroll_bar = self.event_stream.verticalScrollBar()
        if scroll_bar is not None:
            scroll_bar.setValue(scroll_bar.maximum())

        self.stream_state_label.setText(f"{len(self._event_lines)} events buffered")

    def handle_system_event(self, event_type: str, payload: str):
        self.append_system_event(event_type, payload)

        normalized = str(event_type or "").strip().upper()
        data: Dict[str, Any] = {}
        if payload:
            try:
                decoded = json.loads(payload)
                if isinstance(decoded, dict):
                    data = decoded
            except Exception:
                data = {}

        if normalized == "DIRECTOR_BATCH_STATE":
            state = str(data.get("state") or "").strip().lower()
            self.set_batch_active(state in {"batch", "acquiring", "active"})
            if state:
                self.stream_state_label.setText(f"Batch lane: {state.upper()}")


__all__ = ["HardwareOccupancyMap", "SystemMatrixWidget"]



