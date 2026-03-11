from __future__ import annotations

import hashlib
import logging
import os
import queue
import threading
from pathlib import Path
from typing import Any, Iterable, List, Optional

from core.jarvis.os_bridge.affinity_manager import affinity
from core.jarvis.umb.digestor import Digestor

try:
    from llama_cpp import Llama  # type: ignore
except Exception:
    Llama = None  # type: ignore

logger = logging.getLogger("Embedding_Router")

_MODEL_CANDIDATES = (
    "C:/Jarvis/models/embeddings/nomic-embed-text-v1.5.gguf",
    "C:/Jarvis/models/embeddings/nomic-embed-text.gguf",
    "C:/Jarvis/models/llm/nomic-embed-text.gguf",
)


class EmbeddingRouter:
    def __init__(
        self,
        model_path: str | None = None,
        *,
        n_ctx: int = 8192,
        n_gpu_layers: int = 0,
        vector_engine: Any | None = None,
        digestor: Digestor | None = None,
    ) -> None:
        self.model_path = self._resolve_model_path(model_path)
        self.n_ctx = int(n_ctx)
        self.n_gpu_layers = int(n_gpu_layers)
        self.vector_engine = vector_engine
        self.digestor = digestor or Digestor()

        self._model: Any | None = None
        self._model_lock = threading.RLock()
        self._lane_warning_emitted = False
        self._queue: "queue.Queue[Any]" = queue.Queue()
        self._active = True
        self._worker = threading.Thread(
            target=self._worker_loop,
            daemon=True,
            name="Embedding_Router_CCD1",
        )
        self._worker.start()

    def bind_vector_engine(self, vector_engine: Any) -> None:
        self.vector_engine = vector_engine

    def _ensure_model_loaded(self) -> Any:
        with self._model_lock:
            if self._model is not None:
                return self._model

            if Llama is None:
                raise RuntimeError("llama_cpp is unavailable for embedding router startup.")

            model_path = Path(self.model_path)
            if not model_path.exists():
                raise FileNotFoundError(f"Embedding model not found: {model_path}")

            self._model = Llama(
                model_path=str(model_path),
                embedding=True,
                n_ctx=self.n_ctx,
                n_gpu_layers=self.n_gpu_layers,
                n_threads=16,
                verbose=False,
            )
            return self._model

    def tokenize(self, text: str) -> List[int]:
        model = self._ensure_model_loaded()
        payload = str(text or "").encode("utf-8")
        with self._model_lock:
            try:
                tokens = model.tokenize(payload, add_bos=False)
            except TypeError:
                tokens = model.tokenize(payload)
        return [int(token) for token in tokens]

    def detokenize(self, tokens: Iterable[int]) -> str:
        model = self._ensure_model_loaded()
        with self._model_lock:
            payload = model.detokenize(list(int(token) for token in tokens))
        if isinstance(payload, bytes):
            return payload.decode("utf-8", errors="ignore")
        return str(payload)

    def embed_text(self, text: str) -> List[float]:
        content = str(text or "").strip()
        if not content:
            return []

        model = self._ensure_model_loaded()
        with self._model_lock:
            payload = model.create_embedding(content)

        vector = self._extract_embedding(payload)
        if not vector:
            raise RuntimeError("Embedding router returned an empty embedding vector.")
        return vector

    def embed_chunks(self, chunks: Iterable[str]) -> List[List[float]]:
        embeddings: List[List[float]] = []
        for chunk in chunks:
            content = str(chunk or "").strip()
            if not content:
                continue
            embeddings.append(self.embed_text(content))
        return embeddings

    def process_text_file(self, path: str) -> bool:
        if not self._active:
            return False
        self._queue.put(("file", str(path)))
        return True

    def process_text(self, text: str, source_meta: Optional[dict[str, Any]] = None) -> bool:
        if not self._active:
            return False
        self._queue.put(("text", str(text or ""), dict(source_meta or {})))
        return True

    def delete_source(self, path: str) -> bool:
        if not self._active:
            return False
        self._queue.put(("delete", str(path)))
        return True

    def shutdown(self) -> None:
        if not self._active:
            return
        self._active = False
        self._queue.put(None)
        if self._worker.is_alive():
            self._worker.join(timeout=2.0)
        with self._model_lock:
            close = getattr(self._model, "close", None)
            if callable(close):
                try:
                    close()
                except Exception:
                    pass
            self._model = None

    def _ensure_ccd1_lane(self, operation: str) -> bool:
        lane_ok = bool(affinity.pin_current_thread_to_ccd1_background())
        if lane_ok:
            return True
        if not self._lane_warning_emitted:
            logger.warning("Embedding router %s is running without confirmed CCD1 background affinity.", operation)
            self._lane_warning_emitted = True
        return False

    def _worker_loop(self) -> None:
        self._ensure_ccd1_lane("worker_loop")
        while self._active:
            try:
                item = self._queue.get(timeout=0.25)
            except queue.Empty:
                continue

            if item is None:
                self._queue.task_done()
                break

            try:
                kind = item[0]
                if kind == "file":
                    self._process_text_file_impl(item[1])
                elif kind == "text":
                    self._process_text_impl(item[1], item[2])
                elif kind == "delete":
                    self._delete_source_impl(item[1])
            except Exception as exc:
                logger.warning("Embedding router worker fault: %s", exc)
            finally:
                self._queue.task_done()

    def _process_text_file_impl(self, path: str) -> Any:
        self._ensure_ccd1_lane("process_text_file")
        target = Path(path)
        if not target.exists():
            return None
        if self.vector_engine is None:
            logger.warning("Embedding router has no bound vector engine; dropping %s", target)
            return None

        chunks = self.digestor.digest_file(target, tokenizer=self)
        if not chunks:
            return None

        embeddings = self.embed_chunks(chunk["text"] for chunk in chunks)
        normalized_chunks: List[dict[str, Any]] = []
        for chunk, embedding in zip(chunks, embeddings):
            normalized = dict(chunk)
            normalized["embedding"] = embedding
            normalized["entity_name"] = target.stem or "Lore Node"
            normalized_chunks.append(normalized)

        source_hash = self._hash_file(target)
        modified_at = float(target.stat().st_mtime)
        return self.vector_engine.upsert_source_chunks(str(target), source_hash, modified_at, normalized_chunks)

    def _process_text_impl(self, text: str, source_meta: dict[str, Any]) -> Any:
        self._ensure_ccd1_lane("process_text")
        if self.vector_engine is None:
            logger.warning("Embedding router has no bound vector engine; dropping inline text ingest.")
            return None

        chunks = self.digestor.chunk_text(str(text or ""), tokenizer=self)
        if not chunks:
            return None

        embeddings = self.embed_chunks(chunk["text"] for chunk in chunks)
        normalized_chunks: List[dict[str, Any]] = []
        entity_name = str(source_meta.get("entity_name") or source_meta.get("title") or "Lore Node").strip() or "Lore Node"
        for chunk, embedding in zip(chunks, embeddings):
            normalized = dict(chunk)
            normalized["embedding"] = embedding
            normalized["entity_name"] = entity_name
            normalized_chunks.append(normalized)

        source_path = str(source_meta.get("source_path") or f"inline://{hashlib.sha256(str(text or '').encode('utf-8')).hexdigest()}")
        source_hash = hashlib.sha256(str(text or "").encode("utf-8")).hexdigest()
        modified_at = float(source_meta.get("modified_at") or 0.0)
        return self.vector_engine.upsert_source_chunks(source_path, source_hash, modified_at, normalized_chunks)

    def _delete_source_impl(self, path: str) -> Any:
        if self.vector_engine is None:
            return None
        return self.vector_engine.delete_source(path)

    @staticmethod
    def _resolve_model_path(model_path: str | None) -> str:
        requested = str(model_path or os.getenv("JARVIS_EMBED_MODEL_PATH") or "").strip()
        if requested:
            return requested
        for candidate in _MODEL_CANDIDATES:
            if Path(candidate).exists():
                return candidate
        return _MODEL_CANDIDATES[0]

    @staticmethod
    def _hash_file(path: Path) -> str:
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            while True:
                chunk = handle.read(1024 * 1024)
                if not chunk:
                    break
                digest.update(chunk)
        return digest.hexdigest()

    @staticmethod
    def _extract_embedding(payload: Any) -> List[float]:
        if isinstance(payload, dict):
            data = payload.get("data")
            if isinstance(data, list) and data:
                candidate = data[0].get("embedding") if isinstance(data[0], dict) else data[0]
            else:
                candidate = payload.get("embedding")
        else:
            candidate = payload

        if isinstance(candidate, dict):
            candidate = candidate.get("embedding")

        if isinstance(candidate, list):
            return [float(value) for value in candidate]
        return []


__all__ = ["EmbeddingRouter"]
