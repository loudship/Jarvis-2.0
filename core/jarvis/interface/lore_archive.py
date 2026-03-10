import logging
from typing import Any, Dict, List, Optional

try:
    from PySide6.QtCore import Qt, QTimer
    from PySide6.QtWidgets import (
        QFrame,
        QHBoxLayout,
        QLabel,
        QLineEdit,
        QListWidget,
        QListWidgetItem,
        QPlainTextEdit,
        QVBoxLayout,
        QWidget,
    )
except ImportError:  # pragma: no cover
    try:
        from PyQt6.QtCore import Qt, QTimer
        from PyQt6.QtWidgets import (
            QFrame,
            QHBoxLayout,
            QLabel,
            QLineEdit,
            QListWidget,
            QListWidgetItem,
            QPlainTextEdit,
            QVBoxLayout,
            QWidget,
        )
    except ImportError:  # pragma: no cover
        QFrame = object  # type: ignore[assignment]
        QHBoxLayout = object  # type: ignore[assignment]
        QLabel = object  # type: ignore[assignment]
        QLineEdit = object  # type: ignore[assignment]
        QListWidget = object  # type: ignore[assignment]
        QListWidgetItem = object  # type: ignore[assignment]
        QPlainTextEdit = object  # type: ignore[assignment]
        QTimer = object  # type: ignore[assignment]
        QVBoxLayout = object  # type: ignore[assignment]
        QWidget = object  # type: ignore[assignment]
        Qt = object  # type: ignore[assignment]

from core.jarvis.umb.umb_daemon import umb
from core.jarvis.umb.vector_engine import vector_engine

logger = logging.getLogger("Lore_Archive")


class LoreArchiveWidget(QWidget):
    """Browse indexed lore entities and inspect their invariant detail."""

    DEFAULT_SAMPLE_LIMIT = 24
    SEARCH_DEBOUNCE_MS = 180

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._records: List[Dict[str, Any]] = []

        self.setObjectName("LoreArchiveWidget")
        self.setStyleSheet(
            """
            QWidget#LoreArchiveWidget {
                background-color: #0B0C12;
                color: #E2E8F0;
                font-family: 'Segoe UI', 'Inter', 'Helvetica Neue', sans-serif;
            }
            QFrame#ArchivePane,
            QFrame#ArchiveDetailCard {
                background-color: #15161E;
                border: 1px solid #8B5CF6;
                border-radius: 14px;
            }
            QLabel#ArchiveSectionTitle {
                color: #E2E8F0;
                font-size: 13px;
                font-weight: 700;
            }
            QLabel#ArchiveHint,
            QLabel#ArchiveEmpty,
            QLabel#ArchiveMeta {
                color: #8892B0;
            }
            QLabel#ArchiveMeta {
                font-family: Consolas, 'Cascadia Code', 'Courier New', monospace;
                font-size: 10pt;
            }
            QLabel#ArchiveTitle {
                color: #E2E8F0;
                font-size: 16px;
                font-weight: 700;
            }
            QLineEdit#ArchiveSearch {
                background-color: #12141C;
                color: #E2E8F0;
                border: 1px solid #8B5CF6;
                border-radius: 12px;
                padding: 12px;
                font-size: 13pt;
                selection-background-color: #6366F1;
                selection-color: #E2E8F0;
            }
            QListWidget#ArchiveList {
                background-color: #0F1118;
                color: #E2E8F0;
                border: 1px solid #2A263D;
                border-radius: 12px;
                padding: 6px;
                outline: 0;
                font-size: 10pt;
            }
            QListWidget#ArchiveList::item {
                padding: 10px 12px;
                border-radius: 8px;
                margin-bottom: 4px;
            }
            QListWidget#ArchiveList::item:selected {
                background-color: #24203A;
                color: #E2E8F0;
                border: 1px solid #8B5CF6;
            }
            QListWidget#ArchiveList::item:hover {
                background-color: #1B1D29;
            }
            QPlainTextEdit#ArchiveContent {
                background-color: #0B0C12;
                color: #E2E8F0;
                border: 1px solid #2A263D;
                border-radius: 12px;
                padding: 16px;
                font-family: 'Segoe UI', 'Inter', 'Helvetica Neue', sans-serif;
                font-size: 11pt;
                selection-background-color: #6366F1;
                selection-color: #E2E8F0;
            }
            """
        )

        self._init_ui()
        self._init_search_timer()
        self.refresh_archive("")

    def _init_ui(self):
        root = QHBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 18)
        root.setSpacing(18)

        left_pane = QFrame(self)
        left_pane.setObjectName("ArchivePane")
        left_layout = QVBoxLayout(left_pane)
        left_layout.setContentsMargins(16, 16, 16, 16)
        left_layout.setSpacing(12)

        left_title = QLabel("Lore Archive", left_pane)
        left_title.setObjectName("ArchiveSectionTitle")
        left_layout.addWidget(left_title)

        left_hint = QLabel("Search indexed entities or browse the most recent invariants.", left_pane)
        left_hint.setObjectName("ArchiveHint")
        left_hint.setWordWrap(True)
        left_layout.addWidget(left_hint)

        self.search_input = QLineEdit(left_pane)
        self.search_input.setObjectName("ArchiveSearch")
        self.search_input.setPlaceholderText("Search lore entities, dates, places, or treaties")
        self.search_input.textChanged.connect(self._schedule_search)
        self.search_input.returnPressed.connect(self._execute_search)
        left_layout.addWidget(self.search_input)

        self.search_status = QLabel("Loading archive sample...", left_pane)
        self.search_status.setObjectName("ArchiveMeta")
        left_layout.addWidget(self.search_status)

        self.entity_list = QListWidget(left_pane)
        self.entity_list.setObjectName("ArchiveList")
        self.entity_list.currentItemChanged.connect(self._handle_selection_change)
        left_layout.addWidget(self.entity_list, 1)

        right_pane = QFrame(self)
        right_pane.setObjectName("ArchiveDetailCard")
        right_layout = QVBoxLayout(right_pane)
        right_layout.setContentsMargins(18, 18, 18, 18)
        right_layout.setSpacing(12)

        self.detail_title = QLabel("No invariant selected", right_pane)
        self.detail_title.setObjectName("ArchiveTitle")
        right_layout.addWidget(self.detail_title)

        self.detail_empty = QLabel(
            "Pick an archive entry to inspect the full invariant and its stored memory signature.",
            right_pane,
        )
        self.detail_empty.setObjectName("ArchiveEmpty")
        self.detail_empty.setWordWrap(True)
        right_layout.addWidget(self.detail_empty)

        self.detail_content = QPlainTextEdit(right_pane)
        self.detail_content.setObjectName("ArchiveContent")
        self.detail_content.setReadOnly(True)
        self.detail_content.setPlaceholderText("Invariant detail will appear here.")
        right_layout.addWidget(self.detail_content, 1)

        meta_row = QHBoxLayout()
        meta_row.setSpacing(16)

        self.source_label = QLabel("Source: --", right_pane)
        self.source_label.setObjectName("ArchiveMeta")
        meta_row.addWidget(self.source_label)

        self.tokens_label = QLabel("Tokens: --", right_pane)
        self.tokens_label.setObjectName("ArchiveMeta")
        meta_row.addWidget(self.tokens_label)

        self.score_label = QLabel("Score: --", right_pane)
        self.score_label.setObjectName("ArchiveMeta")
        meta_row.addWidget(self.score_label)

        meta_row.addStretch(1)
        right_layout.addLayout(meta_row)

        root.addWidget(left_pane, 2)
        root.addWidget(right_pane, 3)

    def _init_search_timer(self):
        self.search_timer = QTimer(self)
        self.search_timer.setSingleShot(True)
        self.search_timer.setInterval(self.SEARCH_DEBOUNCE_MS)
        self.search_timer.timeout.connect(self._execute_search)

    def _schedule_search(self):
        if hasattr(self, "search_timer"):
            self.search_timer.start()

    def _execute_search(self):
        self.refresh_archive(self.search_input.text())

    def refresh_archive(self, query: str = ""):
        search_text = str(query or "").strip()
        try:
            records = self._default_sample() if not search_text else vector_engine.search_lore(search_text, k=20)
        except Exception as exc:
            logger.warning("Lore archive query failed: %s", exc)
            records = []

        self._records = list(records or [])
        self._populate_list(self._records, search_text)

    def _default_sample(self) -> List[Dict[str, Any]]:
        try:
            rows = umb.execute_read(
                """
                SELECT id, entity_name, content
                FROM genesis_lore
                ORDER BY id DESC
                LIMIT ?
                """,
                (self.DEFAULT_SAMPLE_LIMIT,),
            )
        except Exception as exc:
            logger.warning("Lore archive sample fetch failed: %s", exc)
            return []

        sample: List[Dict[str, Any]] = []
        for row in rows:
            sample.append(
                {
                    "id": int(row["id"] or 0),
                    "entity_name": str(row["entity_name"] or "Invariant"),
                    "content": str(row["content"] or ""),
                    "score": 0.0,
                    "metadata": {"source": "Librarian"},
                }
            )
        return sample

    def _populate_list(self, records: List[Dict[str, Any]], query: str):
        self.entity_list.clear()

        if not records:
            self.search_status.setText(
                "No archive hits found." if query else "No indexed lore found in genesis_lore."
            )
            self._render_record(None)
            return

        label = f"{len(records)} result(s)" if query else f"Recent sample: {len(records)} invariant(s)"
        self.search_status.setText(label)

        for record in records:
            entity_name = str(record.get("entity_name") or "Invariant")
            score = float(record.get("score", 0.0) or 0.0)
            suffix = f"  {score:.3f}" if query and score > 0.0 else ""
            item = QListWidgetItem(f"{entity_name}{suffix}")
            item.setData(Qt.ItemDataRole.UserRole, dict(record))
            self.entity_list.addItem(item)

        self.entity_list.setCurrentRow(0)

    def _handle_selection_change(self, current: Optional[QListWidgetItem], _previous: Optional[QListWidgetItem]):
        payload = current.data(Qt.ItemDataRole.UserRole) if current is not None else None
        record = payload if isinstance(payload, dict) else None
        self._render_record(record)

    def _render_record(self, record: Optional[Dict[str, Any]]):
        if not isinstance(record, dict):
            self.detail_title.setText("No invariant selected")
            self.detail_empty.setText(
                "Pick an archive entry to inspect the full invariant and its stored memory signature."
            )
            self.detail_content.clear()
            self.source_label.setText("Source: --")
            self.tokens_label.setText("Tokens: --")
            self.score_label.setText("Score: --")
            return

        content = str(record.get("content") or "").strip()
        metadata = record.get("metadata") if isinstance(record.get("metadata"), dict) else {}
        source = str(metadata.get("source") or "Librarian")
        tokens = int(metadata.get("tokens") or len(content.split()))
        score = float(record.get("score", 0.0) or 0.0)

        self.detail_title.setText(str(record.get("entity_name") or "Invariant"))
        self.detail_empty.setText("Indexed invariant detail")
        self.detail_content.setPlainText(content or "No stored invariant content available.")
        self.source_label.setText(f"Source: {source}")
        self.tokens_label.setText(f"Tokens: {tokens}")
        self.score_label.setText(f"Score: {score:.3f}" if score > 0.0 else "Score: --")


__all__ = ["LoreArchiveWidget"]

