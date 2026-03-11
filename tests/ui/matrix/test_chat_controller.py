from __future__ import annotations

import os
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QCoreApplication
from PyQt6.QtWidgets import QApplication

from core.jarvis.ui.matrix.chat_controller import OmniAgentChatController
from core.jarvis.ui.matrix.chat_page import OmniAgentChatDockPanel, OmniAgentChatPage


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
            side_effect=[
                [{"max_id": 0}],
                [{"id": 1, "payload": '{"text": "Open the matrix canvas"}'}],
            ],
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


if __name__ == "__main__":
    unittest.main()
