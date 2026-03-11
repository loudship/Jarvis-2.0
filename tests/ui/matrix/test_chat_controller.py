from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QCoreApplication
from PyQt6.QtWidgets import QApplication

from core.jarvis.ui.matrix.chat_controller import OmniAgentChatController
from core.jarvis.ui.matrix.chat_page import OmniAgentChatDockPanel, OmniAgentChatPage
from core.jarvis.umb.umb_daemon import UMB_Daemon


class ChatControllerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def test_center_and_dock_chat_views_share_buffered_transcript_state(self) -> None:
        controller = OmniAgentChatController()
        page = OmniAgentChatPage(controller=controller)
        dock = OmniAgentChatDockPanel(controller=controller)

        controller.handle_execution_status(
            {
                "execution_id": "execution-1234",
                "status": "running",
                "current_node_id": "omni_agent_001",
                "error": "",
            }
        )
        controller.handle_node_status({"node_id": "omni_agent_001", "status": "running", "summary": "Generating"})
        controller.handle_node_result(
            {
                "node_id": "omni_agent_001",
                "output_port_id": "response",
                "summary": "Hello ",
                "file_path": "",
                "metadata": {"event": "stream_chunk"},
            }
        )
        controller.handle_node_result(
            {
                "node_id": "omni_agent_001",
                "output_port_id": "response",
                "summary": "world",
                "file_path": "",
                "metadata": {"event": "stream_chunk"},
            }
        )
        controller.stream_buffer._flush_tick()
        controller.handle_node_result(
            {
                "node_id": "omni_agent_001",
                "output_port_id": "response",
                "summary": "final artifact",
                "file_path": "C:/Jarvis/data/pipeline_cache/final.txt",
                "metadata": {"event": "final_artifact"},
            }
        )
        QCoreApplication.processEvents()

        page_text = page.transcript.toPlainText()
        dock_text = dock.transcript.toPlainText()
        self.assertEqual(page_text, dock_text)
        self.assertIn("[pipeline] RUNNING executio | omni_agent_001", page_text)
        self.assertIn("[node] RUNNING omni_agent_001 | Generating", page_text)
        self.assertIn("[stream] omni_agent_001.response | Hello world", page_text)
        self.assertIn("[result] omni_agent_001.response | final artifact | C:/Jarvis/data/pipeline_cache/final.txt", page_text)

        controller.stream_buffer._timer.stop()
        controller._voice_event_timer.stop()
        page.close()
        dock.close()

    def test_dock_log_queues_user_input_to_omni_agent_blueprint(self) -> None:
        controller = OmniAgentChatController()
        controller.configure_pipeline_context(
            ui_session_id="ui-session-1",
            heartbeat_key="matrix_ui:ui-session-1",
            chat_session_id="chat-session-1",
            workspace_root="C:/Jarvis",
        )
        dock = OmniAgentChatDockPanel(controller=controller)
        requested: list[dict] = []
        controller.blueprint_requested.connect(requested.append)

        dock.input.setText("Draft a local execution plan")
        dock._submit_note()
        QCoreApplication.processEvents()

        self.assertEqual(1, len(requested))
        blueprint = requested[0]
        self.assertEqual(["user_input_001", "omni_agent_001"], blueprint["topological_order"])
        self.assertEqual("ui-session-1", blueprint["ui_session_id"])
        self.assertEqual("matrix_ui:ui-session-1", blueprint["heartbeat_key"])
        self.assertEqual("chat_dock_log", blueprint["ui_context"]["submitted_from"])
        self.assertEqual("omni_agent_chat_dock", blueprint["ui_context"]["surface"])
        self.assertEqual("Draft a local execution plan", blueprint["nodes"][0]["config"]["prompt"])
        self.assertEqual("prompt", blueprint["edges"][0]["source_port_id"])
        self.assertEqual("prompt", blueprint["edges"][0]["target_port_id"])
        self.assertIn("[local] Draft a local execution plan", dock.transcript.toPlainText())

        controller.stream_buffer._timer.stop()
        controller._voice_event_timer.stop()
        dock.close()

    def test_voice_transcriptions_auto_queue_user_prompts(self) -> None:
        with mock.patch(
            "core.jarvis.ui.matrix.chat_controller.umb.execute_read",
            return_value=[{"max_id": 0}],
        ), mock.patch(
            "core.jarvis.ui.matrix.chat_controller.umb.execute_write",
            return_value=[{"id": 1, "text_payload": "Open the matrix canvas"}],
        ):
            controller = OmniAgentChatController()
            requested: list[dict] = []
            controller.blueprint_requested.connect(requested.append)

            controller._poll_voice_transcriptions()
            QCoreApplication.processEvents()

        self.assertEqual(1, len(requested))
        self.assertEqual("Open the matrix canvas", requested[0]["nodes"][0]["config"]["prompt"])
        self.assertIn("[local] Open the matrix canvas", "\n".join(item["text"] for item in controller.snapshot() if item["type"] == "line"))

        controller.stream_buffer._timer.stop()
        controller._voice_event_timer.stop()

    def test_voice_transcriptions_are_claimed_once_across_split_panes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            daemon = UMB_Daemon(db_path=str(Path(tmp_dir) / "jarvis_core.db"))
            controller_a = None
            controller_b = None
            try:
                with mock.patch("core.jarvis.ui.matrix.chat_controller.umb", daemon):
                    controller_a = OmniAgentChatController()
                    controller_b = OmniAgentChatController()
                    controller_a.configure_pipeline_context(
                        ui_session_id="ui-pane-a",
                        heartbeat_key="matrix_ui:ui-pane-a",
                        chat_session_id="chat-pane-a",
                        workspace_root="C:/Jarvis",
                    )
                    controller_b.configure_pipeline_context(
                        ui_session_id="ui-pane-b",
                        heartbeat_key="matrix_ui:ui-pane-b",
                        chat_session_id="chat-pane-b",
                        workspace_root="C:/Jarvis",
                    )
                    controller_a._voice_event_timer.stop()
                    controller_b._voice_event_timer.stop()

                    requested_a: list[dict] = []
                    requested_b: list[dict] = []
                    controller_a.blueprint_requested.connect(requested_a.append)
                    controller_b.blueprint_requested.connect(requested_b.append)

                    daemon.log_event("voice_transcription", {"text": "Open the matrix canvas"})
                    daemon.write_queue.join()

                    controller_a._poll_voice_transcriptions()
                    controller_b._poll_voice_transcriptions()
                    QCoreApplication.processEvents()

                    claimed_rows = daemon.execute_read(
                        """
                        SELECT claimed_by, text_payload
                        FROM system_events
                        WHERE event_type = 'voice_transcription'
                        ORDER BY id ASC
                        """
                    )

                total_requests = len(requested_a) + len(requested_b)
                self.assertEqual(1, total_requests)
                self.assertEqual(1, len(claimed_rows))
                self.assertIn(str(claimed_rows[0]["claimed_by"] or ""), {"ui-pane-a", "ui-pane-b"})
                self.assertEqual("Open the matrix canvas", str(claimed_rows[0]["text_payload"] or ""))
            finally:
                if controller_a is not None:
                    controller_a.stream_buffer._timer.stop()
                    controller_a._voice_event_timer.stop()
                if controller_b is not None:
                    controller_b.stream_buffer._timer.stop()
                    controller_b._voice_event_timer.stop()
                daemon.shutdown()


if __name__ == "__main__":
    unittest.main()
