from __future__ import annotations

import os
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication

from core.jarvis.ui.main_window import JarvisMainWindow
from core.jarvis.ui.matrix.main_window import MatrixWindow


class MainWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def test_main_window_uses_stacked_center_and_required_docks(self) -> None:
        with mock.patch.object(JarvisMainWindow, "_init_workers", autospec=True, return_value=None):
            window = JarvisMainWindow()

        self.assertIs(MatrixWindow, JarvisMainWindow)
        self.assertEqual(2, window.center_stack.count())
        self.assertEqual(window.CHAT_PAGE_INDEX, window.center_stack.currentIndex())
        self.assertEqual(Qt.DockWidgetArea.RightDockWidgetArea, window.dockWidgetArea(window.roster_dock))
        self.assertEqual(Qt.DockWidgetArea.BottomDockWidgetArea, window.dockWidgetArea(window.chat_dock))
        self.assertEqual("Omni-Agent Chat", window.chat_dock.windowTitle())
        self.assertIs(window.chat_dock.widget(), window.chat_dock_panel)
        self.assertEqual("Stop Pipeline", window.stop_pipeline_button.text())
        self.assertEqual("Stop Pipeline", window.canvas_page.stop_button.text())
        self.assertFalse(window.stop_pipeline_button.isEnabled())
        self.assertFalse(window.canvas_page.stop_button.isEnabled())
        window.close()

    def test_request_pipeline_cancel_logs_ui_command(self) -> None:
        with mock.patch.object(JarvisMainWindow, "_init_workers", autospec=True, return_value=None), mock.patch(
            "core.jarvis.ui.main_window.umb.log_event"
        ) as log_event:
            window = JarvisMainWindow()
            window.current_execution_id = "exec-42"
            window.request_pipeline_cancel()

        log_event.assert_called_once()
        event_type, payload = log_event.call_args.args
        self.assertEqual("UI_COMMAND", event_type)
        self.assertEqual("/pipeline_cancel", payload["cmd"])
        self.assertEqual("exec-42", payload["args"]["execution_id"])
        self.assertEqual("user_cancelled", payload["args"]["reason"])
        window.close()


if __name__ == "__main__":
    unittest.main()
