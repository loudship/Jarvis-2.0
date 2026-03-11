from __future__ import annotations

import time
from uuid import uuid4

from PyQt6.QtCore import QMetaObject, QThread, Qt, pyqtSlot
from PyQt6.QtGui import QCloseEvent
from PyQt6.QtWidgets import QApplication, QLabel, QMainWindow, QPushButton, QStackedWidget, QStatusBar

from core.jarvis.ui.matrix.canvas import NodeCanvasPage
from core.jarvis.ui.matrix.chat_controller import OmniAgentChatController
from core.jarvis.ui.matrix.chat_page import OmniAgentChatDockPanel, OmniAgentChatPage
from core.jarvis.ui.matrix.cognitive_sync_worker import CognitiveSyncWorker
from core.jarvis.ui.matrix.drawers import CollapsibleDock, RosterDock, TelemetryDock
from core.jarvis.ui.matrix.telemetry_worker import TelemetryWorker
from core.jarvis.ui.matrix.ui_heartbeat_worker import UIHeartbeatWorker
from core.jarvis.ui.theme import MUTED_TEXT, apply_cosy_space_theme
from core.jarvis.umb.umb_daemon import ensure_lore_services_started, ensure_sensory_services_started, umb


class JarvisMainWindow(QMainWindow):
    CHAT_PAGE_INDEX = 0
    CANVAS_PAGE_INDEX = 1

    def __init__(self):
        super().__init__()
        self.ui_session_id = str(uuid4())
        self.chat_session_id = str(uuid4())
        self.heartbeat_key = f"matrix_ui:{self.ui_session_id}"
        self.current_execution_id: str | None = None

        self.setWindowTitle("Jarvis 2.0 | Matrix Dashboard")
        self.resize(1680, 980)

        self._init_theme()
        self._init_center_stack()
        self._init_docks()
        self._init_status_bar()
        self._connect_ui()
        self._init_workers()
        self.show_chat_page()

    def _init_theme(self) -> None:
        app = QApplication.instance()
        if app is not None:
            apply_cosy_space_theme(app)

    def _init_center_stack(self) -> None:
        self.chat_controller = OmniAgentChatController(self)
        self.center_stack = QStackedWidget(self)
        self.chat_page = OmniAgentChatPage(controller=self.chat_controller, parent=self.center_stack)
        self.canvas_page = NodeCanvasPage(self.center_stack)
        self.canvas_page.configure_submission_context(
            ui_session_id=self.ui_session_id,
            heartbeat_key=self.heartbeat_key,
            chat_session_id=self.chat_session_id,
            workspace_root="C:/Jarvis",
        )
        self.chat_controller.configure_pipeline_context(
            ui_session_id=self.ui_session_id,
            heartbeat_key=self.heartbeat_key,
            chat_session_id=self.chat_session_id,
            workspace_root="C:/Jarvis",
        )
        self.center_stack.addWidget(self.chat_page)
        self.center_stack.addWidget(self.canvas_page)
        self.setCentralWidget(self.center_stack)

    def _init_docks(self) -> None:
        self.telemetry_dock = TelemetryDock(self)
        self.roster_dock = RosterDock(self)
        self.chat_dock_panel = OmniAgentChatDockPanel(controller=self.chat_controller, parent=self)
        self.chat_dock = CollapsibleDock(
            title="Omni-Agent Chat",
            dock_area=Qt.DockWidgetArea.BottomDockWidgetArea,
            expanded_width=280,
            collapsed_width=40,
            parent=self,
        )
        self.chat_dock.set_panel(self.chat_dock_panel)

        self.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, self.telemetry_dock)
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.roster_dock)
        self.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, self.chat_dock)
        self.resizeDocks([self.telemetry_dock], [340], Qt.Orientation.Horizontal)
        self.resizeDocks([self.roster_dock], [300], Qt.Orientation.Horizontal)
        self.resizeDocks([self.chat_dock], [280], Qt.Orientation.Vertical)

        self.telemetry_panel = self.telemetry_dock.telemetry_panel
        self.roster_panel = self.roster_dock.roster_panel

    def _init_status_bar(self) -> None:
        status_bar = QStatusBar(self)
        self.setStatusBar(status_bar)
        status_bar.showMessage("Matrix Dashboard online")

        self.page_label = QLabel("Center: Omni-Agent Chat", self)
        self.page_label.setStyleSheet("color: #ECECEC; padding-left: 8px;")
        status_bar.addPermanentWidget(self.page_label)

        self.pipeline_label = QLabel("Blueprint transport idle", self)
        self.pipeline_label.setStyleSheet(f"color: {MUTED_TEXT}; padding-left: 12px;")
        status_bar.addPermanentWidget(self.pipeline_label)

        self.telemetry_label = QLabel("Telemetry: starting", self)
        self.telemetry_label.setStyleSheet(f"color: {MUTED_TEXT}; padding-left: 12px;")
        status_bar.addPermanentWidget(self.telemetry_label)

        self.stop_pipeline_button = QPushButton("Stop Pipeline", self)
        self.stop_pipeline_button.setEnabled(False)
        self.stop_pipeline_button.clicked.connect(self.request_pipeline_cancel)
        status_bar.addPermanentWidget(self.stop_pipeline_button)

    def _init_workers(self) -> None:
        ensure_lore_services_started()
        ensure_sensory_services_started()

        self.telemetry_thread = QThread(self)
        self.telemetry_worker = TelemetryWorker()
        self.telemetry_worker.moveToThread(self.telemetry_thread)

        self.telemetry_thread.started.connect(self.telemetry_worker.start)
        self.telemetry_thread.finished.connect(self.telemetry_worker.deleteLater)

        self.telemetry_worker.cpu_sample_ready.connect(self.telemetry_panel.update_cpu_sample)
        self.telemetry_worker.vram_sample_ready.connect(self.telemetry_panel.update_vram_sample)
        self.telemetry_worker.events_ready.connect(self.telemetry_panel.append_events)
        self.telemetry_worker.worker_status.connect(self.telemetry_panel.set_status_message)
        self.telemetry_worker.worker_status.connect(self._handle_worker_status)
        self.telemetry_worker.faulted.connect(self.telemetry_panel.set_status_message)
        self.telemetry_worker.faulted.connect(self._handle_telemetry_fault)

        self.telemetry_thread.start()

        self.heartbeat_worker = UIHeartbeatWorker(self.ui_session_id, self.heartbeat_key, parent=self)
        self.heartbeat_worker.worker_status.connect(self._handle_pipeline_worker_status)
        self.heartbeat_worker.faulted.connect(self._handle_pipeline_fault)
        self.heartbeat_worker.start()

        self.cognitive_sync_worker = CognitiveSyncWorker(self.ui_session_id, parent=self)
        self.cognitive_sync_worker.execution_status_updated.connect(self._handle_execution_status)
        self.cognitive_sync_worker.execution_status_updated.connect(self.chat_controller.handle_execution_status)
        self.cognitive_sync_worker.execution_status_updated.connect(self.canvas_page.handle_execution_status)
        self.cognitive_sync_worker.node_status_updated.connect(self.chat_controller.handle_node_status)
        self.cognitive_sync_worker.node_status_updated.connect(self.canvas_page.handle_node_status)
        self.cognitive_sync_worker.node_result_received.connect(self.chat_controller.handle_node_result)
        self.cognitive_sync_worker.node_result_received.connect(self.canvas_page.handle_node_result)
        self.cognitive_sync_worker.worker_status.connect(self._handle_pipeline_worker_status)
        self.cognitive_sync_worker.faulted.connect(self._handle_pipeline_fault)
        self.cognitive_sync_worker.start()

    def _connect_ui(self) -> None:
        self.chat_page.open_canvas_requested.connect(self.show_canvas_page)
        self.roster_panel.template_selected.connect(self.on_catalog_item_selected)
        self.canvas_page.back_requested.connect(self.show_chat_page)
        self.canvas_page.blueprint_submitted.connect(self.on_blueprint_submitted)
        self.canvas_page.cancel_requested.connect(self.request_pipeline_cancel)
        self.chat_controller.blueprint_requested.connect(self.on_blueprint_submitted)

    @pyqtSlot()
    def show_chat_page(self) -> None:
        self.center_stack.setCurrentIndex(self.CHAT_PAGE_INDEX)
        self.page_label.setText("Center: Omni-Agent Chat")
        self.statusBar().showMessage("Omni-Agent chat ready", 2000)

    @pyqtSlot()
    def show_canvas_page(self) -> None:
        self.center_stack.setCurrentIndex(self.CANVAS_PAGE_INDEX)
        self.page_label.setText("Center: Node Canvas")
        self.statusBar().showMessage("Node canvas ready", 2000)

    @pyqtSlot(str)
    def on_catalog_item_selected(self, template_id: str) -> None:
        self.show_canvas_page()
        node = self.canvas_page.add_node(template_id)
        self.statusBar().showMessage(f"Inserted {node.title} into the canvas", 2400)

    @pyqtSlot(dict)
    def on_blueprint_submitted(self, payload: dict) -> None:
        self.current_execution_id = str(payload.get("execution_id") or "") or None
        self.stop_pipeline_button.setEnabled(bool(self.current_execution_id))
        self.canvas_page.set_can_cancel(bool(self.current_execution_id))
        self.heartbeat_worker.set_execution_id(self.current_execution_id)
        self.cognitive_sync_worker.track_execution(self.current_execution_id)

        command_payload = {
            "cmd": "/pipeline_blueprint",
            "args": payload,
            "source": "matrix_window",
            "timestamp": time.time(),
        }
        umb.log_event("UI_COMMAND", command_payload)
        self.pipeline_label.setText(
            f"Queued {str(payload.get('execution_id') or '')[:8]}  |  {len(payload.get('nodes', []))} node(s)"
        )
        self.statusBar().showMessage("Pipeline blueprint dispatched to the background orchestrator", 3200)

    @pyqtSlot()
    @pyqtSlot(str)
    def request_pipeline_cancel(self, execution_id: str | None = None) -> None:
        target_execution = str(execution_id or self.current_execution_id or "").strip()
        if not target_execution:
            return
        umb.log_event(
            "UI_COMMAND",
            {
                "cmd": "/pipeline_cancel",
                "args": {"execution_id": target_execution, "reason": "user_cancelled"},
                "source": "matrix_window",
                "timestamp": time.time(),
            },
        )
        self.pipeline_label.setText(f"Cancellation requested for {target_execution[:8]}")
        self.statusBar().showMessage("Pipeline cancellation requested", 3200)

    @pyqtSlot(dict)
    def _handle_execution_status(self, payload: dict) -> None:
        execution_id = str(payload.get("execution_id") or "")
        status = str(payload.get("status") or "unknown").lower()
        current_node = str(payload.get("current_node_id") or "")
        self.pipeline_label.setText(f"Execution {execution_id[:8]}  |  {status}  |  {current_node or 'idle'}")
        if status in {"queued", "running"} and execution_id == (self.current_execution_id or execution_id):
            self.stop_pipeline_button.setEnabled(True)
            self.canvas_page.set_can_cancel(True)
        if status in {"succeeded", "failed", "cancelled"} and execution_id == (self.current_execution_id or ""):
            self.heartbeat_worker.set_execution_id(None)
            self.stop_pipeline_button.setEnabled(False)
            self.canvas_page.set_can_cancel(False)
            self.current_execution_id = None

    @pyqtSlot(str)
    def _handle_worker_status(self, text: str) -> None:
        self.telemetry_label.setText(f"Telemetry: {text}")

    @pyqtSlot(str)
    def _handle_telemetry_fault(self, text: str) -> None:
        self.telemetry_label.setText(f"Telemetry fault: {text}")
        self.statusBar().showMessage(text, 4000)

    @pyqtSlot(str)
    def _handle_pipeline_worker_status(self, text: str) -> None:
        self.statusBar().showMessage(text, 2000)

    @pyqtSlot(str)
    def _handle_pipeline_fault(self, text: str) -> None:
        self.pipeline_label.setText(text)
        self.statusBar().showMessage(text, 4000)
        self.stop_pipeline_button.setEnabled(False)
        self.canvas_page.set_can_cancel(False)

    def closeEvent(self, event: QCloseEvent) -> None:
        if hasattr(self, "heartbeat_worker") and self.heartbeat_worker.isRunning():
            self.heartbeat_worker.stop()
            self.heartbeat_worker.wait(1500)
        if hasattr(self, "cognitive_sync_worker") and self.cognitive_sync_worker.isRunning():
            self.cognitive_sync_worker.stop()
            self.cognitive_sync_worker.wait(1500)
        if hasattr(self, "telemetry_thread") and self.telemetry_thread.isRunning():
            QMetaObject.invokeMethod(
                self.telemetry_worker,
                "stop",
                Qt.ConnectionType.BlockingQueuedConnection,
            )
            self.telemetry_thread.quit()
            self.telemetry_thread.wait(1500)
        super().closeEvent(event)
        event.accept()


__all__ = ["JarvisMainWindow"]




