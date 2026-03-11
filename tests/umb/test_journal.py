from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from core.jarvis.umb.journal import MemoryBusJournal
from core.jarvis.umb.replay import replay_events
from core.jarvis.umb.umb_daemon import UMB_Daemon


class MemoryBusJournalTests(unittest.TestCase):
    def test_append_and_replay_respects_stream_filter(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            journal = MemoryBusJournal(str(Path(tmp_dir) / "journal.db"))
            try:
                first_id = journal.append("os", "os.foreground.changed", "100", {"exe_name": "blender.exe"})
                second_id = journal.append("glm", "glm.lease.granted", "flux", {"module_id": "flux"})

                rows = journal.read_since(0, stream="glm")
                replayed = replay_events(rows)
            finally:
                journal.close()

        self.assertGreater(second_id, first_id)
        self.assertEqual(1, len(replayed))
        self.assertEqual("glm", replayed[0]["stream"])
        self.assertEqual("glm.lease.granted", replayed[0]["event_type"])
        self.assertEqual("flux", replayed[0]["payload"]["module_id"])

    def test_append_notifies_live_subscribers(self) -> None:
        captured: list[dict[str, object]] = []
        with tempfile.TemporaryDirectory() as tmp_dir:
            journal = MemoryBusJournal(str(Path(tmp_dir) / "journal.db"))
            try:
                subscriber = journal.subscribe(lambda event: captured.append(event))
                journal.append("pipeline", "pipeline.execution.updated", "exec-1", {"execution_id": "exec-1", "status": "queued"})
                journal.unsubscribe(subscriber)
            finally:
                journal.close()

        self.assertEqual(1, len(captured))
        self.assertEqual("pipeline.execution.updated", captured[0]["event_type"])
        self.assertEqual("exec-1", captured[0]["aggregate_id"])

    def test_umb_daemon_routes_glm_events_to_journal_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            daemon = UMB_Daemon(str(Path(tmp_dir) / "umb.db"))
            try:
                daemon.log_event("glm.lease.requested", {"module_id": "elysium_core", "requested_vram_mb": 6144})
                daemon.flush_async_writes()

                journal_rows = daemon.read_journal()
                system_rows = daemon.execute_read("SELECT event_type FROM system_events")
            finally:
                daemon.shutdown()

        self.assertEqual("glm.lease.requested", journal_rows[-1]["event_type"])
        self.assertEqual([], system_rows)


if __name__ == "__main__":
    unittest.main()
