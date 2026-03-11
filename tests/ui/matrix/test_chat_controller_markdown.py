from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QCoreApplication
from PyQt6.QtWidgets import QApplication

from core.jarvis.ui.matrix.chat_controller import OmniAgentChatController
from core.jarvis.ui.matrix.chat_page import OmniAgentChatPage


class ChatControllerMarkdownTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def test_markdown_final_artifact_replaces_stream_history_and_renders_image(self) -> None:
        controller = OmniAgentChatController()
        page = OmniAgentChatPage(controller=controller)

        controller.handle_node_result(
            {
                "node_id": "omni_agent_001",
                "output_port_id": "response",
                "summary": '{"action": "generate_image", "prompt": "cinematic skyline"}',
                "file_path": "",
                "metadata": {"event": "stream_chunk"},
            }
        )
        controller.stream_buffer._flush_tick()

        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir)
            image_path = tmp_path / "generated.png"
            image_path.write_bytes(b"png")
            markdown_path = tmp_path / "response.txt"
            markdown_path.write_text(f"![Generated Image]({image_path.resolve().as_uri()})", encoding="utf-8")

            controller.handle_node_result(
                {
                    "node_id": "omni_agent_001",
                    "output_port_id": "response",
                    "summary": "Generated image ready.",
                    "file_path": str(markdown_path.as_posix()),
                    "metadata": {
                        "event": "final_artifact",
                        "render_as": "markdown",
                        "replace_stream_key": "omni_agent_001.response",
                    },
                }
            )
            QCoreApplication.processEvents()

            snapshot = controller.snapshot()
            stream_entries = [
                item
                for item in snapshot
                if str(item.get("stream_key") or "") == "omni_agent_001.response"
                and str(item.get("type") or "").startswith("stream")
            ]
            markdown_entries = [item for item in snapshot if item.get("type") == "markdown"]
            self.assertEqual([], stream_entries)
            self.assertEqual(1, len(markdown_entries))
            self.assertIn("file:///", markdown_entries[0]["text"])

            transcript_html = page.transcript.toHtml()
            self.assertIn("Generated Image", transcript_html)
            self.assertIn("file:///", transcript_html)

        controller.stream_buffer._timer.stop()
        controller._voice_event_timer.stop()
        page.close()


if __name__ == "__main__":
    unittest.main()

