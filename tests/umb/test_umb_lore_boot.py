from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from core.jarvis.umb.umb_daemon import UMB_Daemon


class FakeDigestor:
    pass


class FakeEmbeddingRouter:
    def __init__(self, **kwargs):
        self.kwargs = dict(kwargs)
        self.shutdown_called = 0

    def shutdown(self) -> None:
        self.shutdown_called += 1


class FakeWatcher:
    def __init__(self, **kwargs):
        self.kwargs = dict(kwargs)
        self.started = 0
        self.stopped = 0

    def start(self) -> None:
        self.started += 1

    def stop(self) -> None:
        self.stopped += 1


class FakeVectorEngine:
    def __init__(self) -> None:
        self.bound_router = None
        self.shutdown_called = 0

    def bind_embedding_router(self, router) -> None:
        self.bound_router = router

    def shutdown(self) -> None:
        self.shutdown_called += 1


class UMBLoreBootTests(unittest.TestCase):
    def test_ensure_lore_services_lazy_boots_once_and_shutdowns_cleanly(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            db_path = str(Path(tmp_dir) / "jarvis_core.db")
            daemon = UMB_Daemon(db_path=db_path)
            fake_vector_engine = FakeVectorEngine()
            try:
                self.assertFalse(daemon._lore_services_started)
                self.assertIsNone(daemon.digestor)
                self.assertIsNone(daemon.embedding_router)
                self.assertIsNone(daemon.lore_watcher)

                with mock.patch("core.jarvis.umb.digestor.Digestor", FakeDigestor), mock.patch("core.jarvis.umb.embedding_router.EmbeddingRouter", FakeEmbeddingRouter), mock.patch("core.jarvis.umb.lore_watcher.LoreWatcher", FakeWatcher), mock.patch("core.jarvis.umb.vector_engine.vector_engine", fake_vector_engine):
                    daemon.ensure_lore_services_started(workspace_root="C:/Jarvis/workspace")
                    daemon.ensure_lore_services_started(workspace_root="C:/Jarvis/workspace")

                self.assertTrue(daemon._lore_services_started)
                self.assertEqual(1, daemon._lore_boot_generation)
                self.assertIsInstance(daemon.digestor, FakeDigestor)
                self.assertIsInstance(daemon.embedding_router, FakeEmbeddingRouter)
                self.assertIsInstance(daemon.lore_watcher, FakeWatcher)
                self.assertEqual(1, daemon.lore_watcher.started)
                self.assertIs(fake_vector_engine.bound_router, daemon.embedding_router)
                self.assertEqual(1, int(daemon.execute_read("PRAGMA foreign_keys;")[0][0]))

                watcher = daemon.lore_watcher
                router = daemon.embedding_router
                daemon.shutdown_lore_services()
                self.assertEqual(1, watcher.stopped)
                self.assertEqual(1, router.shutdown_called)
                self.assertEqual(1, fake_vector_engine.shutdown_called)
                self.assertFalse(daemon._lore_services_started)
            finally:
                daemon.shutdown()


if __name__ == "__main__":
    unittest.main()
