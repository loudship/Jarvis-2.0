from __future__ import annotations

import hashlib
import json
import logging
import math
import queue
import re
import struct
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import requests

from core.jarvis.os_bridge.affinity_manager import affinity
from core.jarvis.umb.umb_daemon import umb

try:
    import numpy as np  # type: ignore
except Exception:
    np = None  # type: ignore

try:
    import faiss  # type: ignore
except Exception:
    faiss = None  # type: ignore

logger = logging.getLogger("Vector_Engine")
_WORD_PATTERN = re.compile(r"[A-Za-z0-9_]{3,}")
_CPU_SUMMARY_MODEL_CANDIDATES = ("qwen2.5:7b", "qwen2.5-coder:7b", "llama3.1:8b", "gemma2:9b")


def _to_float_list(values: Sequence[float]) -> List[float]:
    return [float(v) for v in values]


def _parse_embedding(raw: Any) -> Optional[List[float]]:
    if raw is None:
        return None
    if isinstance(raw, (list, tuple)):
        try:
            data = _to_float_list(raw)
            return data if data else None
        except Exception:
            return None
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, list):
                data = _to_float_list(parsed)
                return data if data else None
        except Exception:
            return None
    if isinstance(raw, (bytes, bytearray, memoryview)):
        payload = bytes(raw)
        if not payload:
            return None
        try:
            decoded = payload.decode("utf-8")
            parsed = json.loads(decoded)
            if isinstance(parsed, list):
                data = _to_float_list(parsed)
                return data if data else None
        except Exception:
            pass
        if len(payload) % 4 == 0:
            if np is not None:
                try:
                    arr = np.frombuffer(payload, dtype=np.float32)
                    data = arr.astype(float).tolist()
                    return data if data else None
                except Exception:
                    pass
            try:
                count = len(payload) // 4
                unpacked = struct.unpack(f"<{count}f", payload)
                data = _to_float_list(unpacked)
                return data if data else None
            except Exception:
                pass
    return None


def _serialize_embedding(vector: Sequence[float]) -> bytes:
    return json.dumps([float(value) for value in vector]).encode("utf-8")


class VectorEngine:
    def __init__(self):
        self._records: List[Dict[str, Any]] = []
        self._records_by_id: Dict[int, int] = {}
        self._records_by_faiss_id: Dict[int, int] = {}
        self._index_dim = 0
        self._matrix = None
        self._faiss_index = None
        self._faiss_id_cursor = 0
        self._engine_kind = "numpy" if np is not None else "python"
        self._faiss_lock = threading.Lock()
        self._query_embedding_cache: Dict[str, Tuple[float, List[float]]] = {}
        self._query_embedding_ttl_sec = 600.0
        self._query_cache_max_items = 256
        self._resolved_summary_model = ""
        self._worker_lane_ok = False
        self._embedding_router = None
        self._active = True
        self._queue: "queue.Queue[Any]" = queue.Queue()
        self._worker = threading.Thread(target=self._worker_loop, daemon=True, name="Vector_Engine_CCD1")
        self._worker.start()
        try:
            self._run_sync(self._bootstrap_index, timeout=20.0)
        except Exception as exc:
            logger.warning("VectorEngine bootstrap degraded: %s", exc)

    def bind_embedding_router(self, embedding_router: Any) -> None:
        self._embedding_router = embedding_router

    def _get_embedding_router(self):
        if self._embedding_router is not None:
            return self._embedding_router
        router = getattr(umb, "embedding_router", None)
        if router is not None:
            self._embedding_router = router
        return self._embedding_router

    def _on_worker_thread(self) -> bool:
        return bool(self._worker and self._worker.ident == threading.get_ident())

    def index_lore(self, text: str, metadata: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
        content = str(text or "")
        meta = dict(metadata or {})
        if self._on_worker_thread():
            return self._index_lore_impl(content, meta)
        return self._run_sync(self._index_lore_impl, content, meta, timeout=40.0)

    def search_lore(self, query: str, k: int = 5) -> List[Dict[str, Any]]:
        top_k = max(1, min(int(k or 5), 20))
        if self._on_worker_thread():
            return self._search_lore_impl(str(query or ""), top_k)
        return self._run_sync(self._search_lore_impl, str(query or ""), top_k, timeout=20.0)

    def semantic_fold_lore(self, episodic_lore: Sequence[Dict[str, Any]]) -> int:
        nodes = list(episodic_lore)
        if self._on_worker_thread():
            return self._semantic_fold_lore_impl(nodes)
        return self._run_sync(self._semantic_fold_lore_impl, nodes, timeout=120.0)

    def fold_context(self, manuscript_text: str = "", metadata: Optional[Dict[str, Any]] = None, **kwargs) -> Dict[str, Any]:
        source_text = str(manuscript_text or kwargs.get("manuscript_chunk", "") or "")
        meta = dict(metadata or {})
        if self._on_worker_thread():
            return self._fold_context_impl(source_text, meta)
        return self._run_sync(self._fold_context_impl, source_text, meta, timeout=180.0)

    def upsert_source_chunks(self, source_path: str, source_hash: str, modified_at: float, chunks: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
        if self._on_worker_thread():
            return self._upsert_source_chunks_impl(str(source_path or ""), str(source_hash or ""), float(modified_at or 0.0), list(chunks))
        return self._run_sync(self._upsert_source_chunks_impl, str(source_path or ""), str(source_hash or ""), float(modified_at or 0.0), list(chunks), timeout=120.0)

    def delete_source(self, source_path: str) -> Dict[str, Any]:
        if self._on_worker_thread():
            return self._delete_source_impl(str(source_path or ""))
        return self._run_sync(self._delete_source_impl, str(source_path or ""), timeout=40.0)

    def shutdown(self):
        if not self._active:
            return
        self._active = False
        self._queue.put(None)
        if self._worker.is_alive():
            self._worker.join(timeout=1.5)

    @property
    def engine_kind(self) -> str:
        return self._engine_kind

    @property
    def index_size(self) -> int:
        return len(self._records)

    def _run_sync(self, fn, *args, timeout: float = 30.0):
        if not self._active:
            raise RuntimeError("VectorEngine is not active.")
        response_queue: "queue.Queue[Any]" = queue.Queue(maxsize=1)
        self._queue.put((fn, args, response_queue))
        try:
            ok, payload = response_queue.get(timeout=timeout)
        except queue.Empty as exc:
            raise TimeoutError(f"VectorEngine request timed out after {timeout:.1f}s") from exc
        if ok:
            return payload
        if isinstance(payload, Exception):
            raise payload
        raise RuntimeError(str(payload))

    def _ensure_worker_lane(self) -> bool:
        if self._on_worker_thread() and self._worker_lane_ok:
            return True
        lane_ok = bool(affinity.pin_current_thread_to_ccd1_background())
        if lane_ok:
            self._worker_lane_ok = True
            return True
        if self._on_worker_thread() and self._worker_lane_ok:
            return True
        logger.warning("VectorEngine worker could not confirm CCD1 background affinity.")
        return False

    def _worker_loop(self):
        lane_ok = bool(affinity.pin_current_thread_to_ccd1_background())
        self._worker_lane_ok = lane_ok
        logger.info("VectorEngine worker online. CCD1 lane pin=%s", lane_ok)
        while self._active:
            try:
                item = self._queue.get(timeout=0.25)
            except queue.Empty:
                continue
            if item is None:
                self._queue.task_done()
                break
            fn, args, response_queue = item
            try:
                result = fn(*args)
                response_queue.put((True, result))
            except Exception as exc:
                logger.warning("VectorEngine worker fault: %s", exc)
                response_queue.put((False, exc))
            finally:
                self._queue.task_done()

    def _bootstrap_index(self):
        rows = umb.execute_read(
            """
            SELECT id, entity_name, content, embedding, faiss_id, source_path, chunk_index
            FROM genesis_lore
            WHERE embedding IS NOT NULL
            ORDER BY id ASC
            """
        )
        self._records = []
        self._faiss_id_cursor = 0
        for row in rows:
            record = self._row_to_record(row)
            if record is None:
                continue
            self._records.append(record)
            self._faiss_id_cursor = max(self._faiss_id_cursor, int(record["faiss_id"]))
        self._rebuild_index_locked()
        logger.info("VectorEngine bootstrap complete. Loaded %s lore vectors (engine=%s).", len(self._records), self._engine_kind)

    def _row_to_record(self, row: Any) -> Optional[Dict[str, Any]]:
        vector = _parse_embedding(row["embedding"])
        if not vector:
            return None
        lore_id = int(row["id"])
        faiss_id = int((row["faiss_id"] if "faiss_id" in row.keys() else None) or lore_id)
        return {
            "id": lore_id,
            "faiss_id": faiss_id,
            "entity_name": str(row["entity_name"] or "Lore Node"),
            "content": str(row["content"] or ""),
            "vector": vector,
            "metadata": {
                "source_path": str(row["source_path"] or "") if "source_path" in row.keys() else "",
                "chunk_index": int(row["chunk_index"] or 0) if "chunk_index" in row.keys() and row["chunk_index"] is not None else 0,
            },
        }

    def _reindex_maps_locked(self) -> None:
        self._records_by_id = {}
        self._records_by_faiss_id = {}
        for index, record in enumerate(self._records):
            self._records_by_id[int(record["id"])] = index
            self._records_by_faiss_id[int(record["faiss_id"])] = index

    def _rebuild_index_locked(self) -> None:
        self._matrix = None
        self._faiss_index = None
        self._index_dim = 0
        if not self._records:
            self._reindex_maps_locked()
            self._engine_kind = "numpy" if np is not None else "python"
            return
        dims: Dict[int, int] = {}
        for record in self._records:
            dim = len(record["vector"])
            dims[dim] = dims.get(dim, 0) + 1
        dominant_dim = max(dims, key=lambda value: dims[value])
        self._records = [record for record in self._records if len(record["vector"]) == dominant_dim]
        self._reindex_maps_locked()
        self._index_dim = dominant_dim
        self._faiss_id_cursor = max(int(record["faiss_id"]) for record in self._records)
        if np is not None:
            raw = np.asarray([record["vector"] for record in self._records], dtype=np.float32)
            norms = np.linalg.norm(raw, axis=1, keepdims=True)
            norms[norms == 0] = 1.0
            self._matrix = raw / norms
            if faiss is not None:
                try:
                    ids = np.asarray([int(record["faiss_id"]) for record in self._records], dtype=np.int64)
                    index = faiss.IndexIDMap(faiss.IndexFlatIP(self._index_dim))
                    with self._faiss_lock:
                        index.add_with_ids(self._matrix, ids)
                    self._faiss_index = index
                    self._engine_kind = "faiss"
                    return
                except Exception as exc:
                    logger.debug("FAISS unavailable, falling back to NumPy: %s", exc)
            self._engine_kind = "numpy"
            return
        self._engine_kind = "python"

    def _remove_faiss_ids_locked(self, faiss_ids: Sequence[int]) -> int:
        ids = sorted({int(value) for value in faiss_ids if int(value) > 0})
        if not ids:
            return 0
        if self._faiss_index is not None and faiss is not None and np is not None:
            try:
                remove_ids = np.asarray(ids, dtype=np.int64)
                with self._faiss_lock:
                    self._faiss_index.remove_ids(remove_ids)
            except Exception as exc:
                logger.debug("FAISS remove_ids fault: %s", exc)
        id_set = set(ids)
        self._records = [record for record in self._records if int(record.get("faiss_id", 0)) not in id_set]
        self._rebuild_index_locked()
        return len(ids)
    def _remove_records_for_source_locked(self, source_path: str) -> None:
        source = str(source_path or "")
        self._records = [record for record in self._records if str(record.get("metadata", {}).get("source_path") or "") != source]
        self._rebuild_index_locked()

    def _refresh_single_record_locked(self, lore_id: int) -> None:
        target_id = int(lore_id)
        self._records = [record for record in self._records if int(record["id"]) != target_id]
        rows = umb.execute_read(
            """
            SELECT id, entity_name, content, embedding, faiss_id, source_path, chunk_index
            FROM genesis_lore
            WHERE id = ? AND embedding IS NOT NULL
            LIMIT 1
            """,
            (target_id,),
        )
        if rows:
            record = self._row_to_record(rows[0])
            if record is not None:
                self._records.append(record)
        self._rebuild_index_locked()

    def _refresh_source_records_locked(self, source_path: str) -> None:
        source = str(source_path or "")
        self._records = [record for record in self._records if str(record.get("metadata", {}).get("source_path") or "") != source]
        rows = umb.execute_read(
            """
            SELECT id, entity_name, content, embedding, faiss_id, source_path, chunk_index
            FROM genesis_lore
            WHERE source_path = ? AND embedding IS NOT NULL
            ORDER BY chunk_index ASC, id ASC
            """,
            (source,),
        )
        for row in rows:
            record = self._row_to_record(row)
            if record is not None:
                self._records.append(record)
        self._rebuild_index_locked()

    def _next_faiss_ids(self, count: int) -> List[int]:
        ids: List[int] = []
        for _ in range(max(0, int(count))):
            self._faiss_id_cursor += 1
            ids.append(int(self._faiss_id_cursor))
        return ids

    def _flush_async_queue(self) -> None:
        flush = getattr(umb, "flush_async_writes", None)
        if callable(flush):
            flush()
            return
        queue_obj = getattr(umb, "write_queue", None)
        if queue_obj is not None:
            queue_obj.join()

    def _embed_text(self, text: str) -> Optional[List[float]]:
        router = self._get_embedding_router()
        if router is None:
            logger.warning("VectorEngine has no embedding router bound.")
            return None
        try:
            vector = router.embed_text(text)
            return [float(value) for value in vector] if vector else None
        except Exception as exc:
            logger.debug("VectorEngine embedding request failed: %s", exc)
            return None

    def _embed_query_cached(self, query: str) -> Optional[List[float]]:
        key = str(query or "").strip().lower()
        if not key:
            return None
        now = time.time()
        cached = self._query_embedding_cache.get(key)
        if cached is not None:
            cached_ts, cached_vec = cached
            if (now - float(cached_ts)) <= self._query_embedding_ttl_sec:
                return list(cached_vec)
        vector = self._embed_text(query)
        if not vector:
            return None
        if len(self._query_embedding_cache) >= self._query_cache_max_items:
            oldest_key = min(self._query_embedding_cache.items(), key=lambda item: float(item[1][0]))[0]
            self._query_embedding_cache.pop(oldest_key, None)
        self._query_embedding_cache[key] = (now, list(vector))
        return vector

    def _index_lore_impl(self, text: str, metadata: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        content = str(text or "").strip()
        if not content:
            return None
        vector = self._embed_text(content)
        if not vector:
            return None
        entity_name = str(metadata.get("entity_name") or metadata.get("label") or metadata.get("title") or "Lore Node").strip()[:160] or "Lore Node"
        lore_id_raw = metadata.get("lore_id", metadata.get("id"))
        lore_id = int(lore_id_raw) if lore_id_raw not in (None, "") else None
        payload = _serialize_embedding(vector)
        now = float(time.time())
        content_hash = hashlib.sha256(content.encode("utf-8")).hexdigest()
        if lore_id is not None:
            existing = umb.execute_read("SELECT faiss_id FROM genesis_lore WHERE id = ? LIMIT 1", (lore_id,))
            if not existing:
                lore_id = None
            else:
                faiss_id = int(existing[0]["faiss_id"] or self._next_faiss_ids(1)[0])
                umb.commit_async(
                    """
                    UPDATE genesis_lore
                    SET entity_name = ?, content = ?, embedding = ?, faiss_id = ?, token_count = ?, content_sha256 = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (entity_name, content, payload, faiss_id, len(content.split()), content_hash, now, lore_id),
                )
                self._flush_async_queue()
                self._refresh_single_record_locked(lore_id)
        if lore_id is None:
            faiss_id = self._next_faiss_ids(1)[0]
            umb.commit_async(
                """
                INSERT INTO genesis_lore (
                    entity_name,
                    content,
                    embedding,
                    faiss_id,
                    token_count,
                    content_sha256,
                    created_at,
                    updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (entity_name, content, payload, faiss_id, len(content.split()), content_hash, now, now),
            )
            self._flush_async_queue()
            found = umb.execute_read("SELECT id FROM genesis_lore WHERE faiss_id = ? ORDER BY id DESC LIMIT 1", (faiss_id,))
            lore_id = int(found[0]["id"]) if found else None
            if lore_id is None:
                return None
            self._refresh_single_record_locked(lore_id)
        return {
            "id": int(lore_id),
            "entity_name": entity_name,
            "content": content,
            "vector_dim": len(vector),
            "index_size": len(self._records),
            "engine": self._engine_kind,
        }

    def _upsert_source_chunks_impl(self, source_path: str, source_hash: str, modified_at: float, chunks: List[Dict[str, Any]]) -> Dict[str, Any]:
        source = str(source_path or "").strip()
        if not source:
            raise ValueError("source_path is required for lore ingestion")
        existing_file = umb.execute_read("SELECT source_hash FROM lore_files WHERE path = ? LIMIT 1", (source,))
        if existing_file and str(existing_file[0]["source_hash"] or "") == str(source_hash or "") and chunks:
            return {"source_path": source, "chunks_indexed": 0, "skipped": True, "index_size": len(self._records), "engine": self._engine_kind}
        old_ids_rows = umb.execute_read("SELECT faiss_id FROM genesis_lore WHERE source_path = ? AND faiss_id IS NOT NULL", (source,))
        old_ids = [int(row["faiss_id"]) for row in old_ids_rows if row["faiss_id"] is not None]
        removed = self._remove_faiss_ids_locked(old_ids) if old_ids else 0
        if not old_ids:
            self._remove_records_for_source_locked(source)
        umb.commit_async("DELETE FROM genesis_lore WHERE source_path = ?", (source,))
        umb.commit_async("DELETE FROM lore_files WHERE path = ?", (source,))
        self._flush_async_queue()
        if not chunks:
            return {"source_path": source, "chunks_indexed": 0, "removed": removed, "index_size": len(self._records), "engine": self._engine_kind}
        now = float(time.time())
        try:
            file_size = int(Path(source).stat().st_size)
        except Exception:
            file_size = 0
        umb.commit_async(
            "INSERT INTO lore_files (path, source_hash, modified_at, file_size, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
            (source, source_hash, float(modified_at or 0.0), file_size, now, now),
        )
        faiss_ids = self._next_faiss_ids(len(chunks))
        for chunk, faiss_id in zip(chunks, faiss_ids):
            content = str(chunk.get("text") or "").strip()
            embedding = chunk.get("embedding") or []
            if not content or not embedding:
                continue
            umb.commit_async(
                """
                INSERT INTO genesis_lore (
                    entity_name,
                    content,
                    embedding,
                    source_path,
                    source_hash,
                    source_mtime,
                    chunk_index,
                    token_count,
                    faiss_id,
                    content_sha256,
                    created_at,
                    updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(chunk.get("entity_name") or Path(source).stem or "Lore Node")[:160],
                    content,
                    _serialize_embedding(embedding),
                    source,
                    source_hash,
                    float(modified_at or 0.0),
                    int(chunk.get("chunk_index") or 0),
                    int(chunk.get("token_count") or 0),
                    int(faiss_id),
                    str(chunk.get("content_sha256") or hashlib.sha256(content.encode("utf-8")).hexdigest()),
                    now,
                    now,
                ),
            )
        self._flush_async_queue()
        self._refresh_source_records_locked(source)
        return {"source_path": source, "chunks_indexed": len(chunks), "removed": removed, "index_size": len(self._records), "engine": self._engine_kind, "faiss_ids": faiss_ids}

    def _delete_source_impl(self, source_path: str) -> Dict[str, Any]:
        source = str(source_path or "").strip()
        if not source:
            return {"source_path": source, "removed": 0, "index_size": len(self._records)}
        old_ids_rows = umb.execute_read("SELECT faiss_id FROM genesis_lore WHERE source_path = ? AND faiss_id IS NOT NULL", (source,))
        old_ids = [int(row["faiss_id"]) for row in old_ids_rows if row["faiss_id"] is not None]
        removed = self._remove_faiss_ids_locked(old_ids) if old_ids else 0
        if not old_ids:
            self._remove_records_for_source_locked(source)
        umb.commit_async("DELETE FROM genesis_lore WHERE source_path = ?", (source,))
        umb.commit_async("DELETE FROM lore_files WHERE path = ?", (source,))
        self._flush_async_queue()
        return {"source_path": source, "removed": removed, "index_size": len(self._records), "engine": self._engine_kind}

    def _semantic_fold_lore_impl(self, episodic_lore: List[Dict[str, Any]]) -> int:
        folded = 0
        for node in episodic_lore:
            if not isinstance(node, dict):
                continue
            text = str(node.get("text") or node.get("content") or "").strip()
            if not text:
                continue
            result = self._index_lore_impl(text, node)
            if result:
                folded += 1
        return folded

    def _fold_context_impl(self, manuscript_chunk: str, metadata: Dict[str, Any]) -> Dict[str, Any]:
        chunk = str(manuscript_chunk or "").strip()
        if not chunk:
            return {"created": 0, "invariants": [], "source_tokens": 0, "lane_ok": False}
        lane_ok = self._ensure_worker_lane()
        source_tokens = len(chunk.split())
        invariants = self._summarize_context_invariants(chunk)
        if not invariants:
            invariants = self._heuristic_invariants(chunk)
        created = 0
        stored: List[str] = []
        for node in invariants[:5]:
            if not isinstance(node, dict):
                continue
            entity_name = str(node.get("entity_name") or "Invariant").strip()[:120] or "Invariant"
            if not entity_name.lower().startswith("invariant"):
                entity_name = f"Invariant: {entity_name}"
            content = str(node.get("content") or "").strip()
            if not content:
                continue
            node_meta = dict(metadata)
            node_meta["entity_name"] = entity_name
            node_meta["source"] = "context_fold"
            node_meta["source_tokens"] = source_tokens
            node_meta.setdefault("fold_source", str(metadata.get("fold_source") or metadata.get("source") or "manual"))
            result = self._index_lore_impl(content, node_meta)
            if result:
                created += 1
                stored.append(content)
        return {"created": created, "invariants": stored, "source_tokens": source_tokens, "lane_ok": lane_ok}

    def _resolve_summary_model(self) -> str:
        cached = str(self._resolved_summary_model or "").strip()
        if cached:
            return cached
        available = set()
        try:
            response = requests.get("http://127.0.0.1:11434/api/tags", timeout=5)
            response.raise_for_status()
            payload = response.json()
            raw_models = payload.get("models", []) if isinstance(payload, dict) else []
            for item in raw_models:
                if not isinstance(item, dict):
                    continue
                name = str(item.get("name") or item.get("model") or "").strip()
                if name:
                    available.add(name)
        except Exception:
            available = set()
        for candidate in _CPU_SUMMARY_MODEL_CANDIDATES:
            if not available or candidate in available:
                self._resolved_summary_model = candidate
                return candidate
        self._resolved_summary_model = _CPU_SUMMARY_MODEL_CANDIDATES[0]
        return self._resolved_summary_model

    def _summarize_context_invariants(self, manuscript_chunk: str) -> List[Dict[str, str]]:
        prompt = (
            "Extract 3-5 immutable world-state invariants from this text. Ignore temporary dialogue or prose fluff.\n"
            "Return JSON only with this exact schema:\n"
            '{"invariants":[{"entity_name":"Invariant: short topic","content":"single canonical fact"}]}\n'
            "Do not include markdown or explanation.\n\n"
            "TEXT:\n"
            f"{manuscript_chunk}"
        )
        payload = {"model": self._resolve_summary_model(), "prompt": prompt, "stream": False, "options": {"num_gpu": 0, "temperature": 0.1, "num_predict": 420}}
        try:
            response = requests.post("http://127.0.0.1:11434/api/generate", json=payload, timeout=90)
            response.raise_for_status()
            data = response.json()
            raw_text = str(data.get("response", "")).strip()
            if not raw_text:
                return []
            return self._parse_invariant_response(raw_text)
        except Exception as exc:
            logger.debug("VectorEngine context fold summary fault: %s", exc)
            return []

    def _parse_invariant_response(self, raw_text: str) -> List[Dict[str, str]]:
        candidate = raw_text
        code_block = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", raw_text, flags=re.DOTALL)
        if code_block:
            candidate = code_block.group(1)
        elif "{" in raw_text and "}" in raw_text:
            blob = re.search(r"\{.*\}", raw_text, flags=re.DOTALL)
            if blob:
                candidate = blob.group(0)
        try:
            parsed = json.loads(candidate)
        except Exception:
            return []
        raw_nodes = parsed.get("invariants", [])
        if not isinstance(raw_nodes, list):
            return []
        output: List[Dict[str, str]] = []
        seen = set()
        for node in raw_nodes:
            if isinstance(node, dict):
                entity_name = str(node.get("entity_name", "") or "").strip()[:120]
                content = str(node.get("content", "") or "").strip()[:320]
            else:
                entity_name = "Invariant"
                content = str(node or "").strip()[:320]
            if not content:
                continue
            if not entity_name:
                entity_name = "Invariant"
            key = content.lower()
            if key in seen:
                continue
            seen.add(key)
            output.append({"entity_name": entity_name, "content": content})
            if len(output) >= 5:
                break
        return output

    def _heuristic_invariants(self, manuscript_chunk: str) -> List[Dict[str, str]]:
        sentences = [sentence.strip() for sentence in re.split(r"(?<=[.!?])\s+", manuscript_chunk) if sentence.strip()]
        return [{"entity_name": "Invariant: Context", "content": sentence[:320]} for sentence in sentences[:5]]
    def _normalize_query_vector(self, vector: Sequence[float]) -> Optional[Any]:
        if not vector:
            return None
        if np is None:
            return [float(v) for v in vector]
        arr = np.asarray(vector, dtype=np.float32)
        if arr.size == 0:
            return None
        if self._index_dim > 0:
            if arr.size > self._index_dim:
                arr = arr[: self._index_dim]
            elif arr.size < self._index_dim:
                padded = np.zeros(self._index_dim, dtype=np.float32)
                padded[: arr.size] = arr
                arr = padded
        norm = float(np.linalg.norm(arr))
        if norm == 0.0:
            return None
        return arr / norm

    def _python_cosine(self, vec_a: Sequence[float], vec_b: Sequence[float]) -> float:
        if not vec_a or not vec_b:
            return 0.0
        size = min(len(vec_a), len(vec_b))
        if size <= 0:
            return 0.0
        dot = 0.0
        mag_a = 0.0
        mag_b = 0.0
        for x, y in zip(vec_a[:size], vec_b[:size]):
            xf = float(x)
            yf = float(y)
            dot += xf * yf
            mag_a += xf * xf
            mag_b += yf * yf
        denom = math.sqrt(mag_a) * math.sqrt(mag_b)
        if denom == 0.0:
            return 0.0
        return dot / denom

    def _search_by_vector(self, vector: Sequence[float], top_k: int) -> List[Dict[str, Any]]:
        if not self._records:
            return []
        if np is not None:
            q = self._normalize_query_vector(vector)
            if q is None:
                return []
            if self._faiss_index is not None:
                try:
                    with self._faiss_lock:
                        scores, indices = self._faiss_index.search(q.reshape(1, -1), top_k)
                    hits: List[Dict[str, Any]] = []
                    for score, faiss_id in zip(scores[0], indices[0]):
                        if faiss_id < 0:
                            continue
                        record_index = self._records_by_faiss_id.get(int(faiss_id))
                        if record_index is None:
                            continue
                        record = self._records[int(record_index)]
                        hits.append({"id": int(record["id"]), "entity_name": str(record["entity_name"]), "content": str(record["content"]), "score": float(score), "metadata": dict(record.get("metadata") or {})})
                    return hits
                except Exception as exc:
                    logger.debug("FAISS search fault, falling back to NumPy: %s", exc)
            if self._matrix is not None:
                sim = self._matrix @ q
                if sim.size <= 0:
                    return []
                k = min(top_k, int(sim.size))
                idx = np.argpartition(sim, -k)[-k:]
                idx = idx[np.argsort(sim[idx])[::-1]]
                hits: List[Dict[str, Any]] = []
                for i in idx.tolist():
                    record = self._records[int(i)]
                    hits.append({"id": int(record["id"]), "entity_name": str(record["entity_name"]), "content": str(record["content"]), "score": float(sim[i]), "metadata": dict(record.get("metadata") or {})})
                return hits
        scored: List[Tuple[float, Dict[str, Any]]] = []
        for record in self._records:
            score = self._python_cosine(vector, record["vector"])
            scored.append((score, record))
        scored.sort(key=lambda item: item[0], reverse=True)
        return [{"id": int(record["id"]), "entity_name": str(record["entity_name"]), "content": str(record["content"]), "score": float(score), "metadata": dict(record.get("metadata") or {})} for score, record in scored[:top_k]]

    def _lexical_fallback(self, query: str, top_k: int) -> List[Dict[str, Any]]:
        terms = []
        seen = set()
        for token in _WORD_PATTERN.findall(query.lower()):
            if token in seen:
                continue
            seen.add(token)
            terms.append(token)
            if len(terms) >= 6:
                break
        if not terms:
            return []
        clauses = []
        params: List[Any] = []
        for term in terms:
            like = f"%{term}%"
            clauses.append("(LOWER(entity_name) LIKE ? OR LOWER(content) LIKE ?)")
            params.extend([like, like])
        limit = max(12, top_k * 4)
        params.append(limit)
        rows = umb.execute_read(
            f"""
            SELECT id, entity_name, content
            FROM genesis_lore
            WHERE {' OR '.join(clauses)}
            ORDER BY id DESC
            LIMIT ?
            """,
            tuple(params),
        )
        scored: List[Tuple[int, Dict[str, Any]]] = []
        for row in rows:
            entity_name = str(row["entity_name"] or "Lore Node")
            content = str(row["content"] or "")
            haystack = f"{entity_name} {content}".lower()
            score = sum(1 for term in terms if term in haystack)
            scored.append((score, {"id": int(row["id"]), "entity_name": entity_name, "content": content, "score": float(score) / float(max(1, len(terms))), "metadata": {}}))
        scored.sort(key=lambda item: item[0], reverse=True)
        return [item for _, item in scored[:top_k]]

    def _search_lore_impl(self, query: str, top_k: int) -> List[Dict[str, Any]]:
        text = query.strip()
        if not text:
            return []
        start = time.perf_counter()
        if not self._records:
            hits = self._lexical_fallback(text, top_k)
            logger.debug("VectorEngine lexical-only search completed in %.2fms", (time.perf_counter() - start) * 1000.0)
            return hits
        query_vector = self._embed_query_cached(text)
        if query_vector:
            semantic_hits = self._search_by_vector(query_vector, top_k)
            if semantic_hits:
                logger.debug("VectorEngine semantic search completed in %.2fms", (time.perf_counter() - start) * 1000.0)
                return semantic_hits
        fallback_hits = self._lexical_fallback(text, top_k)
        logger.debug("VectorEngine fallback search completed in %.2fms", (time.perf_counter() - start) * 1000.0)
        return fallback_hits


vector_engine = VectorEngine()


__all__ = ["VectorEngine", "vector_engine"]
