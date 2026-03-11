from __future__ import annotations

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication

from core.jarvis.ui.matrix.stream_buffer import StreamBuffer


class StreamBufferTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def test_stream_buffer_flushes_ordered_batch_on_timer_tick(self) -> None:
        buffer = StreamBuffer(flush_interval_ms=16)
        flushed: list[list[dict]] = []
        buffer.flushed.connect(flushed.append)

        for index in range(5):
            buffer.enqueue("omni_agent.response", f"chunk-{index}", {"event": "stream_chunk", "sequence": index})

        self.assertEqual(16, buffer._timer.interval())
        buffer._flush_tick()

        self.assertEqual(1, len(flushed))
        self.assertEqual([f"chunk-{index}" for index in range(5)], [item["text"] for item in flushed[0]])
        self.assertEqual([1, 2, 3, 4, 5], [item["sequence"] for item in flushed[0]])
        buffer._timer.stop()


if __name__ == "__main__":
    unittest.main()
