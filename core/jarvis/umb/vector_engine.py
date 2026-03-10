import json
import logging
import math
import queue
import re
import struct
import threading
import time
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


class VectorEngine:
    """
    Local-only Vectorized Lore Engine (Genesis RAG).

    - Embedding generation via local Ollama endpoint.
    - Semantic index stored in-memory (FAISS when available, NumPy fallback).
    - Source of truth persisted in UMB genesis_lore.embedding.
    - Vector math and embedding requests are executed on a dedicated CCD1 worker thread.
    """

    def __init__(
        self,
        embedding_model: str = "nomic-embed-text",
        ollama_url: str = "http://127.0.0.1:11434/api/embeddings",
    ):
        self.embedding_model = embedding_model
        self.ollama_url = ollama_url

        self._records: List[Dict[str, Any]] = []
        self._records_by_id: Dict[int, int] = {}
        self._index_dim = 0
        self._matrix = None
        self._faiss_index = None
        self._engine_kind = "numpy" if np is not None else "python"

        self._query_embedding_cache: Dict[str, Tuple[float, List[float]]] = {}
        self._query_embedding_ttl_sec = 600.0
        self._query_cache_max_items = 256
        self._resolved_summary_model = ""
        self._worker_lane_ok = False

        self._active = True
        self._queue: "queue.Queue[Any]" = queue.Queue()
        self._worker = threading.Thread(
            target=self._worker_loop,
            daemon=True,
            name="Vector_Engine_CCD1",
        )
        self._worker.start()

        # Bootstrap index on CCD1 worker.
        try:
            self._run_sync(self._bootstrap_index, timeout=20.0)
        except Exception as exc:
            logger.warning("VectorEngine bootstrap degraded: %s", exc)

    # -----------------------------
    # Public API
    # -----------------------------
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
        """
        Semantic Folding: fold episodic lore nodes into genesis_lore embeddings.
        Each item accepts {'text' or 'content', ...metadata}.
        """
        nodes = list(episodic_lore)
        if self._on_worker_thread():
            return self._semantic_fold_lore_impl(nodes)
        return self._run_sync(self._semantic_fold_lore_impl, nodes, timeout=120.0)

    def fold_context(self, manuscript_text: str = "", metadata: Optional[Dict[str, Any]] = None, **kwargs) -> Dict[str, Any]:
        """
        Compress a long manuscript chunk into 3-5 invariant lore nodes and index them.
        """
        source_text = str(manuscript_text or kwargs.get("manuscript_chunk", "") or "")
        meta = dict(metadata or {})
        if self._on_worker_thread():
            return self._fold_context_impl(source_text, meta)
        return self._run_sync(
            self._fold_context_impl,
            source_text,
            meta,
            timeout=180.0,
        )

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

    # -----------------------------
    # Worker + synchronization
    # -----------------------------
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

        lane_ok = bool(affinity.enforce_thread_background())
        if lane_ok:
            self._worker_lane_ok = True
            return True

        if self._on_worker_thread() and self._worker_lane_ok:
            return True

        logger.warning("VectorEngine worker could not confirm CCD1 background affinity.")
        return False

    def _worker_loop(self):
        lane_ok = bool(affinity.enforce_thread_background())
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

    # -----------------------------
    # Index bootstrap and maintenance
    # -----------------------------
    def _bootstrap_index(self):
        rows = umb.execute_read(
            """
            SELECT id, entity_name, content, embedding
            FROM genesis_lore
            WHERE embedding IS NOT NULL
            ORDER BY id ASC
            """
        )

        loaded = 0
        self._records = []
        self._records_by_id = {}

        for row in rows:
            lore_id = int(row["id"])
            entity_name = str(row["entity_name"] or "Lore Node")
            content = str(row["content"] or "")
            vector = _parse_embedding(row["embedding"])
            if not vector:
                continue

            self._records.append(
                {
                    "id": lore_id,
                    "entity_name": entity_name,
                    "content": content,
                    "vector": vector,
                    "metadata": {},
                }
            )
            self._records_by_id[lore_id] = len(self._records) - 1
            loaded += 1

        self._rebuild_index_locked()
        logger.info(
            "VectorEngine bootstrap complete. Loaded %s lore vectors (engine=%s).",
            loaded,
            self._engine_kind,
        )

    def _rebuild_index_locked(self):
        self._matrix = None
        self._faiss_index = None
        self._index_dim = 0

        if not self._records:
            return

        # Keep the dominant vector dimension to avoid malformed rows poisoning the index.
        dims: Dict[int, int] = {}
        for record in self._records:
            dim = len(record["vector"])
            dims[dim] = dims.get(dim, 0) + 1

        dominant_dim = max(dims, key=lambda d: dims[d])
        filtered = [record for record in self._records if len(record["vector"]) == dominant_dim]

        if len(filtered) != len(self._records):
            self._records = filtered
            self._records_by_id = {
                int(record["id"]): idx for idx, record in enumerate(self._records)
            }

        self._index_dim = dominant_dim

        if np is not None:
            raw = np.asarray([record["vector"] for record in self._records], dtype=np.float32)
            norms = np.linalg.norm(raw, axis=1, keepdims=True)
            norms[norms == 0] = 1.0
            self._matrix = raw / norms

            if faiss is not None:
                try:
                    index = faiss.IndexFlatIP(self._index_dim)
                    index.add(self._matrix)
                    self._faiss_index = index
                    self._engine_kind = "faiss"
                    return
                except Exception as exc:
                    logger.debug("FAISS unavailable, falling back to NumPy: %s", exc)

            self._engine_kind = "numpy"
            return

        self._engine_kind = "python"

    def _upsert_record_locked(
        self,
        lore_id: int,
        entity_name: str,
        content: str,
        vector: List[float],
        metadata: Optional[Dict[str, Any]] = None,
    ):
        if lore_id in self._records_by_id:
            idx = self._records_by_id[lore_id]
            self._records[idx].update(
                {
                    "entity_name": entity_name,
                    "content": content,
                    "vector": vector,
                    "metadata": dict(metadata or {}),
                }
            )
        else:
            self._records.append(
                {
                    "id": lore_id,
                    "entity_name": entity_name,
                    "content": content,
                    "vector": vector,
                    "metadata": dict(metadata or {}),
                }
            )
            self._records_by_id[lore_id] = len(self._records) - 1

        self._rebuild_index_locked()

    # -----------------------------
    # Embedding and indexing
    # -----------------------------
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

    def _embed_text(self, text: str) -> Optional[List[float]]:
        payload = {
            "model": self.embedding_model,
            "prompt": text,
            "options": {
                "num_gpu": 0,
            },
        }

        try:
            response = requests.post(
                self.ollama_url,
                json=payload,
                timeout=20,
            )
            response.raise_for_status()
            data = response.json()

            vector = data.get("embedding")
            if not vector and isinstance(data.get("data"), list) and data["data"]:
                vector = data["data"][0].get("embedding")

            if isinstance(vector, list) and vector:
                return [float(v) for v in vector]

            return None
        except requests.exceptions.RequestException as exc:
            logger.debug("VectorEngine embedding request failed: %s", exc)
            return None
        except Exception as exc:
            logger.debug("VectorEngine embedding parse failed: %s", exc)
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
            oldest_key = min(
                self._query_embedding_cache.items(),
                key=lambda item: float(item[1][0]),
            )[0]
            self._query_embedding_cache.pop(oldest_key, None)

        self._query_embedding_cache[key] = (now, list(vector))
        return vector

    def _flush_async_queue(self):
        queue_obj = getattr(umb, "write_queue", None)
        if queue_obj is not None:
            queue_obj.join()

    def _index_lore_impl(self, text: str, metadata: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        content = str(text or "").strip()
        if not content:
            return None

        vector = self._embed_text(content)
        if not vector:
            return None

        entity_name = str(
            metadata.get("entity_name")
            or metadata.get("label")
            or metadata.get("title")
            or "Lore Node"
        ).strip()[:160]

        lore_id_raw = metadata.get("lore_id", metadata.get("id"))
        lore_id: Optional[int]
        if lore_id_raw is None or str(lore_id_raw).strip() == "":
            lore_id = None
        else:
            lore_id = int(lore_id_raw)

        payload = json.dumps(vector).encode("utf-8")

        if lore_id is not None:
            umb.commit_async(
                """
                UPDATE genesis_lore
                SET
                    entity_name = CASE WHEN ? = '' THEN entity_name ELSE ? END,
                    content = CASE WHEN ? = '' THEN content ELSE ? END,
                    embedding = ?
                WHERE id = ?
                """,
                (entity_name, entity_name, content, content, payload, lore_id),
            )
            self._flush_async_queue()

            found = umb.execute_read(
                "SELECT id, entity_name, content FROM genesis_lore WHERE id = ? LIMIT 1",
                (lore_id,),
            )
            if found:
                entity_name = str(found[0]["entity_name"] or entity_name)
                content = str(found[0]["content"] or content)
        else:
            umb.commit_async(
                "INSERT INTO genesis_lore (entity_name, content, embedding) VALUES (?, ?, ?)",
                (entity_name, content, payload),
            )
            self._flush_async_queue()

            found = umb.execute_read(
                """
                SELECT id, entity_name, content
                FROM genesis_lore
                WHERE entity_name = ? AND content = ?
                ORDER BY id DESC
                LIMIT 1
                """,
                (entity_name, content),
            )
            lore_id = int(found[0]["id"]) if found else None

        if lore_id is None:
            return None

        self._upsert_record_locked(
            lore_id=lore_id,
            entity_name=entity_name,
            content=content,
            vector=vector,
            metadata=metadata,
        )

        return {
            "id": lore_id,
            "entity_name": entity_name,
            "content": content,
            "vector_dim": len(vector),
            "index_size": len(self._records),
            "engine": self._engine_kind,
        }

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

            entity_name = str(node.get("entity_name") or "Invariant").strip()[:120]
            if not entity_name:
                entity_name = "Invariant"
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

            result = self.index_lore(content, node_meta)
            if result:
                created += 1
                stored.append(content)

        return {
            "created": created,
            "invariants": stored,
            "source_tokens": source_tokens,
            "lane_ok": lane_ok,
        }

    def _summarize_context_invariants(self, manuscript_chunk: str) -> List[Dict[str, str]]:
        prompt = (
            "Extract 3-5 immutable world-state invariants from this text. Ignore temporary dialogue or prose fluff.\n"
            "Return JSON only with this exact schema:\n"
            '{"invariants":[{"entity_name":"Invariant: short topic","content":"single canonical fact"}]}\n'
            "Do not include markdown or explanation.\n\n"
            "TEXT:\n"
            f"{manuscript_chunk}"
        )

        payload = {
            "model": self._resolve_summary_model(),
            "prompt": prompt,
            "stream": False,
            "options": {
                "num_gpu": 0,
                "temperature": 0.1,
                "num_predict": 420,
            },
        }

        try:
            response = requests.post(
                "http://127.0.0.1:11434/api/generate",
                json=payload,
                timeout=90,
            )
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
        sentences = [
            s.strip()
            for s in re.split(r"(?<=[.!?])\s+", manuscript_chunk)
            if s.strip()
        ]

        output: List[Dict[str, str]] = []
        for sentence in sentences[:5]:
            output.append(
                {
                    "entity_name": "Invariant: Context",
                    "content": sentence[:320],
                }
            )
        return output

    # -----------------------------
    # Retrieval
    # -----------------------------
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
                    scores, indices = self._faiss_index.search(q.reshape(1, -1), top_k)
                    hits: List[Dict[str, Any]] = []
                    for score, idx in zip(scores[0], indices[0]):
                        if idx < 0 or idx >= len(self._records):
                            continue
                        record = self._records[int(idx)]
                        hits.append(
                            {
                                "id": int(record["id"]),
                                "entity_name": str(record["entity_name"]),
                                "content": str(record["content"]),
                                "score": float(score),
                                "metadata": dict(record.get("metadata") or {}),
                            }
                        )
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
                    hits.append(
                        {
                            "id": int(record["id"]),
                            "entity_name": str(record["entity_name"]),
                            "content": str(record["content"]),
                            "score": float(sim[i]),
                            "metadata": dict(record.get("metadata") or {}),
                        }
                    )
                return hits

        scored: List[Tuple[float, Dict[str, Any]]] = []
        for record in self._records:
            score = self._python_cosine(vector, record["vector"])
            scored.append((score, record))

        scored.sort(key=lambda x: x[0], reverse=True)
        results: List[Dict[str, Any]] = []
        for score, record in scored[:top_k]:
            results.append(
                {
                    "id": int(record["id"]),
                    "entity_name": str(record["entity_name"]),
                    "content": str(record["content"]),
                    "score": float(score),
                    "metadata": dict(record.get("metadata") or {}),
                }
            )
        return results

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
            scored.append(
                (
                    score,
                    {
                        "id": int(row["id"]),
                        "entity_name": entity_name,
                        "content": content,
                        "score": float(score) / float(max(1, len(terms))),
                        "metadata": {},
                    },
                )
            )

        scored.sort(key=lambda x: x[0], reverse=True)
        return [item for _, item in scored[:top_k]]

    def _search_lore_impl(self, query: str, top_k: int) -> List[Dict[str, Any]]:
        text = query.strip()
        if not text:
            return []

        start = time.perf_counter()

        # If no semantic index exists yet, avoid embedding overhead and return lexical hits fast.
        if not self._records:
            fallback_hits = self._lexical_fallback(text, top_k)
            elapsed_ms = (time.perf_counter() - start) * 1000.0
            logger.debug("VectorEngine lexical-only search completed in %.2fms", elapsed_ms)
            return fallback_hits

        query_vector = self._embed_query_cached(text)
        if query_vector:
            semantic_hits = self._search_by_vector(query_vector, top_k)
            if semantic_hits:
                elapsed_ms = (time.perf_counter() - start) * 1000.0
                logger.debug("VectorEngine semantic search completed in %.2fms", elapsed_ms)
                return semantic_hits

        fallback_hits = self._lexical_fallback(text, top_k)
        elapsed_ms = (time.perf_counter() - start) * 1000.0
        logger.debug("VectorEngine fallback search completed in %.2fms", elapsed_ms)
        return fallback_hits


vector_engine = VectorEngine()


__all__ = ["VectorEngine", "vector_engine"]






