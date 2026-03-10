import json
import logging
import sys
from typing import Any, Dict, List, Optional

try:
    from PySide6.QtCore import QTimer
    from PySide6.QtGui import QCloseEvent, QKeySequence, QShortcut
    from PySide6.QtWidgets import QApplication, QLabel, QMainWindow, QStatusBar, QTabWidget
except ImportError:  # pragma: no cover
    try:
        from PyQt6.QtCore import QTimer
        from PyQt6.QtGui import QCloseEvent, QKeySequence, QShortcut
        from PyQt6.QtWidgets import QApplication, QLabel, QMainWindow, QStatusBar, QTabWidget
    except ImportError:  # pragma: no cover
        QApplication = None  # type: ignore[assignment]
        QLabel = object  # type: ignore[assignment]
        QMainWindow = object  # type: ignore[assignment]
        QStatusBar = object  # type: ignore[assignment]
        QTabWidget = object  # type: ignore[assignment]
        QTimer = object  # type: ignore[assignment]
        QCloseEvent = object  # type: ignore[assignment]
        QKeySequence = object  # type: ignore[assignment]
        QShortcut = object  # type: ignore[assignment]

from core.jarvis.arbiter.vram_daemon import arbiter
from core.jarvis.glm.inference_router import router
from core.jarvis.interface import LoreArchiveWidget
from core.jarvis.interface.genesis_frame import CommandDrawer, GenesisWidget
from core.jarvis.interface.system_matrix import SystemMatrixWidget
from core.jarvis.interface.telemetry_bridge import TelemetryWatcher
from core.jarvis.orchestrator.command_orchestrator import command_orchestrator
from core.jarvis.orchestrator.director import director
from core.jarvis.os_bridge.affinity_manager import affinity

logger = logging.getLogger("Jarvis_Shell")


class JarvisShell(QMainWindow):
    """Master shell that owns global telemetry, commands, and tab orchestration."""

    SAFE_VRAM_BUDGET_MB = 11488
    TELEMETRY_IDLE_POLL_MS = 250
    TELEMETRY_BATCH_POLL_MS = 100
    MODEL_RESIDENCY_POLL_MS = 250

    def __init__(self):
        super().__init__()
        self.gui_thread_protected = bool(affinity.enforce_thread_realtime())
        self._batch_active = False
        self._arbiter_started_by_shell = False
        self._command_orchestrator_started_by_shell = False
        self._director_started_by_shell = False
        self.watcher: Optional[TelemetryWatcher] = None

        self.setWindowTitle("Jarvis 2.0 | Sovereign Shell")
        self.resize(1600, 980)
        self.setStyleSheet(
            """
            QMainWindow {
                background-color: #0B0C12;
                color: #E2E8F0;
                font-family: 'Segoe UI', 'Inter', 'Helvetica Neue', sans-serif;
            }
            QTabWidget::pane {
                border: 0px;
                background-color: #0B0C12;
                top: 0px;
                margin-top: 12px;
            }
            QTabBar {
                qproperty-drawBase: 0;
            }
            QTabBar::tab {
                background-color: transparent;
                color: #8892B0;
                border: 1px solid transparent;
                border-bottom: 2px solid transparent;
                border-radius: 16px;
                padding: 10px 18px;
                margin-right: 8px;
                min-width: 140px;
                font-size: 11px;
                font-weight: 600;
            }
            QTabBar::tab:hover {
                background-color: #131620;
                color: #E2E8F0;
                border: 1px solid #2A263D;
            }
            QTabBar::tab:selected {
                background-color: #15161E;
                color: #E2E8F0;
                border: 1px solid #2A263D;
                border-bottom: 2px solid #8B5CF6;
            }
            QStatusBar {
                background-color: #0B0C12;
                color: #8892B0;
                border-top: 1px solid #2A263D;
            }
            QStatusBar::item {
                border: 0px;
            }
            QLabel {
                color: #E2E8F0;
            }
            QScrollBar:vertical {
                width: 10px;
                background: transparent;
                margin: 0px;
            }
            QScrollBar:horizontal {
                height: 10px;
                background: transparent;
                margin: 0px;
            }
            QScrollBar::handle:vertical,
            QScrollBar::handle:horizontal {
                background-color: #2A263D;
                border-radius: 5px;
                min-height: 28px;
                min-width: 28px;
            }
            QScrollBar::handle:vertical:hover,
            QScrollBar::handle:horizontal:hover {
                background-color: #6366F1;
            }
            QScrollBar::add-line:vertical,
            QScrollBar::sub-line:vertical,
            QScrollBar::add-line:horizontal,
            QScrollBar::sub-line:horizontal {
                width: 0px;
                height: 0px;
                border: none;
                background: transparent;
            }
            QScrollBar::add-page:vertical,
            QScrollBar::sub-page:vertical,
            QScrollBar::add-page:horizontal,
            QScrollBar::sub-page:horizontal {
                background: transparent;
            }
            """
        )

        self._init_ui()
        self._init_services()
        self._init_telemetry()
        self._init_timers()
        self._refresh_model_residency()
        self._update_word_count(self.genesis_widget.current_word_count())

    def _init_ui(self):
        self.tabs = QTabWidget(self)
        self.tabs.setDocumentMode(True)
        self.tabs.setMovable(False)
        self.setCentralWidget(self.tabs)

        self.system_matrix = SystemMatrixWidget(
            safe_vram_budget_mb=self.SAFE_VRAM_BUDGET_MB,
            parent=self.tabs,
        )
        self.genesis_widget = GenesisWidget(parent=self.tabs)
        self.lore_archive = LoreArchiveWidget(parent=self.tabs)

        self.tabs.addTab(self.system_matrix, "System Matrix")
        self.tabs.addTab(self.genesis_widget, "Genesis Chamber")
        self.tabs.addTab(self.lore_archive, "Lore Archive")

        status = QStatusBar(self)
        self.setStatusBar(status)
        self.vram_label = QLabel("VRAM: awaiting telemetry", self)
        self.vram_label.setStyleSheet("color: #2DD4BF; font-weight: 600; padding-left: 12px;")
        self.word_count_label = QLabel("Words: 0", self)
        self.word_count_label.setStyleSheet("color: #8892B0; padding-left: 12px;")
        self.affinity_label = QLabel(
            "GUI: REALTIME" if self.gui_thread_protected else "GUI: UNPROTECTED",
            self,
        )
        self.affinity_label.setStyleSheet(
            "color: #2DD4BF; font-weight: 700; padding-left: 12px;"
            if self.gui_thread_protected
            else "color: #FBBF24; font-weight: 700; padding-left: 12px;"
        )
        status.addPermanentWidget(self.affinity_label)
        status.addPermanentWidget(self.vram_label)
        status.addPermanentWidget(self.word_count_label)
        status.showMessage("Sovereign Shell online")

        self.command_drawer = CommandDrawer(self)
        self.command_drawer.command_submitted.connect(self._handle_command_submission)

        self.command_toggle_shortcut = QShortcut(QKeySequence("Ctrl+`"), self)
        self.command_toggle_shortcut.activated.connect(self.command_drawer.toggle)

        self.command_escape_shortcut = QShortcut(QKeySequence("Escape"), self.command_drawer)
        self.command_escape_shortcut.activated.connect(self.command_drawer.hide)

        self.genesis_widget.status_message.connect(self.statusBar().showMessage)
        self.genesis_widget.batch_state_changed.connect(self._handle_batch_state_hint)
        self.genesis_widget.workspace_word_count_changed.connect(self._update_word_count)

    def _init_services(self):
        try:
            arbiter.start()
            self._arbiter_started_by_shell = True
        except Exception as exc:
            logger.warning("Failed to start VRAM arbiter for shell: %s", exc)

        try:
            command_orchestrator.start()
            self._command_orchestrator_started_by_shell = True
        except Exception as exc:
            logger.warning("Failed to start command orchestrator for shell: %s", exc)

        try:
            director.start()
            self._director_started_by_shell = True
        except Exception as exc:
            logger.warning("Failed to start Director for shell: %s", exc)

    def _init_telemetry(self):
        self.watcher = TelemetryWatcher(poll_interval_ms=self.TELEMETRY_IDLE_POLL_MS, parent=self)
        self.watcher.vram_update.connect(self._handle_vram_update)
        self.watcher.core_update.connect(self.system_matrix.handle_core_update)
        self.watcher.agent_state_change.connect(self.genesis_widget.handle_agent_state_change)
        self.watcher.event_logged.connect(self._handle_system_event)
        self.watcher.start()

    def _init_timers(self):
        self.model_residency_timer = QTimer(self)
        self.model_residency_timer.setInterval(self.MODEL_RESIDENCY_POLL_MS)
        self.model_residency_timer.timeout.connect(self._refresh_model_residency)
        self.model_residency_timer.start()

    def _handle_command_submission(self, cmd: str, args: Any):
        self.tabs.setCurrentWidget(self.genesis_widget)
        self.genesis_widget.handle_command_submission(cmd, args)

    def _handle_vram_update(self, data: Dict[str, Any]):
        usage = int(data.get("usage_mb", 0) or 0)
        risk = str(data.get("risk_name", data.get("raw", "UNKNOWN")) or "UNKNOWN").upper()
        self.system_matrix.handle_vram_update(data)
        self.vram_label.setText(f"VRAM: {risk} | {usage}MB / {self.SAFE_VRAM_BUDGET_MB}MB")

    def _handle_system_event(self, event_type: str, payload: str):
        self.system_matrix.handle_system_event(event_type, payload)
        self.genesis_widget.handle_system_event(event_type, payload)

        normalized = str(event_type or "").strip().upper()
        if normalized == "DIRECTOR_BATCH_STATE":
            data = self._decode_event_payload(payload)
            state = str(data.get("state") or "").strip().lower()
            self._set_batch_active(state in {"batch", "acquiring", "active"})
            self._refresh_model_residency()
        elif normalized in {"CONTEXT_FOLD_COMPLETED", "LIVE_SYNTHESIS_COMPLETED"}:
            self._refresh_model_residency()

    def _handle_batch_state_hint(self, active: bool):
        self._set_batch_active(bool(active))

    def _set_batch_active(self, active: bool):
        self._batch_active = bool(active)
        if self.watcher is not None:
            self.watcher.poll_interval_ms = (
                self.TELEMETRY_BATCH_POLL_MS if self._batch_active else self.TELEMETRY_IDLE_POLL_MS
            )
        self.system_matrix.set_batch_active(self._batch_active)
        self.genesis_widget.set_batch_active(self._batch_active)

    def _refresh_model_residency(self):
        residency: List[Dict[str, Any]] = []
        try:
            for model_key, meta in dict(router.loaded_models).items():
                row = dict(meta)
                row.setdefault("key", model_key)
                residency.append(row)
        except Exception:
            residency = []
        self.system_matrix.set_model_residency(residency)

    def _update_word_count(self, count: int):
        total = max(0, int(count or 0))
        self.word_count_label.setText(f"Words: {total}")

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

    def resizeEvent(self, event):  # type: ignore[override]
        super().resizeEvent(event)
        drawer_w = min(560, max(360, int(self.width() * 0.36)))
        self.command_drawer.setGeometry(self.width() - drawer_w - 20, 52, drawer_w, 110)

    def closeEvent(self, event: QCloseEvent):  # type: ignore[override]
        if hasattr(self, "model_residency_timer") and self.model_residency_timer.isActive():
            self.model_residency_timer.stop()

        self.genesis_widget.shutdown()

        if self.watcher is not None:
            self.watcher.stop()
            try:
                self.watcher.wait(1200)
            except Exception:
                pass

        if self._arbiter_started_by_shell:
            try:
                arbiter.stop()
            except Exception:
                pass

        if self._command_orchestrator_started_by_shell:
            try:
                command_orchestrator.stop()
            except Exception:
                pass

        if self._director_started_by_shell:
            try:
                director.stop()
            except Exception:
                pass

        event.accept()


def main() -> int:
    if QApplication is None:
        print("Jarvis Shell launch failed: install PySide6 or PyQt6 in this environment.")
        return 1

    app = QApplication(sys.argv)
    shell = JarvisShell()
    shell.show()
    return int(app.exec())


if __name__ == "__main__":
    sys.exit(main())


__all__ = ["JarvisShell", "main"]




