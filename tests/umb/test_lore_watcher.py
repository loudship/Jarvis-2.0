from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from core.jarvis.umb.lore_watcher import LoreWatcher


class RecordingTextHandler:
    def __init__(self) -> None:
        self.processed: list[str] = []
        self.deleted: list[str] = []

    def process_text_file(self, path: str) -> None:
        self.processed.append(str(path))

    def delete_source(self, path: str) -> None:
        self.deleted.append(str(path))


class LoreWatcherTests(unittest.TestCase):
    def test_wait_for_copy_requires_stable_signature_and_openable_file(self) -> None:
        handler = RecordingTextHandler()
        with tempfile.TemporaryDirectory() as tmp_dir:
            path = Path(tmp_dir) / "sample.md"
            path.write_text("alpha", encoding="utf-8")
            watcher = LoreWatcher(tmp_dir, handler, poll_interval=0.01, copy_timeout=0.2)

            with mock.patch.object(watcher, "_can_open_for_write", side_effect=[False, True, True]):
                self.assertTrue(watcher._wait_for_copy(str(path)))

    def test_handle_path_suppresses_duplicate_create_modify_events(self) -> None:
        handler = RecordingTextHandler()
        with tempfile.TemporaryDirectory() as tmp_dir:
            path = Path(tmp_dir) / "sample.md"
            path.write_text("alpha", encoding="utf-8")
            watcher = LoreWatcher(tmp_dir, handler)

            with mock.patch.object(watcher, "_wait_for_copy", return_value=True):
                watcher._handle_path(str(path), is_delete=False)
                watcher._handle_path(str(path), is_delete=False)

        self.assertEqual([str(path)], handler.processed)

    def test_deleted_text_file_routes_to_delete_handler(self) -> None:
        handler = RecordingTextHandler()
        watcher = LoreWatcher("C:/Jarvis/workspace", handler)

        watcher._handle_path("C:/Jarvis/workspace/sample.md", is_delete=True)

        self.assertEqual(["C:/Jarvis/workspace/sample.md"], handler.deleted)


if __name__ == "__main__":
    unittest.main()
