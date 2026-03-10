import hashlib
import json
import logging
import queue
import re
import threading
import time
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

import requests

from core.jarvis.agents.critic import critic_agent
from core.jarvis.agents.researcher import researcher_agent
from core.jarvis.arbiter.vram_daemon import arbiter
from core.jarvis.glm.inference_router import router
from core.jarvis.os_bridge.affinity_manager import affinity
from core.jarvis.umb.umb_daemon import umb
from core.jarvis.umb.vector_engine import vector_engine

logger = logging.getLogger("Director")


class Director:
    """
    Swarm Apex controller.

    - Monitors UMB system events for typing/idle/radar signals.
    - Maintains a prioritized task queue for Librarian/Critic/Researcher.
    - Enforces one batch-agent lease handshake at a time.
    """

    USER_TYPING_EVENT = "USER_TYPING"
    IDLE_EVENT = "IDLE"
    LORE_RADAR_EVENT = "LORE_RADAR_ANALYSIS"
    AGENT_PING_EVENT = "AGENT_PING"
    AGENT_STATE_EVENT = "AGENT_STATE_CHANGE"

    TOKEN_TRIGGER = 2000
    FOLD_TOKENS = 2000
    IDLE_FOLD_SECONDS = 60.0
    SYNTHESIS_CHAR_WINDOW = 2000
    SAFE_BATCH_VRAM_MB = 11488
    CPU_BATCH_MODEL_CANDIDATES = ("qwen2.5:7b", "qwen2.5-coder:7b", "llama3.1:8b", "gemma2:9b")

    CHAPTER_PATTERN = re.compile(r"(?im)^\s*(chapter\s+\d+|#\s*chapter\b)")
    PROPER_NOUN_PATTERN = re.compile(r"\b[A-Z][a-zA-Z]{2,}(?:\s+[A-Z][a-zA-Z]{2,})*\b")
    PROPER_NOUN_TRIGGER_COUNT = 4
    PROPER_NOUN_TRIGGER_DENSITY = 0.035
    _instance: Optional["Director"] = None
    _instance_lock = threading.Lock()

    def __new__(cls, *args, **kwargs):
        with cls._instance_lock:
            if cls._instance is None:
                cls._instance = super().__new__(cls)
                cls._instance._singleton_ready = False  # type: ignore[attr-defined]
        return cls._instance

    def __init__(self, poll_interval_seconds: float = 0.75):
        if getattr(self, "_singleton_ready", False):
            self.poll_interval = max(0.2, float(poll_interval_seconds))
            return

        self.poll_interval = max(0.2, float(poll_interval_seconds))
        self._active = False
        self._thread: Optional[threading.Thread] = None

        self._last_event_id = 0
        self._idle_since_ts: Optional[float] = None
        self._last_typing_ts = 0.0
        self._last_housekeeping_ts = 0.0

        self._chapter_count_reviewed = 0
        self._auto_research_signature = ""
        self._folded_chunk_hashes = set()
        self._last_folded_token_count = 0

        self._task_queue: "queue.PriorityQueue[Tuple[int, float, int, Dict[str, Any]]]" = queue.PriorityQueue()
        self._task_counter = 0
        self._queued_task_signatures = set()

        self._batch_guard = threading.Lock()
        self._state_lock = threading.Lock()
        self._active_agent: Optional[str] = None
        self._batch_model_key: Optional[str] = None
        self._lane_ok = False
        self._resolved_batch_model_id = ""

        self._agent_states: Dict[str, str] = {
            "librarian": "HIBERNATING",
            "critic": "HIBERNATING",
            "researcher": "HIBERNATING",
        }

        self._register_models()
        self._singleton_ready = True

    def _resolve_batch_model_id(self) -> str:
        cached = str(self._resolved_batch_model_id or "").strip()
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

        for candidate in self.CPU_BATCH_MODEL_CANDIDATES:
            if not available or candidate in available:
                self._resolved_batch_model_id = candidate
                return candidate

        self._resolved_batch_model_id = self.CPU_BATCH_MODEL_CANDIDATES[0]
        return self._resolved_batch_model_id

    def _register_models(self):
        for model_key in ("director_librarian", "director_critic", "director_researcher"):
            router.registry[model_key] = {
                "id": self._resolve_batch_model_id(),
                "footprint_mb": 0,
                "lane": "batch",
                "target": "cpu",
                "label": "Batch",
            }

    def start(self):
        if self._active and self._thread is not None and self._thread.is_alive():
            return

        try:
            latest = umb.execute_read("SELECT COALESCE(MAX(id), 0) AS n FROM system_events")
            self._last_event_id = int(latest[0]["n"]) if latest else 0
        except Exception:
            self._last_event_id = 0

        self._active = True
        self._thread = threading.Thread(
            target=self._loop,
            daemon=True,
            name="Director_Agent",
        )
        self._thread.start()
        logger.info("Director online.")

    def stop(self):
        self._active = False
        if self._thread is not None:
            self._thread.join(timeout=1.5)
        self._thread = None
        self._emit_director_status("offline", detail="stopped")
        logger.info("Director offline.")

    def request_live_synthesis(self, manuscript_text: Optional[str] = None, timeout: float = 210.0) -> Dict[str, Any]:
        umb.log_event(
            "DIRECTOR_BATCH_STATE",
            {
                "state": "batch",
                "agent": "librarian",
                "model_key": "director_librarian",
                "source": "manual_command",
                "timestamp": time.time(),
            },
        )
        if not self._active:
            self.start()

        manuscript = str(manuscript_text) if manuscript_text is not None else self._load_latest_workspace()
        chunk = manuscript[-self.SYNTHESIS_CHAR_WINDOW :].strip()
        if not chunk:
            return {
                "ok": False,
                "message": "No manuscript content available for synthesis.",
                "created": 0,
                "invariants": [],
            }

        total_tokens = len(manuscript.split())
        chunk_hash = hashlib.sha256(chunk.encode("utf-8", errors="ignore")).hexdigest()
        response_queue: "queue.Queue[Dict[str, Any]]" = queue.Queue(maxsize=1)
        signature = f"manual_synthesis:{int(time.time() * 1000)}:{chunk_hash[:16]}"

        self._enqueue_task(
            priority=1,
            agent="librarian",
            kind="live_synthesis",
            payload={
                "chunk": chunk,
                "chunk_hash": chunk_hash,
                "token_count": total_tokens,
                "unfolded_tokens": max(0, total_tokens - self._last_folded_token_count),
                "timestamp": time.time(),
                "source": "manual_command",
                "force": True,
                "response_queue": response_queue,
            },
            signature=signature,
        )

        try:
            return response_queue.get(timeout=max(5.0, float(timeout)))
        except queue.Empty:
            return {
                "ok": False,
                "message": "Live synthesis timed out before completion.",
                "created": 0,
                "invariants": [],
            }

    def request_critique(self, manuscript_text: Optional[str] = None, timeout: float = 150.0) -> Dict[str, Any]:
        umb.log_event(
            "DIRECTOR_BATCH_STATE",
            {
                "state": "batch",
                "agent": "critic",
                "model_key": "director_critic",
                "source": "manual_command",
                "timestamp": time.time(),
            },
        )
        if not self._active:
            self.start()

        manuscript = str(manuscript_text) if manuscript_text is not None else self._load_latest_workspace()
        excerpt = str(manuscript or "").strip()
        if manuscript_text is None:
            excerpt = self._extract_last_chapter_excerpt(manuscript, max_tokens=950)

        if not excerpt:
            return {
                "ok": False,
                "message": "No manuscript content available for critique.",
                "summary": "",
                "strengths": [],
                "risks": [],
                "revision_focus": [],
            }

        response_queue: "queue.Queue[Dict[str, Any]]" = queue.Queue(maxsize=1)
        chapter_count = self._count_chapters(manuscript)
        signature = f"manual_critique:{int(time.time() * 1000)}"
        self._enqueue_task(
            priority=3,
            agent="critic",
            kind="chapter_review",
            payload={
                "chapter_count": chapter_count,
                "excerpt": excerpt,
                "timestamp": time.time(),
                "source": "manual_command",
                "response_queue": response_queue,
            },
            signature=signature,
        )
        return self._await_task_response(
            response_queue,
            timeout=float(timeout),
            fallback={
                "ok": False,
                "message": "Critique timed out before completion.",
                "summary": "",
                "strengths": [],
                "risks": [],
                "revision_focus": [],
            },
        )

    def request_research(
        self,
        query: Optional[str] = None,
        manuscript_text: Optional[str] = None,
        timeout: float = 180.0,
    ) -> Dict[str, Any]:
        umb.log_event(
            "DIRECTOR_BATCH_STATE",
            {
                "state": "batch",
                "agent": "researcher",
                "model_key": "director_researcher",
                "source": "manual_command",
                "timestamp": time.time(),
            },
        )
        if not self._active:
            self.start()

        manuscript = str(manuscript_text) if manuscript_text is not None else self._load_latest_workspace()
        text_chunk = (
            str(manuscript_text).strip()
            if manuscript_text is not None
            else self._extract_recent_focus_window(manuscript)
        )
        resolved_query = str(query or "").strip() or self._compose_research_query(text_chunk)
        if not resolved_query and not text_chunk:
            return {
                "ok": False,
                "message": "No lore topic was provided for research.",
                "summary": "",
                "contradictions": [],
                "missing_context": [],
                "follow_up_queries": [],
                "related_hits": [],
            }

        response_queue: "queue.Queue[Dict[str, Any]]" = queue.Queue(maxsize=1)
        signature_seed = f"{resolved_query}:{text_chunk[:240]}:{time.time():.6f}"
        signature = (
            "manual_research:"
            + hashlib.sha256(signature_seed.encode("utf-8", errors="ignore")).hexdigest()[:16]
        )
        self._enqueue_task(
            priority=4,
            agent="researcher",
            kind="factual_gap",
            payload={
                "query": resolved_query,
                "text_chunk": text_chunk,
                "timestamp": time.time(),
                "source": "manual_command",
                "response_queue": response_queue,
            },
            signature=signature,
        )
        return self._await_task_response(
            response_queue,
            timeout=float(timeout),
            fallback={
                "ok": False,
                "message": "Research timed out before completion.",
                "summary": "",
                "contradictions": [],
                "missing_context": [],
                "follow_up_queries": [],
                "related_hits": [],
            },
        )

    def _emit_director_status(self, state: str, detail: str = "", extra: Optional[Dict[str, Any]] = None):
        payload: Dict[str, Any] = {
            "state": str(state),
            "detail": str(detail),
            "ccd": "CCD1",
            "logical_range": "16-31",
            "background_mode": True,
            "lane_ok": bool(self._lane_ok),
            "active_agent": self._active_agent,
            "batch_model_key": self._batch_model_key,
            "timestamp": time.time(),
        }
        if isinstance(extra, dict):
            payload.update(extra)
        umb.log_event("DIRECTOR_STATUS", payload)

    def _loop(self):
        self._lane_ok = bool(affinity.enforce_thread_background())
        self._emit_director_status(
            "online",
            detail="ccd1_background_ready" if self._lane_ok else "ccd1_background_degraded",
        )

        while self._active:
            self._consume_events()
            self._evaluate_triggers()
            self._run_next_task()
            time.sleep(self.poll_interval)

    def _consume_events(self):
        try:
            rows = umb.execute_read(
                """
                SELECT id, event_type, payload
                FROM system_events
                WHERE id > ?
                ORDER BY id ASC
                LIMIT 256
                """,
                (self._last_event_id,),
            )
        except Exception as exc:
            logger.debug("Director event read fault: %s", exc)
            return

        for row in rows:
            event_id = int(row["id"])
            event_type = str(row["event_type"] or "")
            payload = self._decode_payload(row["payload"])
            self._handle_event(event_type, payload)
            self._last_event_id = event_id

    @staticmethod
    def _decode_payload(raw_payload: Any) -> Dict[str, Any]:
        if isinstance(raw_payload, dict):
            return raw_payload

        if raw_payload is None:
            return {}

        raw = raw_payload.decode("utf-8", errors="replace") if isinstance(raw_payload, (bytes, bytearray)) else str(raw_payload)

        try:
            data = json.loads(raw)
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _handle_event(self, event_type: str, payload: Dict[str, Any]):
        now = time.time()

        if event_type == self.USER_TYPING_EVENT:
            ts = float(payload.get("timestamp", now) or now)
            self._last_typing_ts = ts
            self._idle_since_ts = None
            return

        if event_type == self.IDLE_EVENT:
            ts = float(payload.get("timestamp", now) or now)
            if self._idle_since_ts is None:
                self._idle_since_ts = ts
            return

        if event_type == self.LORE_RADAR_EVENT:
            if payload.get("error"):
                return

            target = str(payload.get("target", "")).lower()
            hits = int(payload.get("hits_count", 0) or 0)
            query = str(payload.get("query", "") or "").strip()
            if target == "radar" and hits <= 0 and query:
                signature = f"research:{hashlib.sha256(query.encode('utf-8', errors='ignore')).hexdigest()[:16]}"
                self._enqueue_task(
                    priority=20,
                    agent="researcher",
                    kind="factual_gap",
                    payload={"query": query, "timestamp": now},
                    signature=signature,
                )
            return

        if event_type == self.AGENT_PING_EVENT:
            self._handle_agent_ping(payload, now)

    def _handle_agent_ping(self, payload: Dict[str, Any], now: float):
        agent = str(payload.get("agent") or "").strip().lower()
        if agent not in {"librarian", "critic", "researcher"}:
            return

        manuscript = self._load_latest_workspace()

        if agent == "librarian":
            tokens = manuscript.split()
            if not tokens:
                return

            chunk = " ".join(tokens[: self.FOLD_TOKENS]).strip()
            if not chunk:
                return

            chunk_hash = hashlib.sha256(chunk.encode("utf-8", errors="ignore")).hexdigest()
            if chunk_hash in self._folded_chunk_hashes:
                return

            self._enqueue_task(
                priority=6,
                agent="librarian",
                kind="semantic_fold",
                payload={
                    "chunk": chunk,
                    "chunk_hash": chunk_hash,
                    "token_count": len(tokens),
                    "timestamp": now,
                    "source": "manual_ping",
                },
                signature=f"ping:librarian:{chunk_hash}",
            )
            return

        if agent == "critic":
            excerpt = self._extract_last_chapter_excerpt(manuscript, max_tokens=900)
            if not excerpt:
                return

            chapter_count = self._count_chapters(manuscript)
            self._enqueue_task(
                priority=12,
                agent="critic",
                kind="chapter_review",
                payload={
                    "chapter_count": chapter_count,
                    "excerpt": excerpt,
                    "timestamp": now,
                    "source": "manual_ping",
                },
                signature=f"ping:critic:{int(now * 1000)}",
            )
            return

        text_chunk = self._extract_recent_focus_window(manuscript)
        query = str(payload.get("query") or "").strip()
        if not query:
            query = self._compose_research_query(text_chunk)

        sig_source = f"{query}:{now:.6f}"
        signature = f"ping:researcher:{hashlib.sha256(sig_source.encode('utf-8', errors='ignore')).hexdigest()[:16]}"
        self._enqueue_task(
            priority=18,
            agent="researcher",
            kind="factual_gap",
            payload={
                "query": query,
                "text_chunk": text_chunk,
                "timestamp": now,
                "source": "manual_ping",
            },
            signature=signature,
        )

    def _evaluate_triggers(self):
        now = time.time()
        if (now - self._last_housekeeping_ts) < 2.0:
            return

        self._last_housekeeping_ts = now
        manuscript = self._load_latest_workspace()
        if not manuscript.strip():
            return

        chapter_count = self._count_chapters(manuscript)
        self._maybe_queue_auto_research(manuscript, now)

        if self._idle_since_ts is None:
            return

        idle_for = now - float(self._idle_since_ts)
        if chapter_count > self._chapter_count_reviewed and idle_for >= self.IDLE_FOLD_SECONDS:
            excerpt = self._extract_last_chapter_excerpt(manuscript, max_tokens=900)
            if excerpt:
                signature = f"critic:chapter:{chapter_count}"
                self._enqueue_task(
                    priority=10,
                    agent="critic",
                    kind="chapter_review",
                    payload={
                        "chapter_count": chapter_count,
                        "excerpt": excerpt,
                        "timestamp": now,
                        "source": "auto_chapter_pause",
                    },
                    signature=signature,
                )
            self._chapter_count_reviewed = chapter_count

        if idle_for < self.IDLE_FOLD_SECONDS:
            return

        tokens = manuscript.split()
        total_tokens = len(tokens)
        if total_tokens < self._last_folded_token_count:
            self._last_folded_token_count = total_tokens

        unfolded_tokens = max(0, total_tokens - self._last_folded_token_count)
        if unfolded_tokens <= self.TOKEN_TRIGGER:
            return

        new_tokens = tokens[self._last_folded_token_count :] if self._last_folded_token_count < total_tokens else tokens
        if not new_tokens:
            return

        chunk = " ".join(new_tokens[-self.FOLD_TOKENS :]).strip()
        if not chunk:
            return

        chunk_hash = hashlib.sha256(chunk.encode("utf-8", errors="ignore")).hexdigest()
        signature = f"fold:{chunk_hash}"
        if chunk_hash in self._folded_chunk_hashes:
            return

        self._enqueue_task(
            priority=5,
            agent="librarian",
            kind="live_synthesis",
            payload={
                "chunk": chunk,
                "chunk_hash": chunk_hash,
                "token_count": total_tokens,
                "unfolded_tokens": unfolded_tokens,
                "timestamp": now,
                "source": "idle_trigger",
            },
            signature=signature,
        )

    def _enqueue_task(
        self,
        priority: int,
        agent: str,
        kind: str,
        payload: Dict[str, Any],
        signature: str,
    ):
        with self._state_lock:
            if signature in self._queued_task_signatures:
                return
            self._queued_task_signatures.add(signature)
            self._task_counter += 1
            item = {
                "agent": str(agent),
                "kind": str(kind),
                "payload": dict(payload),
                "signature": str(signature),
            }
            self._task_queue.put((int(priority), time.time(), self._task_counter, item))

    def _run_next_task(self):
        try:
            _priority, _created, _task_id, task = self._task_queue.get_nowait()
        except queue.Empty:
            return

        signature = str(task.get("signature", ""))
        try:
            kind = str(task.get("kind", ""))
            if kind in {"semantic_fold", "live_synthesis"}:
                self._run_librarian_task(task)
            elif kind == "chapter_review":
                self._run_critic_task(task)
            elif kind == "factual_gap":
                self._run_researcher_task(task)
        except Exception as exc:
            logger.warning("Director task fault (%s): %s", signature, exc)
        finally:
            with self._state_lock:
                if signature:
                    self._queued_task_signatures.discard(signature)
            self._task_queue.task_done()

    def _evict_foreign_batch_models(self, exempt_key: str):
        for loaded_key, meta in list(dict(router.loaded_models).items()):
            if loaded_key == exempt_key:
                continue
            if str(meta.get("lane", "batch")).lower() == "batch":
                router.unload_model(loaded_key)

    def _acquire_batch_model(self, model_key: str, after_initiate_fn=None) -> bool:
        self._evict_foreign_batch_models(exempt_key=model_key)

        manifest = dict(router.registry.get(model_key, {}))
        manifest["id"] = self._resolve_batch_model_id()
        router.registry[model_key] = manifest

        usage_mb = int(getattr(arbiter, "current_usage_mb", 0) or 0)
        budget_mb = int(getattr(arbiter, "current_budget_mb", 0) or 0)
        safe_budget_mb = self.SAFE_BATCH_VRAM_MB if budget_mb <= 0 else min(self.SAFE_BATCH_VRAM_MB, budget_mb)
        if usage_mb > safe_budget_mb:
            umb.log_event(
                "DIRECTOR_BATCH_STATE",
                {
                    "state": "denied",
                    "reason": "vram_ceiling",
                    "usage_mb": usage_mb,
                    "safe_budget_mb": safe_budget_mb,
                    "model_key": model_key,
                    "timestamp": time.time(),
                },
            )
            return False

        self._batch_model_key = model_key
        base_payload = {
            "model_key": model_key,
            "usage_mb": usage_mb,
            "safe_budget_mb": safe_budget_mb,
            "timestamp": time.time(),
        }
        umb.log_event("DIRECTOR_BATCH_STATE", dict(base_payload, state="acquiring"))

        result = {"ok": False, "fault": ""}

        def loader():
            affinity.enforce_thread_background()
            try:
                result["ok"] = bool(router.load_model(model_key))
            except Exception as exc:
                result["fault"] = str(exc)
                logger.warning("Director batch load fault (%s): %s", model_key, exc)

        loader_thread = threading.Thread(
            target=loader,
            daemon=True,
            name=f"Director_Load_{model_key}",
        )
        loader_thread.start()

        if callable(after_initiate_fn):
            try:
                after_initiate_fn()
            except Exception as exc:
                logger.debug("Director batch post-init hook fault (%s): %s", model_key, exc)

        loader_thread.join()

        ok = bool(result.get("ok", False))
        umb.log_event(
            "DIRECTOR_BATCH_STATE",
            {
                "state": "active" if ok else "denied",
                "model_key": model_key,
                "usage_mb": usage_mb,
                "safe_budget_mb": safe_budget_mb,
                "timestamp": time.time(),
            },
        )
        if not ok:
            self._batch_model_key = None
        return ok

    def _release_batch_model(self, model_key: str):
        try:
            router.unload_model(model_key)
        finally:
            umb.log_event(
                "DIRECTOR_BATCH_STATE",
                {
                    "state": "released",
                    "model_key": model_key,
                    "timestamp": time.time(),
                },
            )
            if self._batch_model_key == model_key:
                self._batch_model_key = None

    def _run_with_batch_guard(self, agent: str, model_key: str, work_fn, after_initiate_fn=None):
        with self._batch_guard:
            self._active_agent = agent
            self._set_agent_state(agent, "THINKING", detail="lease_request")

            if not self._acquire_batch_model(model_key, after_initiate_fn=after_initiate_fn):
                self._set_agent_state(agent, "HIBERNATING", detail="lease_denied")
                umb.log_event(
                    "DIRECTOR_AGENT_FAULT",
                    {
                        "agent": agent,
                        "fault": "lease_denied",
                        "model_key": model_key,
                        "timestamp": time.time(),
                    },
                )
                self._active_agent = None
                return None

            try:
                return work_fn()
            finally:
                self._active_agent = None
                self._release_batch_model(model_key)
                self._set_agent_state(agent, "HIBERNATING", detail="idle")

    def _set_agent_state(self, agent: str, state: str, detail: str = ""):
        normalized_agent = str(agent).lower()
        normalized_state = str(state).upper()

        with self._state_lock:
            self._agent_states[normalized_agent] = normalized_state
            snapshot = dict(self._agent_states)

        payload = {
            "agent": normalized_agent,
            "state": normalized_state,
            "states": snapshot,
            "active_agent": self._active_agent,
            "detail": str(detail),
            "ccd": "CCD1",
            "active_on_ccd1": normalized_state in {"THINKING", "INDEXING"},
            "batch_model_key": self._batch_model_key,
            "timestamp": time.time(),
        }
        umb.log_event(self.AGENT_STATE_EVENT, payload)
        umb.log_event("AGENT_ACTIVITY", payload)

    def _run_librarian_task(self, task: Dict[str, Any]):
        umb.log_event(
            "DIRECTOR_BATCH_STATE",
            {
                "state": "batch",
                "agent": "librarian",
                "model_key": "director_librarian",
                "timestamp": time.time(),
            },
        )
        payload = task.get("payload") if isinstance(task.get("payload"), dict) else {}
        chunk = str(payload.get("chunk", "") or "")
        chunk_hash = str(payload.get("chunk_hash", "") or "")
        token_count = int(payload.get("token_count", 0) or 0)
        unfolded_tokens = int(payload.get("unfolded_tokens", 0) or 0)
        source = str(payload.get("source", "idle_trigger") or "idle_trigger")
        force = bool(payload.get("force", False))
        response_queue = payload.get("response_queue")

        if not chunk or not chunk_hash:
            if hasattr(response_queue, "put"):
                response_queue.put(
                    {
                        "ok": False,
                        "message": "No synthesis chunk was provided.",
                        "created": 0,
                        "invariants": [],
                    }
                )
            return

        governor_stop = threading.Event()
        governor_probe = {"started": False, "applied": False}
        governor_thread = {"thread": None}

        def work():
            detail = "manual_live_synthesis" if source == "manual_command" else "semantic_folding"
            hard_locked = bool(affinity.HardLockProcessTree("ollama"))
            applied = bool(affinity.enforce_process_governor("ollama"))
            if hard_locked or applied:
                governor_probe["applied"] = True
            self._set_agent_state("librarian", "INDEXING", detail=detail)
            return vector_engine.fold_context(
                manuscript_text=chunk,
                metadata={
                    "source": "director_librarian",
                    "fold_source": source,
                    "chunk_hash": chunk_hash,
                    "original_tokens": token_count,
                    "unfolded_tokens": unfolded_tokens,
                },
            )

        def governor_hunter(start_attempt: int = 2):
            affinity.enforce_thread_background()
            attempt = int(start_attempt)
            deadline = time.perf_counter() + 18.0
            while not governor_stop.is_set() and time.perf_counter() < deadline:
                time.sleep(0.25)
                hard_locked = bool(affinity.HardLockProcessTree("ollama"))
                applied = bool(affinity.enforce_process_governor("ollama"))
                if hard_locked or applied:
                    governor_probe["applied"] = True
                    umb.log_event(
                        "DIRECTOR_PROCESS_GOVERNOR",
                        {
                            "agent": "librarian",
                            "pattern": "ollama",
                            "applied": applied,
                            "hard_locked": hard_locked,
                            "attempt": attempt,
                            "timestamp": time.time(),
                        },
                    )
                attempt += 1

        def enforce_librarian_governor():
            if governor_probe["started"]:
                return
            governor_probe["started"] = True
            hard_locked = bool(affinity.HardLockProcessTree("ollama"))
            applied = bool(affinity.enforce_process_governor("ollama"))
            if hard_locked or applied:
                governor_probe["applied"] = True
            umb.log_event(
                "DIRECTOR_PROCESS_GOVERNOR",
                {
                    "agent": "librarian",
                    "pattern": "ollama",
                    "applied": applied,
                    "hard_locked": hard_locked,
                    "attempt": 1,
                    "timestamp": time.time(),
                },
            )
            hunter = threading.Thread(
                target=governor_hunter,
                daemon=True,
                name="Director_Ollama_Governor",
            )
            governor_thread["thread"] = hunter
            hunter.start()

        result = self._run_with_batch_guard(
            "librarian",
            "director_librarian",
            work,
            after_initiate_fn=enforce_librarian_governor,
        )
        governor_stop.set()
        hunter = governor_thread.get("thread")
        if hunter is not None and hunter.is_alive():
            hunter.join(timeout=0.15)
        if not isinstance(result, dict):
            if hasattr(response_queue, "put"):
                response_queue.put(
                    {
                        "ok": False,
                        "message": "Director could not acquire the synthesis batch lane.",
                        "created": 0,
                        "invariants": [],
                    }
                )
            return

        created = int(result.get("created", 0) or 0)
        if created > 0 and not force:
            self._folded_chunk_hashes.add(chunk_hash)
        if created > 0:
            self._last_folded_token_count = max(self._last_folded_token_count, token_count)

        event_payload = {
            "created": created,
            "chunk_hash": chunk_hash,
            "token_count": token_count,
            "unfolded_tokens": unfolded_tokens,
            "source": source,
            "invariants": result.get("invariants", []),
            "lane_ok": bool(result.get("lane_ok", False)),
            "timestamp": time.time(),
        }
        umb.log_event("CONTEXT_FOLD_COMPLETED", event_payload)
        if source == "manual_command":
            umb.log_event("LIVE_SYNTHESIS_COMPLETED", event_payload)

        if hasattr(response_queue, "put"):
            response_queue.put(
                {
                    "ok": created > 0,
                    "message": (
                        f"Live synthesis stored {created} invariant node(s)."
                        if created > 0
                        else "Live synthesis completed without new invariant nodes."
                    ),
                    "created": created,
                    "invariants": list(result.get("invariants", [])),
                }
            )

    def _run_critic_task(self, task: Dict[str, Any]):
        payload = task.get("payload") if isinstance(task.get("payload"), dict) else {}
        chapter_count = int(payload.get("chapter_count", 0) or 0)
        excerpt = str(payload.get("excerpt", "") or "").strip()
        source = str(payload.get("source") or "director").strip() or "director"
        response_queue = payload.get("response_queue")
        if not excerpt:
            if hasattr(response_queue, "put"):
                response_queue.put(
                    {
                        "ok": False,
                        "message": "No prose was provided for critique.",
                        "summary": "",
                        "strengths": [],
                        "risks": [],
                        "revision_focus": [],
                    }
                )
            return

        def enforce_governor():
            hard_locked = bool(affinity.HardLockProcessTree("ollama"))
            applied = bool(affinity.enforce_process_governor("ollama"))
            return hard_locked or applied

        def work():
            detail = "manual_critique" if source == "manual_command" else "chapter_review"
            enforce_governor()
            self._set_agent_state("critic", "THINKING", detail=detail)
            return critic_agent.execute(
                excerpt,
                {
                    "chapter_count": chapter_count,
                    "source": source,
                    "model_id": self._resolve_batch_model_id(),
                },
            )

        critique = self._run_with_batch_guard(
            "critic",
            "director_critic",
            work,
            after_initiate_fn=enforce_governor,
        )
        if not isinstance(critique, dict):
            if hasattr(response_queue, "put"):
                response_queue.put(
                    {
                        "ok": False,
                        "message": "Director could not acquire the critique batch lane.",
                        "summary": "",
                        "strengths": [],
                        "risks": [],
                        "revision_focus": [],
                    }
                )
            return

        event_payload = {
            "chapter_count": chapter_count,
            "source": source,
            "summary": str(critique.get("summary") or "").strip(),
            "strengths": list(critique.get("strengths") or []),
            "risks": list(critique.get("risks") or []),
            "revision_focus": list(critique.get("revision_focus") or []),
            "timestamp": time.time(),
        }
        umb.log_event("DIRECTOR_CRITIC_RESULT", event_payload)

        if hasattr(response_queue, "put"):
            response_queue.put(
                {
                    "ok": bool(critique.get("ok")),
                    "message": str(critique.get("summary") or "Critique complete."),
                    **event_payload,
                }
            )

    def _run_researcher_task(self, task: Dict[str, Any]):
        payload = task.get("payload") if isinstance(task.get("payload"), dict) else {}
        query = str(payload.get("query", "") or "").strip()
        text_chunk = str(payload.get("text_chunk", "") or "").strip()
        source = str(payload.get("source") or "director").strip() or "director"
        response_queue = payload.get("response_queue")
        if not query and not text_chunk:
            if hasattr(response_queue, "put"):
                response_queue.put(
                    {
                        "ok": False,
                        "message": "No lore topic was provided for research.",
                        "summary": "",
                        "contradictions": [],
                        "missing_context": [],
                        "follow_up_queries": [],
                        "related_hits": [],
                    }
                )
            return

        resolved_query = query or self._compose_research_query(text_chunk)

        def enforce_governor():
            hard_locked = bool(affinity.HardLockProcessTree("ollama"))
            applied = bool(affinity.enforce_process_governor("ollama"))
            return hard_locked or applied

        def work():
            detail = "manual_research" if source == "manual_command" else "factual_gap"
            enforce_governor()
            self._set_agent_state("researcher", "THINKING", detail=detail)
            return researcher_agent.execute(
                text_chunk,
                {
                    "query": resolved_query,
                    "source": source,
                    "model_id": self._resolve_batch_model_id(),
                },
            )

        findings = self._run_with_batch_guard(
            "researcher",
            "director_researcher",
            work,
            after_initiate_fn=enforce_governor,
        )
        if not isinstance(findings, dict):
            if hasattr(response_queue, "put"):
                response_queue.put(
                    {
                        "ok": False,
                        "message": "Director could not acquire the research batch lane.",
                        "summary": "",
                        "contradictions": [],
                        "missing_context": [],
                        "follow_up_queries": [],
                        "related_hits": [],
                    }
                )
            return

        event_payload = {
            "query": resolved_query,
            "source": source,
            "summary": str(findings.get("summary") or "").strip(),
            "contradictions": list(findings.get("contradictions") or []),
            "missing_context": list(findings.get("missing_context") or []),
            "follow_up_queries": list(findings.get("follow_up_queries") or []),
            "related_hits": list(findings.get("related_hits") or []),
            "timestamp": time.time(),
        }
        umb.log_event("DIRECTOR_RESEARCH_RESULT", event_payload)

        if hasattr(response_queue, "put"):
            response_queue.put(
                {
                    "ok": bool(findings.get("ok")),
                    "message": str(findings.get("summary") or "Research complete."),
                    **event_payload,
                }
            )

    def _await_task_response(
        self,
        response_queue: "queue.Queue[Dict[str, Any]]",
        timeout: float,
        fallback: Dict[str, Any],
    ) -> Dict[str, Any]:
        try:
            result = response_queue.get(timeout=max(5.0, float(timeout)))
            return result if isinstance(result, dict) else dict(fallback)
        except queue.Empty:
            return dict(fallback)

    def _compose_research_query(self, text: str, proper_nouns: Optional[list[str]] = None) -> str:
        focus = proper_nouns if proper_nouns is not None else self._extract_proper_noun_focus(text, limit=6)
        if focus:
            return "Check lore consistency for: " + ", ".join(focus[:6])

        trimmed = " ".join(str(text or "").split()[:24]).strip()
        return trimmed or "Identify lore contradictions or missing canon in the recent manuscript."

    def _extract_recent_focus_window(self, manuscript: str, max_chars: int = 2200) -> str:
        text = str(manuscript or "").strip()
        if len(text) <= max_chars:
            return text
        return text[-max_chars:].strip()

    def _extract_proper_noun_focus(self, text: str, limit: int = 6) -> list[str]:
        stop_words = {
            "Chapter",
            "The",
            "And",
            "But",
            "For",
            "From",
            "Into",
            "When",
            "While",
            "After",
            "Before",
            "With",
        }
        seen = set()
        results: list[str] = []
        for match in self.PROPER_NOUN_PATTERN.findall(str(text or "")):
            candidate = str(match or "").strip()
            if not candidate or candidate in stop_words:
                continue
            lowered = candidate.lower()
            if lowered in seen:
                continue
            seen.add(lowered)
            results.append(candidate)
            if len(results) >= limit:
                break
        return results

    def _maybe_queue_auto_research(self, manuscript: str, now: float):
        if (now - self._last_typing_ts) > 18.0:
            return

        focus_window = self._extract_recent_focus_window(manuscript, max_chars=1600)
        token_count = len(focus_window.split())
        if token_count < 60:
            return

        proper_nouns = self._extract_proper_noun_focus(focus_window, limit=8)
        density = len(proper_nouns) / max(token_count, 1)
        if len(proper_nouns) < self.PROPER_NOUN_TRIGGER_COUNT:
            return
        if density < self.PROPER_NOUN_TRIGGER_DENSITY:
            return

        signature_seed = "|".join(proper_nouns[:6]) + "::" + focus_window[-240:]
        signature = hashlib.sha256(signature_seed.encode("utf-8", errors="ignore")).hexdigest()[:16]
        if signature == self._auto_research_signature:
            return

        self._auto_research_signature = signature
        self._enqueue_task(
            priority=18,
            agent="researcher",
            kind="factual_gap",
            payload={
                "query": self._compose_research_query(focus_window, proper_nouns=proper_nouns[:6]),
                "text_chunk": focus_window,
                "proper_nouns": proper_nouns[:6],
                "timestamp": now,
                "source": "auto_proper_nouns",
            },
            signature=f"auto:researcher:{signature}",
        )

    def _load_latest_workspace(self) -> str:
        try:
            rows = umb.execute_read(
                """
                SELECT content
                FROM workspace_documents
                WHERE doc_key = ?
                LIMIT 1
                """,
                ("genesis_workspace_main",),
            )
            if rows:
                return str(rows[0]["content"] or "")
        except Exception:
            pass

        fallback = Path("C:/Jarvis/workspace/genesis_workspace.md")
        if fallback.exists():
            try:
                return fallback.read_text(encoding="utf-8")
            except Exception:
                return ""
        return ""

    def _count_chapters(self, manuscript: str) -> int:
        return len(self.CHAPTER_PATTERN.findall(manuscript or ""))

    def _extract_last_chapter_excerpt(self, manuscript: str, max_tokens: int = 900) -> str:
        text = manuscript or ""
        matches = list(self.CHAPTER_PATTERN.finditer(text))
        if matches:
            last_match = matches[-1]
            chapter_text = text[last_match.start():].strip()
        else:
            chapter_text = text.strip()

        tokens = chapter_text.split()
        if len(tokens) <= max_tokens:
            return chapter_text

        return " ".join(tokens[-max_tokens:])


# Singleton

director = Director()


__all__ = ["Director", "director"]












