from __future__ import annotations

import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

from core.jarvis.umb.umb_daemon import UMB_Daemon
import core.jarvis.umb.vector_engine as vector_engine_module


class FakeEmbedder:
    def embed_text(self, text: str):
        size = float(len(str(text or "")) or 1)
        return [size, 1.0, 0.5]


class FakeIndexFlatIP:
    def __init__(self, dim: int):
        self.dim = int(dim)


class FakeIndexIDMap:
    instances: list["FakeIndexIDMap"] = []

    def __init__(self, base_index):
        self.base_index = base_index
        self.added: list[list[int]] = []
        self.removed: list[list[int]] = []
        self.__class__.instances.append(self)

    def add_with_ids(self, _matrix, ids):
        self.added.append([int(value) for value in ids.tolist()])

    def remove_ids(self, ids):
        self.removed.append([int(value) for value in ids.tolist()])
        return len(ids)

    def search(self, _query, top_k):
        return np.zeros((1, top_k), dtype=np.float32), -np.ones((1, top_k), dtype=np.int64)


class FakeFaissModule:
    IndexFlatIP = FakeIndexFlatIP
    IndexIDMap = FakeIndexIDMap


class VectorEngineLifecycleTests(unittest.TestCase):
    def test_vector_engine_manages_source_upserts_and_deletes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            db_path = str(Path(tmp_dir) / "jarvis_core.db")
            test_umb = UMB_Daemon(db_path=db_path)
            try:
                with mock.patch.object(vector_engine_module, "umb", test_umb), mock.patch.object(vector_engine_module, "faiss", FakeFaissModule()):
                    engine = vector_engine_module.VectorEngine()
                    engine.bind_embedding_router(FakeEmbedder())

                    indexed = engine.index_lore("alpha lore", {"entity_name": "Alpha"})
                    self.assertIsNotNone(indexed)
                    search_hits = engine.search_lore("alpha", k=1)
                    self.assertEqual("Alpha", search_hits[0]["entity_name"])

                    upserted = engine.upsert_source_chunks(
                        "C:/Jarvis/workspace/demo.md",
                        "hash-1",
                        1.0,
                        [
                            {"text": "chunk-one", "embedding": [1.0, 0.0, 0.0], "chunk_index": 0, "token_count": 9, "content_sha256": "a" * 64, "entity_name": "Demo"},
                            {"text": "chunk-two", "embedding": [0.0, 1.0, 0.0], "chunk_index": 1, "token_count": 9, "content_sha256": "b" * 64, "entity_name": "Demo"},
                        ],
                    )
                    self.assertEqual(2, upserted["chunks_indexed"])
                    self.assertEqual(3, engine.index_size)

                    updated = engine.upsert_source_chunks(
                        "C:/Jarvis/workspace/demo.md",
                        "hash-2",
                        2.0,
                        [{"text": "chunk-three", "embedding": [0.0, 0.0, 1.0], "chunk_index": 0, "token_count": 11, "content_sha256": "c" * 64, "entity_name": "Demo"}],
                    )
                    self.assertEqual(1, updated["chunks_indexed"])
                    self.assertEqual(2, engine.index_size)
                    self.assertTrue(any(upserted["faiss_ids"] == removed for instance in FakeIndexIDMap.instances for removed in instance.removed))

                    deleted = engine.delete_source("C:/Jarvis/workspace/demo.md")
                    self.assertGreaterEqual(deleted["removed"], 1)
                    self.assertEqual(1, engine.index_size)
                    rows = test_umb.execute_read("SELECT COUNT(1) AS total FROM genesis_lore WHERE source_path = ?", ("C:/Jarvis/workspace/demo.md",))
                    self.assertEqual(0, int(rows[0]["total"]))

                    engine.shutdown()
            finally:
                test_umb.shutdown()

    def test_search_and_upsert_can_contend_through_worker_queue_without_faults(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            db_path = str(Path(tmp_dir) / "jarvis_core.db")
            test_umb = UMB_Daemon(db_path=db_path)
            try:
                with mock.patch.object(vector_engine_module, "umb", test_umb), mock.patch.object(vector_engine_module, "faiss", FakeFaissModule()):
                    engine = vector_engine_module.VectorEngine()
                    engine.bind_embedding_router(FakeEmbedder())
                    engine.index_lore("alpha lore", {"entity_name": "Alpha"})

                    results = []
                    faults: list[Exception] = []

                    def run_search() -> None:
                        try:
                            results.append(("search", engine.search_lore("alpha", k=1)))
                        except Exception as exc:
                            faults.append(exc)

                    def run_upsert() -> None:
                        try:
                            results.append(
                                (
                                    "upsert",
                                    engine.upsert_source_chunks(
                                        "C:/Jarvis/workspace/race.md",
                                        "hash-race",
                                        3.0,
                                        [{"text": "race chunk", "embedding": [1.0, 0.0, 0.0], "chunk_index": 0, "token_count": 7, "content_sha256": "d" * 64, "entity_name": "Race"}],
                                    ),
                                )
                            )
                        except Exception as exc:
                            faults.append(exc)

                    search_thread = threading.Thread(target=run_search, daemon=True)
                    upsert_thread = threading.Thread(target=run_upsert, daemon=True)
                    search_thread.start()
                    upsert_thread.start()
                    search_thread.join(timeout=2.0)
                    upsert_thread.join(timeout=2.0)

                    self.assertEqual([], faults)
                    self.assertEqual(2, len(results))
                    self.assertTrue(any(kind == "search" for kind, _ in results))
                    self.assertTrue(any(kind == "upsert" for kind, _ in results))
                    self.assertGreaterEqual(engine.index_size, 2)
                    engine.shutdown()
            finally:
                test_umb.shutdown()


if __name__ == "__main__":
    unittest.main()
