from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from core.jarvis.umb.umb_daemon import UMB_Daemon


class FakeEar:
    def __init__(self, **kwargs):
        self.kwargs = dict(kwargs)
        self.started = 0
        self.stopped = 0
        self.joined = 0
        self._alive = False

    def start(self) -> None:
        self.started += 1
        self._alive = True

    def stop(self) -> None:
        self.stopped += 1
        self._alive = False

    def join(self, timeout=None) -> None:
        self.joined += 1

    def is_alive(self) -> bool:
        return self._alive


class UMBSensoryBootTests(unittest.TestCase):
    def test_ensure_sensory_services_starts_once_and_shuts_down_cleanly(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            db_path = str(Path(tmp_dir) / "jarvis_core.db")
            daemon = UMB_Daemon(db_path=db_path)
            try:
                self.assertFalse(daemon._sensory_services_started)
                with mock.patch("core.jarvis.sensory.audio_listener.JarvisEar", FakeEar):
                    daemon.ensure_sensory_services_started(sample_rate=16000)
                    daemon.ensure_sensory_services_started(sample_rate=16000)

                self.assertTrue(daemon._sensory_services_started)
                self.assertEqual(1, daemon._sensory_boot_generation)
                self.assertIsInstance(daemon.jarvis_ear, FakeEar)
                self.assertEqual(1, daemon.jarvis_ear.started)

                ear = daemon.jarvis_ear
                daemon.shutdown_sensory_services()
                self.assertEqual(1, ear.stopped)
                self.assertEqual(1, ear.joined)
                self.assertFalse(daemon._sensory_services_started)
            finally:
                daemon.shutdown()


if __name__ == "__main__":
    unittest.main()
