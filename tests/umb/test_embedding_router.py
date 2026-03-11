from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from core.jarvis.umb.embedding_router import EmbeddingRouter


class FakeLlama:
    instances: list["FakeLlama"] = []

    def __init__(self, **kwargs):
        self.kwargs = dict(kwargs)
        self.closed = False
        self.__class__.instances.append(self)

    def tokenize(self, payload, add_bos=False):
        text = payload.decode("utf-8") if isinstance(payload, bytes) else str(payload)
        return [ord(char) for char in text]

    def detokenize(self, tokens):
        return "".join(chr(int(token)) for token in tokens)

    def create_embedding(self, text):
        return {"data": [{"embedding": [1.0, float(len(str(text))), 3.0]}]}

    def close(self):
        self.closed = True

    @classmethod
    def reset(cls) -> None:
        cls.instances = []


class EmbeddingRouterTests(unittest.TestCase):
    def setUp(self) -> None:
        FakeLlama.reset()

    def test_embedding_router_initializes_llama_in_cpu_only_mode(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            model_path = Path(tmp_dir) / "nomic.gguf"
            model_path.write_bytes(b"gguf")

            with mock.patch("core.jarvis.umb.embedding_router.Llama", FakeLlama):
                router = EmbeddingRouter(model_path=str(model_path), vector_engine=mock.Mock())
                embedding = router.embed_text("hello")
                router.shutdown()

        self.assertEqual([1.0, 5.0, 3.0], embedding)
        kwargs = FakeLlama.instances[-1].kwargs
        self.assertTrue(kwargs["embedding"])
        self.assertEqual(0, kwargs["n_gpu_layers"])
        self.assertEqual(8192, kwargs["n_ctx"])
        self.assertEqual(str(model_path), kwargs["model_path"])
        self.assertTrue(FakeLlama.instances[-1].closed)


if __name__ == "__main__":
    unittest.main()
