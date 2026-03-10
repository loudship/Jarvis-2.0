import hashlib
import json
import logging
import re
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

try:
    from PySide6.QtCore import QPoint, QRect, QSize, Qt, QTimer, Signal
    from PySide6.QtGui import QCloseEvent, QColor, QFont
    from PySide6.QtWidgets import (
        QFrame,
        QGraphicsDropShadowEffect,
        QHBoxLayout,
        QLabel,
        QLayout,
        QLineEdit,
        QPlainTextEdit,
        QPushButton,
        QScrollArea,
        QSizePolicy,
        QVBoxLayout,
        QWidget,
    )
except ImportError:  # pragma: no cover
    try:
        from PyQt6.QtCore import QPoint, QRect, QSize, Qt, QTimer, pyqtSignal as Signal
        from PyQt6.QtGui import QCloseEvent, QColor, QFont
        from PyQt6.QtWidgets import (
            QFrame,
            QGraphicsDropShadowEffect,
            QHBoxLayout,
            QLabel,
            QLayout,
            QLineEdit,
            QPlainTextEdit,
            QPushButton,
            QScrollArea,
            QSizePolicy,
            QVBoxLayout,
            QWidget,
        )
    except ImportError:  # pragma: no cover
        QFrame = object  # type: ignore[assignment]
        QHBoxLayout = object  # type: ignore[assignment]
        QLabel = object  # type: ignore[assignment]
        QLayout = object  # type: ignore[assignment]
        QLineEdit = object  # type: ignore[assignment]
        QPlainTextEdit = object  # type: ignore[assignment]
        QPushButton = object  # type: ignore[assignment]
        QScrollArea = object  # type: ignore[assignment]
        QSizePolicy = object  # type: ignore[assignment]
        QVBoxLayout = object  # type: ignore[assignment]
        QWidget = object  # type: ignore[assignment]
        QCloseEvent = object  # type: ignore[assignment]
        QColor = object  # type: ignore[assignment]
        QFont = object  # type: ignore[assignment]
        QGraphicsDropShadowEffect = object  # type: ignore[assignment]
        QTimer = object  # type: ignore[assignment]
        QPoint = object  # type: ignore[assignment]
        QRect = object  # type: ignore[assignment]
        QSize = object  # type: ignore[assignment]
        Qt = object  # type: ignore[assignment]
        Signal = object  # type: ignore[assignment]

from core.jarvis.umb.umb_daemon import umb
from core.jarvis.umb.vector_engine import vector_engine

logger = logging.getLogger("Genesis_Frame")


class FlowLayout(QLayout):
    """Minimal flow layout for interactive lore nodes."""

    def __init__(self, parent: Optional[QWidget] = None, margin: int = 0, spacing: int = 8):
        super().__init__(parent)
        self._items: List[Any] = []
        self._spacing = max(0, int(spacing))
        self.setContentsMargins(margin, margin, margin, margin)

    def __del__(self):
        while self.count():
            self.takeAt(0)

    def addItem(self, item):
        self._items.append(item)

    def count(self):
        return len(self._items)

    def itemAt(self, index: int):
        if 0 <= index < len(self._items):
            return self._items[index]
        return None

    def takeAt(self, index: int):
        if 0 <= index < len(self._items):
            return self._items.pop(index)
        return None

    def expandingDirections(self):
        return Qt.Orientation(0)

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width: int):
        return self._do_layout(QRect(0, 0, width, 0), test_only=True)

    def setGeometry(self, rect):
        super().setGeometry(rect)
        self._do_layout(rect, test_only=False)

    def sizeHint(self):
        return self.minimumSize()

    def minimumSize(self):
        size = QSize()
        for item in self._items:
            size = size.expandedTo(item.minimumSize())
        margins = self.contentsMargins()
        size += QSize(margins.left() + margins.right(), margins.top() + margins.bottom())
        return size

    def _do_layout(self, rect, test_only: bool):
        left, top, right, bottom = self.getContentsMargins()
        effective = rect.adjusted(left, top, -right, -bottom)
        x = effective.x()
        y = effective.y()
        line_height = 0

        for item in self._items:
            widget = item.widget()
            spacing_x = self.spacing()
            spacing_y = self.spacing()
            if widget is not None and widget.style() is not None:
                spacing_x += widget.style().layoutSpacing(
                    QSizePolicy.ControlType.PushButton,
                    QSizePolicy.ControlType.PushButton,
                    Qt.Orientation.Horizontal,
                )
                spacing_y += widget.style().layoutSpacing(
                    QSizePolicy.ControlType.PushButton,
                    QSizePolicy.ControlType.PushButton,
                    Qt.Orientation.Vertical,
                )

            next_x = x + item.sizeHint().width() + spacing_x
            if line_height > 0 and next_x - spacing_x > effective.right():
                x = effective.x()
                y += line_height + spacing_y
                next_x = x + item.sizeHint().width() + spacing_x
                line_height = 0

            if not test_only:
                item.setGeometry(QRect(QPoint(x, y), item.sizeHint()))

            x = next_x
            line_height = max(line_height, item.sizeHint().height())

        return y + line_height - rect.y() + bottom

    def spacing(self):
        return self._spacing


class LoreRadarNode(QPushButton):
    """Clickable invariant node rendered inside the Lore Radar."""

    def __init__(self, entity: str, content: str, score: float, parent: Optional[QWidget] = None):
        label = str(entity or "Invariant").strip() or "Invariant"
        super().__init__(label, parent)
        self.content = str(content or "").strip()
        self.score = float(score or 0.0)
        self.setObjectName("LoreRadarNode")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(self.content or label)
        self.setCheckable(False)
        self.setMinimumHeight(28)
        self.setMaximumWidth(188)


class LoreRadarView(QFrame):
    """Interactive radar surface that still exposes a text snapshot for harness checks."""

    node_activated = Signal(str)

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setObjectName("LoreRadarView")
        self._placeholder_text = ""
        self._plain_text_snapshot = ""
        self._hits: List[Dict[str, Any]] = []

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(8)

        self.status_label = QLabel(self)
        self.status_label.setObjectName("LoreRadarStatus")
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)

        self.scroll_area = QScrollArea(self)
        self.scroll_area.setObjectName("RadarNodeScroll")
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setFrameShape(QFrame.Shape.NoFrame)
        layout.addWidget(self.scroll_area, 1)

        self.node_host = QWidget(self.scroll_area)
        self.node_flow = FlowLayout(margin=0, spacing=8)
        self.node_host.setLayout(self.node_flow)
        self.scroll_area.setWidget(self.node_host)

        self.setPlaceholderText("Live radar will track your active paragraph.")

    def _clear_nodes(self):
        while self.node_flow.count():
            item = self.node_flow.takeAt(0)
            widget = item.widget() if item is not None else None
            if widget is not None:
                widget.deleteLater()

    def setPlaceholderText(self, text: str):
        self._placeholder_text = str(text or "")
        if not self._plain_text_snapshot:
            self.status_label.setText(self._placeholder_text)

    def setPlainText(self, text: str):
        message = str(text or "").strip() or self._placeholder_text
        self._clear_nodes()
        self._hits = []
        self._plain_text_snapshot = message
        self.status_label.setText(message)

    def set_hits(self, hits: List[Dict[str, Any]]):
        clean_hits = hits if isinstance(hits, list) else []
        if not clean_hits:
            self.setPlainText("No semantic lore matches were found.")
            return

        self._clear_nodes()
        self._hits = list(clean_hits)
        self.status_label.setText("Hover for invariant detail. Click a node to insert it at the cursor.")

        lines: List[str] = []
        for idx, hit in enumerate(clean_hits, start=1):
            entity = str(hit.get("entity_name") or "Lore Node")
            content = str(hit.get("content") or "").strip()
            score = float(hit.get("score", 0.0) or 0.0)
            trimmed = (content[:297] + "...") if len(content) > 300 else content
            lines.append(f"{idx}. [{entity}] ({score:.3f})\n{trimmed}")

            node = LoreRadarNode(entity=entity, content=content, score=score, parent=self.node_host)
            node.clicked.connect(lambda _checked=False, lore_text=content: self.node_activated.emit(lore_text))
            self.node_flow.addWidget(node)

        self._plain_text_snapshot = "\n\n".join(lines)

    def toPlainText(self) -> str:
        return str(self._plain_text_snapshot or self.status_label.text() or "")

class CommandDrawer(QFrame):
    """Collapsible command overlay for manual hardware control commands."""

    command_submitted = Signal(str, object)

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setObjectName("CommandDrawer")
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setStyleSheet(
            """
            QFrame#CommandDrawer {
                background-color: rgba(21, 22, 30, 244);
                border: 1px solid #2A263D;
                border-radius: 14px;
            }
            QFrame#CommandDrawer QLabel {
                color: #8892B0;
                font-family: Consolas, 'Cascadia Code', 'Courier New', monospace;
                font-size: 10px;
            }
            QFrame#CommandDrawer QLineEdit {
                background-color: #12141C;
                color: #E2E8F0;
                border: 1px solid #8B5CF6;
                border-radius: 12px;
                padding: 12px;
                font-family: 'Segoe UI', 'Inter', 'Helvetica Neue', sans-serif;
                font-size: 13pt;
                selection-background-color: #6366F1;
                selection-color: #E2E8F0;
            }
            QFrame#CommandDrawer QLineEdit:focus {
                border-color: #A78BFA;
                background-color: #151923;
            }
            """
        )

        try:
            shadow = QGraphicsDropShadowEffect(self)
            shadow.setBlurRadius(25.0)
            shadow.setOffset(0.0, 0.0)
            shadow.setColor(QColor(0, 0, 0, 153))
            self.setGraphicsEffect(shadow)
        except Exception:
            pass

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(6)

        title = QLabel("SYSTEM CONSOLE", self)
        title.setStyleSheet(
            "color: #E2E8F0;"
            "font-family: 'Segoe UI', 'Inter', 'Helvetica Neue', sans-serif;"
            "font-size: 11px;"
            "font-weight: 700;"
        )
        layout.addWidget(title)

        hint = QLabel("/flush   /shift   /stats   /agent   /synthesize   /critique   /research", self)
        hint.setStyleSheet("color: #8892B0; font-family: Consolas, 'Cascadia Code', 'Courier New', monospace; font-size: 9pt;")
        layout.addWidget(hint)

        self.command_input = QLineEdit(self)
        self.command_input.setPlaceholderText("Type command (/synthesize, /critique, /research, /agent) and press Enter")
        self.command_input.returnPressed.connect(self._submit)
        layout.addWidget(self.command_input)

        self.hide()

    def toggle(self):
        if self.isVisible():
            self.hide()
            return
        self.show()
        self.raise_()
        self.command_input.setFocus()

    def _parse_command(self, raw: str) -> Tuple[str, Any]:
        text = raw.strip()
        if not text:
            return "", ""

        if not text.startswith("/"):
            text = f"/{text}"

        pieces = text.split(maxsplit=1)
        cmd = pieces[0]
        if len(pieces) == 1:
            return cmd, ""

        arg_text = pieces[1].strip()
        if (arg_text.startswith("{") and arg_text.endswith("}")) or (
            arg_text.startswith("[") and arg_text.endswith("]")
        ):
            try:
                return cmd, json.loads(arg_text)
            except Exception:
                return cmd, arg_text

        return cmd, arg_text

    def _submit(self):
        raw = self.command_input.text()
        cmd, args = self._parse_command(raw)
        if not cmd:
            return
        self.command_submitted.emit(cmd, args)
        self.command_input.clear()
        self.hide()


class GenesisWidget(QWidget):
    """Clinical Genesis chamber widget managed by the master shell."""

    lore_results_ready = Signal(object)
    status_message = Signal(str)
    batch_state_changed = Signal(bool)
    workspace_word_count_changed = Signal(int)

    SAFE_VRAM_BUDGET_MB = 11488
    AUTOSAVE_IDLE_MS = 3000
    LORE_RADAR_IDLE_MS = 520
    DIRECTOR_IDLE_SIGNAL_MS = 1200
    TYPING_EVENT_MIN_INTERVAL_SEC = 0.35
    TELEMETRY_IDLE_POLL_MS = 200
    TELEMETRY_BATCH_POLL_MS = 100
    WORKSPACE_DIR = Path("C:/Jarvis/workspace")
    DEFAULT_WORKSPACE_PATH = WORKSPACE_DIR / "genesis_workspace.md"
    WORKSPACE_DOC_KEY = "genesis_workspace_main"

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)

        self._dirty = False
        self._saved = True
        self._last_save_ts = 0.0

        self._lore_radar_seq = 0
        self._manual_search_seq = 0
        self._latest_radar_query = ""
        self._last_typing_event_ts = 0.0
        self._batch_active = False

        self._agent_pulse_on = True
        self._agent_states: Dict[str, str] = {
            "librarian": "HIBERNATING",
            "critic": "HIBERNATING",
            "researcher": "HIBERNATING",
        }
        self._agent_status_widgets: Dict[str, Dict[str, QLabel]] = {}

        self._ensure_workspace_schema()

        self.setObjectName("GenesisWidget")
        self.setStyleSheet(
            """
            QWidget#GenesisWidget {
                background-color: #0B0C12;
                color: #E2E8F0;
                font-family: 'Segoe UI', 'Inter', 'Helvetica Neue', sans-serif;
            }
            QLabel {
                color: #E2E8F0;
                font-family: 'Segoe UI', 'Inter', 'Helvetica Neue', sans-serif;
            }
            QPlainTextEdit {
                background-color: #15161E;
                color: #E2E8F0;
                border: 1px solid #2A263D;
                border-radius: 10px;
                selection-background-color: #6366F1;
                selection-color: #E2E8F0;
                font-family: Consolas, 'Cascadia Code', 'Courier New', monospace;
                font-size: 10pt;
            }
            QPlainTextEdit#WorkspaceEditor {
                background-color: #0E0F15;
                color: #E2E8F0;
                border: 1px solid #2A263D;
                border-radius: 14px;
                padding: 20px 40px;
                font-family: 'Segoe UI', 'Inter', 'Helvetica Neue', sans-serif;
                font-size: 14pt;
            }
            QPlainTextEdit#WorkspaceEditor:focus {
                border-color: #3B3270;
            }
            """
        )

        self._init_ui()
        self.lore_results_ready.connect(self._apply_lore_results)
        self._init_timers()
        self._load_workspace_state()

    def _ensure_workspace_schema(self):
        self.WORKSPACE_DIR.mkdir(parents=True, exist_ok=True)
        try:
            umb.execute_read(
                """
                CREATE TABLE IF NOT EXISTS workspace_documents (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    doc_key TEXT NOT NULL UNIQUE,
                    file_path TEXT NOT NULL,
                    checksum TEXT,
                    content TEXT NOT NULL,
                    updated_at REAL NOT NULL
                )
                """
            )
            columns = umb.execute_read("PRAGMA table_info(workspace_documents)")
            col_names = {str(row["name"]) for row in columns}
            if "checksum" not in col_names:
                umb.commit_async("ALTER TABLE workspace_documents ADD COLUMN checksum TEXT")

            umb.execute_read(
                """
                CREATE INDEX IF NOT EXISTS idx_workspace_updated_at
                ON workspace_documents(updated_at)
                """
            )
        except Exception as exc:
            logger.warning("Workspace schema ensure failed: %s", exc)

    def _build_lore_sidebar(self, parent: QWidget) -> QFrame:
        sidebar = QFrame(parent)
        sidebar.setObjectName("LoreSidebar")
        sidebar.setFrameShape(QFrame.Shape.NoFrame)
        sidebar.setMinimumWidth(320)
        sidebar.setMaximumWidth(460)
        sidebar.setStyleSheet(
            """
            QFrame#LoreSidebar {
                background-color: #15161E;
                border: 1px solid #2A263D;
                border-radius: 14px;
            }
            QFrame#LoreSidebar QLabel {
                color: #8892B0;
                font-family: 'Segoe UI', 'Inter', 'Helvetica Neue', sans-serif;
            }
            QFrame#LoreSidebar QLineEdit {
                background-color: #0E0F15;
                color: #E2E8F0;
                border: 1px solid #2A263D;
                border-radius: 10px;
                padding: 8px 10px;
                font-family: Consolas, 'Cascadia Code', 'Courier New', monospace;
                font-size: 10pt;
            }
            QFrame#LoreSidebar QPlainTextEdit {
                background-color: #0B0C12;
                color: #AAB6CD;
                border: 1px solid #2A263D;
                border-radius: 10px;
                padding: 10px;
                font-family: Consolas, 'Cascadia Code', 'Courier New', monospace;
                font-size: 10pt;
            }
            QFrame#LoreRadarView {
                background-color: #0E0F15;
                border: 1px solid #2A263D;
                border-radius: 10px;
            }
            QLabel#LoreRadarStatus {
                color: #8892B0;
                font-family: 'Segoe UI', 'Inter', 'Helvetica Neue', sans-serif;
                font-size: 10px;
                background: transparent;
            }
            QScrollArea#RadarNodeScroll {
                background-color: #0E0F15;
                border: 0px;
            }
            QScrollArea#RadarNodeScroll > QWidget > QWidget {
                background: #0E0F15;
            }
            QPushButton#LoreRadarNode {
                background-color: #15161E;
                color: #E2E8F0;
                border: 1px solid #8B5CF6;
                border-radius: 6px;
                padding: 6px 10px;
                text-align: left;
                font-family: 'Segoe UI', 'Inter', 'Helvetica Neue', sans-serif;
                font-size: 10px;
            }
            QPushButton#LoreRadarNode:hover {
                background-color: #1B1D29;
                color: #F1F5F9;
                border: 1px solid #A78BFA;
            }
            QPushButton#LoreRadarNode:pressed {
                background-color: #232536;
            }
            QToolTip {
                background-color: #15161E;
                color: #E2E8F0;
                border: 1px solid #8B5CF6;
                padding: 8px;
                font-family: Consolas, 'Cascadia Code', 'Courier New', monospace;
                font-size: 10px;
            }
            QFrame#AgentActivityPanel {
                background-color: #11121A;
                border: 1px solid #2A263D;
                border-radius: 10px;
            }
            QFrame#AgentRow {
                background-color: rgba(255, 255, 255, 0.02);
                border: 1px solid #1F2230;
                border-radius: 8px;
            }
            """
        )

        layout = QVBoxLayout(sidebar)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(8)

        title = QLabel("LORE RADAR", sidebar)
        title.setStyleSheet("font-size: 13px; font-weight: 700; color: #E2E8F0;")
        layout.addWidget(title)

        hint = QLabel("Semantic retrieval from local UMB vectors", sidebar)
        hint.setStyleSheet("font-size: 9px; color: #8892B0;")
        layout.addWidget(hint)

        self.lore_query_input = QLineEdit(sidebar)
        self.lore_query_input.setPlaceholderText("Manual query (press Enter)")
        self.lore_query_input.returnPressed.connect(self._on_manual_lore_query)
        layout.addWidget(self.lore_query_input)

        manual_label = QLabel("QUERY RESULTS", sidebar)
        manual_label.setStyleSheet("font-size: 10px; font-weight: 600; color: #AAB6CD;")
        layout.addWidget(manual_label)

        self.manual_lore_results = QPlainTextEdit(sidebar)
        self.manual_lore_results.setReadOnly(True)
        self.manual_lore_results.setPlaceholderText("Manual lore scans and swarm reports will appear here.")
        self.manual_lore_results.setMinimumHeight(180)
        layout.addWidget(self.manual_lore_results)

        radar_label = QLabel("CURRENT PARAGRAPH", sidebar)
        radar_label.setStyleSheet("font-size: 10px; font-weight: 600; color: #AAB6CD;")
        layout.addWidget(radar_label)

        self.lore_radar_results = LoreRadarView(sidebar)
        self.lore_radar_results.setPlaceholderText("Live radar will track your active paragraph.")
        self.lore_radar_results.node_activated.connect(self._insert_lore_radar_content)
        layout.addWidget(self.lore_radar_results, 1)

        activity_label = QLabel("AGENT ACTIVITY", sidebar)
        activity_font = QFont(activity_label.font())
        activity_font.setBold(True)
        activity_font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 0.9)
        activity_label.setFont(activity_font)
        activity_label.setStyleSheet("font-size: 10px; font-weight: 700; color: #8892B0;")
        layout.addWidget(activity_label)

        self.agent_activity_panel = QFrame(sidebar)
        self.agent_activity_panel.setObjectName("AgentActivityPanel")
        panel_layout = QVBoxLayout(self.agent_activity_panel)
        panel_layout.setContentsMargins(8, 8, 8, 8)
        panel_layout.setSpacing(6)

        self.agent_activity_summary = QLabel("Swarm hibernating", self.agent_activity_panel)
        self.agent_activity_summary.setStyleSheet("font-size: 9px; color: #8892B0;")
        panel_layout.addWidget(self.agent_activity_summary)

        for agent_key, icon, title_text in (
            ("librarian", "\U0001F4D6", "Librarian"),
            ("critic", "\u2696", "Critic"),
            ("researcher", "\U0001F50E", "Researcher"),
        ):
            row = QFrame(self.agent_activity_panel)
            row.setObjectName("AgentRow")
            row_layout = QHBoxLayout(row)
            row_layout.setContentsMargins(0, 0, 0, 0)
            row_layout.setSpacing(6)

            icon_label = QLabel(icon, row)
            icon_label.setFixedWidth(20)
            icon_label.setStyleSheet("font-size: 12px; color: #5B7382;")
            row_layout.addWidget(icon_label)

            dot_label = QLabel("\u25CF", row)
            dot_label.setFixedWidth(12)
            dot_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            dot_label.setStyleSheet("font-size: 11px; color: #2A263D;")
            row_layout.addWidget(dot_label)

            name_label = QLabel(title_text.upper(), row)
            name_font = QFont(name_label.font())
            name_font.setBold(True)
            name_font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 0.7)
            name_label.setFont(name_font)
            name_label.setStyleSheet("font-size: 10px; color: #8892B0;")
            row_layout.addWidget(name_label, 1)

            state_label = QLabel("HIBERNATING", row)
            state_label.setStyleSheet(
                "background-color: #0C1217;"
                "color: #8FA5B1;"
                "border: 1px solid #1E2B34;"
                "border-radius: 4px;"
                "padding: 2px 6px;"
                "font-size: 9px;"
                "font-weight: 700;"
            )
            row_layout.addWidget(state_label)

            self._agent_status_widgets[agent_key] = {
                "icon": icon_label,
                "dot": dot_label,
                "name": name_label,
                "state": state_label,
            }
            panel_layout.addWidget(row)

        layout.addWidget(self.agent_activity_panel)

        self.lore_engine_label = QLabel("ENGINE: BOOTING", sidebar)
        self.lore_engine_label.setStyleSheet("font-size: 9px; color: #2DD4BF;")
        layout.addWidget(self.lore_engine_label)

        return sidebar

    def _init_ui(self):
        shell = QHBoxLayout(self)
        shell.setContentsMargins(20, 18, 20, 18)
        shell.setSpacing(18)

        left_panel = QWidget(self)
        left_panel.setObjectName("WorkspaceColumn")
        left_layout = QVBoxLayout(left_panel)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(14)

        editor_label = QLabel("Workspace Editor", left_panel)
        editor_label.setStyleSheet("font-size: 13px; font-weight: 700; color: #E2E8F0;")
        left_layout.addWidget(editor_label)

        self.workspace_editor = QPlainTextEdit(left_panel)
        self.workspace_editor.setObjectName("WorkspaceEditor")
        self.workspace_editor.setViewportMargins(32, 20, 32, 20)
        self.workspace_editor.setPlaceholderText(
            "Genesis Workspace (3s idle autosave with checksum).\n"
            "Use Ctrl+` in Jarvis Shell for /flush, /shift, /stats, /synthesize, /critique, and /research."
        )
        left_layout.addWidget(self.workspace_editor, 1)

        shell.addWidget(left_panel, 3)

        self.lore_sidebar = self._build_lore_sidebar(self)
        shell.addWidget(self.lore_sidebar, 1)

        self.lore_engine_label.setText(
            f"ENGINE: {vector_engine.engine_kind.upper()} | INDEX: {vector_engine.index_size}"
        )
        self._render_agent_activity()

    def _init_timers(self):
        self.autosave_timer = QTimer(self)
        self.autosave_timer.setSingleShot(True)
        self.autosave_timer.setInterval(self.AUTOSAVE_IDLE_MS)
        self.autosave_timer.timeout.connect(self._autosave_workspace)

        self.idle_emit_timer = QTimer(self)
        self.idle_emit_timer.setSingleShot(True)
        self.idle_emit_timer.setInterval(self.DIRECTOR_IDLE_SIGNAL_MS)
        self.idle_emit_timer.timeout.connect(self._emit_idle_state)

        self.workspace_editor.textChanged.connect(self._on_editor_text_changed)
        self.workspace_editor.cursorPositionChanged.connect(self._schedule_lore_radar_refresh)

        self.lore_radar_timer = QTimer(self)
        self.lore_radar_timer.setSingleShot(True)
        self.lore_radar_timer.setInterval(self.LORE_RADAR_IDLE_MS)
        self.lore_radar_timer.timeout.connect(self._refresh_lore_radar)

        self.agent_pulse_timer = QTimer(self)
        self.agent_pulse_timer.setInterval(320)
        self.agent_pulse_timer.timeout.connect(self._advance_agent_pulse)
        self.agent_pulse_timer.start()

    def _load_workspace_state(self):
        content = ""

        if self.DEFAULT_WORKSPACE_PATH.exists():
            try:
                content = self.DEFAULT_WORKSPACE_PATH.read_text(encoding="utf-8")
            except Exception as exc:
                logger.warning("Workspace file load failed: %s", exc)

        if not content:
            try:
                rows = umb.execute_read(
                    """
                    SELECT content
                    FROM workspace_documents
                    WHERE doc_key = ?
                    LIMIT 1
                    """,
                    (self.WORKSPACE_DOC_KEY,),
                )
                if rows:
                    content = str(rows[0]["content"] or "")
            except Exception as exc:
                logger.debug("Workspace DB load fault: %s", exc)

        if content:
            self.workspace_editor.blockSignals(True)
            self.workspace_editor.setPlainText(content)
            self.workspace_editor.blockSignals(False)

        self._dirty = False
        self._set_saved_label(saved=True)
        self._schedule_lore_radar_refresh()
        self._emit_word_count()

    def _set_saved_label(self, saved: bool):
        self._saved = bool(saved)

    def _show_status_message(self, message: str):
        text = str(message or "").strip()
        if text:
            self.status_message.emit(text)

    def _emit_word_count(self):
        self.workspace_word_count_changed.emit(self.current_word_count())

    def current_word_count(self) -> int:
        text = self.workspace_editor.toPlainText() if hasattr(self, "workspace_editor") else ""
        return len([piece for piece in re.split(r"\s+", str(text).strip()) if piece])

    def set_batch_active(self, active: bool):
        self._batch_active = bool(active)

    def handle_agent_state_change(self, data: Dict[str, Any]):
        self._handle_agent_state_change(data)

    def handle_system_event(self, event_type: str, payload: str):
        self._handle_system_event(event_type, payload)

    def handle_command_submission(self, cmd: str, args: Any):
        self._on_command_submitted(cmd, args)

    @staticmethod
    def _decode_event_payload(payload: str) -> Dict[str, Any]:
        raw = str(payload or "").strip()
        if not raw:
            return {}
        try:
            decoded = json.loads(raw)
            return decoded if isinstance(decoded, dict) else {}
        except Exception:
            return {}

    @staticmethod
    def _is_agent_active_state(state: str) -> bool:
        return str(state or "").upper() in {"THINKING", "INDEXING"}

    def _render_agent_activity(self):
        active_agents: List[str] = []

        for agent_key, widget_map in dict(self._agent_status_widgets).items():
            state = str(self._agent_states.get(agent_key, "HIBERNATING")).upper()
            is_active = self._is_agent_active_state(state)
            if is_active:
                active_agents.append(agent_key)

            pulse_color = "#FBBF24" if self._agent_pulse_on else "#D7A62A"
            if state in {"HIBERNATING", "SLEEPING", "OFFLINE"}:
                dot_color = "#2A263D"
                icon_color = "#6B7280"
                state_bg = "#191B24"
                state_fg = "#8892B0"
                state_border = "#2A263D"
            elif is_active:
                dot_color = pulse_color
                icon_color = pulse_color
                state_bg = "#2D2411"
                state_fg = pulse_color
                state_border = "#FBBF24"
            else:
                dot_color = "#2DD4BF"
                icon_color = "#2DD4BF"
                state_bg = "#113531"
                state_fg = "#2DD4BF"
                state_border = "#1C6B60"

            icon_label = widget_map["icon"]
            icon_label.setStyleSheet(f"font-size: 12px; color: {icon_color};")

            dot_label = widget_map["dot"]
            dot_label.setStyleSheet(f"font-size: 11px; color: {dot_color};")

            name_label = widget_map["name"]
            name_label.setStyleSheet("font-size: 10px; font-weight: 700; color: #8892B0;")

            state_label = widget_map["state"]
            state_label.setText(state)
            state_label.setStyleSheet(
                f"background-color: {state_bg};"
                f"color: {state_fg};"
                f"border: 1px solid {state_border};"
                "border-radius: 4px;"
                "padding: 2px 6px;"
                "font-size: 9px;"
                "font-weight: 700;"
            )

        if active_agents:
            names = ", ".join(agent.title() for agent in active_agents)
            summary_color = "#FBBF24" if self._agent_pulse_on else "#D7A62A"
            summary = f"CCD1 active: {names}"
        else:
            summary_color = "#8892B0"
            summary = "Swarm hibernating"

        self.agent_activity_summary.setText(summary)
        self.agent_activity_summary.setStyleSheet(f"font-size: 9px; color: {summary_color};")

    def _update_agent_states(self, states: Dict[str, Any]):
        for key in ("librarian", "critic", "researcher"):
            if key in states:
                self._agent_states[key] = str(states.get(key) or "HIBERNATING").upper()
        self._render_agent_activity()

    def _advance_agent_pulse(self):
        self._agent_pulse_on = not self._agent_pulse_on
        self._render_agent_activity()

    def _handle_agent_state_change(self, data: Dict[str, Any]):
        if not isinstance(data, dict):
            return

        states = data.get("states", {})
        if isinstance(states, dict):
            self._update_agent_states(states)

        agent = str(data.get("active_agent") or data.get("agent") or "").strip().lower()
        detail = str(data.get("detail") or "").strip()
        if agent:
            lane_label = str(data.get("ccd") or "CCD1").upper()
            fallback_state = self._agent_states.get(agent, "HIBERNATING")
            self._show_status_message(
                f"{lane_label} {agent.upper()}: {detail or fallback_state}"
            )

    def _refresh_lore_after_fold(self, label: str, data: Dict[str, Any]):
        created = int(data.get("created", 0) or 0)
        self._latest_radar_query = ""


        self._schedule_lore_radar_refresh()
        self._show_status_message(f"{label}: {created} invariant node(s) indexed")

    def _set_telemetry_poll_rate(self, batch_active: bool):
        self.batch_state_changed.emit(bool(batch_active))

    def _handle_system_event(self, event_type: str, payload: str):
        data = self._decode_event_payload(payload)

        if event_type == "UI_COMMAND_RESULT":
            message = str(data.get("message", payload) if data else payload)
            self._show_status_message(f"COMMAND RESULT: {message}")
            return

        if event_type == "AGENT_STATE_CHANGE":
            return

        if event_type == "AGENT_ACTIVITY":
            if str(data.get("ccd") or "").upper() == "CCD1" and "batch_model_key" in data:
                return
            self._handle_agent_state_change(data)
            return

        if event_type == "DIRECTOR_BATCH_STATE":
            state = str(data.get("state") or "").strip().lower()
            batch_active = state in {"batch", "acquiring", "active"}
            self.set_batch_active(batch_active)
            self._set_telemetry_poll_rate(batch_active)
            return

        if event_type == "CONTEXT_FOLD_COMPLETED":
            self._refresh_lore_after_fold("CONTEXT FOLD", data)
            return

        if event_type == "LIVE_SYNTHESIS_COMPLETED":
            self._refresh_lore_after_fold("LIVE SYNTHESIS", data)
            return

        if event_type == "DIRECTOR_CRITIC_RESULT":
            self._render_swarm_result("critic", data)
            return

        if event_type == "DIRECTOR_RESEARCH_RESULT":
            self._render_swarm_result("researcher", data)
            return

        if event_type == "DIRECTOR_STATUS":
            state = str(data.get("state") or "unknown").upper()
            detail = str(data.get("detail") or "").strip()
            suffix = f" | {detail}" if detail else ""
            self._show_status_message(f"DIRECTOR: {state}{suffix}")

    def _on_editor_text_changed(self):
        self._dirty = True
        self._set_saved_label(saved=False)
        self.autosave_timer.start()
        self._schedule_lore_radar_refresh()
        self._emit_word_count()

        now = time.time()
        if (now - self._last_typing_event_ts) >= self.TYPING_EVENT_MIN_INTERVAL_SEC:
            umb.log_event(
                "USER_TYPING",
                {
                    "doc_key": self.WORKSPACE_DOC_KEY,
                    "timestamp": now,
                },
            )
            self._last_typing_event_ts = now

        if hasattr(self, "idle_emit_timer"):
            self.idle_emit_timer.start()

    def _emit_idle_state(self):
        umb.log_event(
            "IDLE",
            {
                "doc_key": self.WORKSPACE_DOC_KEY,
                "timestamp": time.time(),
            },
        )

    def _compute_checksum(self, content: str) -> str:
        return hashlib.sha256(content.encode("utf-8", errors="replace")).hexdigest()

    def _autosave_workspace(self):
        if not self._dirty:
            return
        if self._batch_active:
            self.autosave_timer.start(max(1200, int(self.AUTOSAVE_IDLE_MS)))
            return

        content = self.workspace_editor.toPlainText()
        checksum = self._compute_checksum(content)
        now = time.time()

        try:
            self.DEFAULT_WORKSPACE_PATH.write_text(content, encoding="utf-8")
        except Exception as exc:
            logger.warning("Workspace file autosave failed: %s", exc)

        umb.commit_async(
            """
            INSERT INTO workspace_documents (doc_key, file_path, checksum, content, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(doc_key) DO UPDATE SET
                file_path=excluded.file_path,
                checksum=excluded.checksum,
                content=excluded.content,
                updated_at=excluded.updated_at
            """,
            (
                self.WORKSPACE_DOC_KEY,
                str(self.DEFAULT_WORKSPACE_PATH),
                checksum,
                content,
                now,
            ),
        )

        umb.log_event(
            "WORKSPACE_AUTOSAVE",
            {
                "doc_key": self.WORKSPACE_DOC_KEY,
                "path": str(self.DEFAULT_WORKSPACE_PATH),
                "checksum": checksum,
                "chars": len(content),
                "timestamp": now,
            },
        )

        self._dirty = False
        self._last_save_ts = now
        self._set_saved_label(saved=True)
        self._show_status_message(
            f"WORKSPACE SAVED | {len(content)} chars | {time.strftime('%H:%M:%S')}"
        )

    def _on_manual_lore_query(self):
        query = self.lore_query_input.text().strip()
        if not query:
            return

        self._manual_search_seq += 1
        seq = self._manual_search_seq
        self.manual_lore_results.setPlainText("Scanning lore vectors...")
        self._dispatch_lore_search(query=query, top_k=5, target="manual", seq=seq)

    def _schedule_lore_radar_refresh(self):
        if self._batch_active:
            return
        if hasattr(self, "lore_radar_timer"):
            self.lore_radar_timer.start()

    def _extract_active_paragraph(self) -> str:
        full = self.workspace_editor.toPlainText()
        if not full.strip():
            return ""

        cursor = self.workspace_editor.textCursor()
        pos = int(cursor.position())

        left = full.rfind("\n\n", 0, pos)
        right = full.find("\n\n", pos)

        start = 0 if left < 0 else left + 2
        end = len(full) if right < 0 else right

        paragraph = full[start:end].strip()
        if paragraph:
            return paragraph

        return str(cursor.block().text() or "").strip()

    def _refresh_lore_radar(self):
        paragraph = self._extract_active_paragraph()
        if not paragraph:
            self.lore_radar_results.setPlainText("No active paragraph to scan.")
            return

        query = paragraph[:900]
        if query == self._latest_radar_query:
            return

        self._latest_radar_query = query
        self._lore_radar_seq += 1
        seq = self._lore_radar_seq

        self.lore_radar_results.setPlainText("Scanning semantic lore graph...")
        self._dispatch_lore_search(query=query, top_k=3, target="radar", seq=seq)

    def _dispatch_lore_search(self, query: str, top_k: int, target: str, seq: int):
        def worker():
            try:
                hits = vector_engine.search_lore(query=query, k=top_k)
                payload: Dict[str, Any] = {
                    "target": target,
                    "seq": seq,
                    "query": query,
                    "hits": hits,
                    "engine": vector_engine.engine_kind,
                    "index_size": vector_engine.index_size,
                }
            except Exception as exc:
                payload = {
                    "target": target,
                    "seq": seq,
                    "query": query,
                    "hits": [],
                    "error": str(exc),
                    "engine": vector_engine.engine_kind,
                    "index_size": vector_engine.index_size,
                }

            self.lore_results_ready.emit(payload)

        thread = threading.Thread(
            target=worker,
            daemon=True,
            name=f"Lore_Search_{target}_{seq}",
        )
        thread.start()

    def _format_lore_hits(self, hits: List[Dict[str, Any]], limit: int) -> str:
        if not hits:
            return "No semantic lore matches were found."

        lines: List[str] = []
        for idx, hit in enumerate(hits[:limit], start=1):
            entity = str(hit.get("entity_name") or "Lore Node")
            content = str(hit.get("content") or "").strip()
            score = float(hit.get("score", 0.0) or 0.0)
            trimmed = (content[:297] + "...") if len(content) > 300 else content
            lines.append(f"{idx}. [{entity}] ({score:.3f})\n{trimmed}")

        return "\n\n".join(lines)

    @staticmethod
    def _normalize_report_lines(value: Any, limit: int = 5) -> List[str]:
        if isinstance(value, list):
            return [str(item).strip() for item in value if str(item).strip()][:limit]
        if isinstance(value, str) and value.strip():
            return [value.strip()]
        return []

    def _compose_research_focus_query(self, text: str) -> str:
        seen = set()
        proper_nouns: List[str] = []
        for match in re.findall(r"\b[A-Z][a-zA-Z]{2,}(?:\s+[A-Z][a-zA-Z]{2,})*\b", str(text or "")):
            candidate = str(match).strip()
            lowered = candidate.lower()
            if not candidate or lowered in seen or candidate == "Chapter":
                continue
            seen.add(lowered)
            proper_nouns.append(candidate)
            if len(proper_nouns) >= 6:
                break

        if proper_nouns:
            return "Check lore consistency for: " + ", ".join(proper_nouns)

        trimmed = " ".join(str(text or "").split()[:18]).strip()
        return trimmed or "Inspect recent prose for lore contradictions or missing canon."

    def _render_swarm_result(self, agent: str, data: Dict[str, Any]):
        if not isinstance(data, dict):
            return

        normalized_agent = str(agent or "swarm").strip().lower()
        title = "CRITIC REPORT" if normalized_agent == "critic" else "RESEARCHER REPORT"
        summary = str(data.get("summary") or "").strip()
        lines: List[str] = [title]
        if summary:
            lines.append(summary)

        if normalized_agent == "critic":
            sections = [
                ("Strengths", self._normalize_report_lines(data.get("strengths"))),
                ("Risks", self._normalize_report_lines(data.get("risks"))),
                ("Revision Focus", self._normalize_report_lines(data.get("revision_focus"))),
            ]
        else:
            lore_hits = []
            for hit in list(data.get("related_hits") or [])[:3]:
                if not isinstance(hit, dict):
                    continue
                entity = str(hit.get("entity_name") or "Lore Node")
                content = str(hit.get("content") or "").strip()
                lore_hits.append(f"{entity}: {content}" if content else entity)
            sections = [
                ("Contradictions", self._normalize_report_lines(data.get("contradictions"))),
                ("Missing Context", self._normalize_report_lines(data.get("missing_context"))),
                ("Follow-up Queries", self._normalize_report_lines(data.get("follow_up_queries"))),
                ("Related Lore", lore_hits),
            ]

        for heading, items in sections:
            if not items:
                continue
            lines.append("")
            lines.append(f"{heading}:")
            for item in items:
                lines.append(f"- {item}")

        report = "\n".join(lines).strip() or f"{title}\nNo report content returned."
        self.manual_lore_results.setPlainText(report)
        scroll_bar = self.manual_lore_results.verticalScrollBar()
        if scroll_bar is not None:
            scroll_bar.setValue(0)
        self._show_status_message(f"{title}: synced to swarm panel")

    def _insert_lore_radar_content(self, content: str):
        lore_text = str(content or "").strip()
        if not lore_text:
            return

        self.workspace_editor.insertPlainText(lore_text)
        self.workspace_editor.setFocus()
        self._show_status_message("LORE RADAR: invariant inserted into workspace")
    def _apply_lore_results(self, payload: Any):
        if not isinstance(payload, dict):
            return

        target = str(payload.get("target") or "")
        seq = int(payload.get("seq", 0) or 0)

        if target == "radar" and seq != self._lore_radar_seq:
            return
        if target == "manual" and seq != self._manual_search_seq:
            return

        engine = str(payload.get("engine", "unknown")).upper()
        index_size = int(payload.get("index_size", 0) or 0)
        self.lore_engine_label.setText(f"ENGINE: {engine} | INDEX: {index_size}")

        error = str(payload.get("error") or "").strip()
        hit_list: List[Dict[str, Any]] = []
        if error:
            text = f"Vector search unavailable:\n{error}"
        else:
            hits = payload.get("hits")
            hit_list = hits if isinstance(hits, list) else []
            limit = 3 if target == "radar" else 5
            text = self._format_lore_hits(hit_list, limit)

        if target == "manual":
            self.manual_lore_results.setPlainText(text)
            return

        if error:
            self.lore_radar_results.setPlainText(text)
        else:
            self.lore_radar_results.set_hits(hit_list[:3])

        if not error:
            umb.log_event(
                "LORE_RADAR_ANALYSIS",
                {
                    "target": "radar",
                    "query": str(payload.get("query") or ""),
                    "hits_count": len(hit_list),
                    "top_entities": [
                        str(hit.get("entity_name") or "")
                        for hit in hit_list[:3]
                    ],
                    "timestamp": time.time(),
                },
            )

    def _on_command_submitted(self, cmd: str, args: Any):
        normalized = str(cmd or "").strip().lower()
        outgoing_args = args
        batch_commands = {"/synthesize", "synthesize", "/critique", "critique", "/research", "research"}
        if normalized in batch_commands:
            self.set_batch_active(True)
            self._set_telemetry_poll_rate(True)

        if normalized in {"/synthesize", "synthesize"}:
            if args is None or str(args).strip() == "":
                outgoing_args = {"text": self.workspace_editor.toPlainText()}
            self.manual_lore_results.setPlainText("Librarian is performing live synthesis on CCD1...")
        elif normalized in {"/critique", "critique"}:
            focus_text = self._extract_active_paragraph() or self.workspace_editor.toPlainText().strip()
            if isinstance(args, dict):
                outgoing_args = dict(args)
                if not str(outgoing_args.get("text") or "").strip():
                    outgoing_args["text"] = focus_text
            else:
                raw_text = str(args or "").strip()
                outgoing_args = {"text": raw_text or focus_text}
            self.manual_lore_results.setPlainText("Critic is analyzing prose on CCD1...")
        elif normalized in {"/research", "research"}:
            focus_text = self._extract_active_paragraph() or self.workspace_editor.toPlainText().strip()
            if isinstance(args, dict):
                outgoing_args = dict(args)
            else:
                outgoing_args = {"query": str(args or "").strip()}
            if not str(outgoing_args.get("text") or "").strip():
                outgoing_args["text"] = focus_text
            if not str(outgoing_args.get("query") or "").strip():
                outgoing_args["query"] = self._compose_research_focus_query(focus_text)
            self.manual_lore_results.setPlainText("Researcher is cross-checking lore vectors on CCD1...")

        self.send_command(cmd, outgoing_args)

    def send_command(self, cmd: str, args: Any = ""):
        """UI -> Core command pipe via UMB system events."""
        payload = {
            "cmd": str(cmd),
            "args": args,
            "source": "genesis_widget",
            "timestamp": time.time(),
        }
        umb.log_event("UI_COMMAND", payload)
        self._show_status_message(f"COMMAND SENT: {cmd}")

    def shutdown(self):
        for timer_name in ("autosave_timer", "lore_radar_timer", "idle_emit_timer", "agent_pulse_timer"):
            timer = getattr(self, timer_name, None)
            if timer is None:
                continue
            try:
                if timer.isActive():
                    timer.stop()
            except Exception:
                pass

        self._autosave_workspace()

    def closeEvent(self, event: QCloseEvent):  # type: ignore[override]
        self.shutdown()
        event.accept()


GenesisWindow = GenesisWidget

__all__ = [
    "CommandDrawer",
    "FlowLayout",
    "GenesisWidget",
    "GenesisWindow",
    "LoreRadarNode",
    "LoreRadarView",
]






