import json
import logging
import re
import threading
import time
from datetime import datetime, timezone
from typing import Dict, List, Optional, Sequence

import requests

from core.jarvis.arbiter.vram_daemon import VRAMRisk, arbiter
from core.jarvis.chronos.elysium_heartbeat import heartbeat
from core.jarvis.glm.inference_router import router
from core.jarvis.orchestrator.plugin_matrix import plugins
from core.jarvis.os_bridge.affinity_manager import affinity
from core.jarvis.os_bridge.scheduler import enable_efficiency_mode
from core.jarvis.umb.umb_daemon import umb

logger = logging.getLogger("Chronos_Librarian")


class ChronosLibrarian:
    """
    Background lore synthesizer driven by Chronos idle windows.
    Runs only on CPU lanes and pauses while GPU-bound LLM/VLM models are active.
    """

    def __init__(
        self,
        idle_threshold_seconds: int = 300,
        poll_interval_seconds: int = 10,
        batch_size: int = 6,
    ):
        self.idle_threshold = idle_threshold_seconds
        self.poll_interval = poll_interval_seconds
        self.batch_size = batch_size
        self.model_key = "chronos_librarian"
        self.model_id = "qwen2.5:7b"
        self._active = False
        self._thread: Optional[threading.Thread] = None
        self._idle_start_time: Optional[float] = None
        self._last_cycle_started = 0.0
        self._cycle_cooldown_seconds = 120
        self._has_archived_column: Optional[bool] = None

        self._ensure_schema()
        self._ensure_router_registration()

    def _ensure_router_registration(self):
        """Register a CPU-only manifest to keep this worker in Ryzen lanes."""
        router.registry[self.model_key] = {
            "id": self.model_id,
            "footprint_mb": 0,
            "lane": "batch",
        }

    def _ensure_schema(self):
        """Creates archive tracking table for episodic items processed by Librarian."""
        umb.execute_read(
            """
            CREATE TABLE IF NOT EXISTS episodic_memory_archive (
                episode_id INTEGER PRIMARY KEY,
                archived_at TEXT NOT NULL,
                archive_reason TEXT NOT NULL DEFAULT 'chronos_librarian'
            )
            """
        )
        umb.execute_read(
            """
            CREATE INDEX IF NOT EXISTS idx_episodic_memory_archive_archived_at
            ON episodic_memory_archive(archived_at)
            """
        )

    def start(self):
        if self._active:
            return

        self._active = True
        self._thread = threading.Thread(
            target=self._loop,
            daemon=True,
            name="Chronos_Librarian_Worker",
        )

        # ENFORCEMENT: Force thread to use Ryzen Efficiency Lanes
        enable_efficiency_mode()

        self._thread.start()
        logger.info(
            "Chronos Librarian online. Idle threshold=%ss, CPU model=%s.",
            self.idle_threshold,
            self.model_id,
        )

    def stop(self):
        self._active = False
        if self._thread:
            self._thread.join(timeout=2.0)
        logger.info("Chronos Librarian suspended.")

    def _loop(self):
        affinity.enforce_thread_background()
        while self._active:
            if self._is_idle():
                if self._idle_start_time is None:
                    self._idle_start_time = time.time()

                idle_duration = time.time() - self._idle_start_time
                cooldown_ready = (time.time() - self._last_cycle_started) >= self._cycle_cooldown_seconds

                if idle_duration >= self.idle_threshold and cooldown_ready:
                    self._last_cycle_started = time.time()
                    self._run_synthesis_cycle()
            else:
                self._idle_start_time = None

            time.sleep(self.poll_interval)

    def _is_idle(self) -> bool:
        return heartbeat.current_state.get("focus_target") == "idle"

    def _gpu_busy(self) -> bool:
        return any(target == "gpu" for target in router.active_models.values())

    def _episodic_has_archived_column(self) -> bool:
        if self._has_archived_column is not None:
            return self._has_archived_column

        pragma_rows = umb.execute_read("PRAGMA table_info(episodic_memory)")
        self._has_archived_column = any(
            len(row) > 1 and str(row[1]).strip().lower() == "archived"
            for row in pragma_rows
        )
        return self._has_archived_column

    def _fetch_unarchived_significant_episodes(self) -> List[Dict[str, str]]:
        if self._episodic_has_archived_column():
            query = """
                SELECT e.id, e.content
                FROM episodic_memory e
                LEFT JOIN episodic_memory_archive a ON a.episode_id = e.id
                WHERE e.significance > ?
                  AND COALESCE(e.archived, 0) = 0
                  AND a.episode_id IS NULL
                ORDER BY e.timestamp ASC
                LIMIT ?
            """
        else:
            query = """
                SELECT e.id, e.content
                FROM episodic_memory e
                LEFT JOIN episodic_memory_archive a ON a.episode_id = e.id
                WHERE e.significance > ?
                  AND a.episode_id IS NULL
                ORDER BY e.timestamp ASC
                LIMIT ?
            """

        rows = umb.execute_read(query, (0.7, self.batch_size))
        episodes: List[Dict[str, str]] = []

        for row in rows:
            if len(row) < 2:
                continue

            episode_id = int(row[0])
            raw_content = str(row[1] or "")
            content_payload = self._parse_episode_payload(raw_content)

            episodes.append(
                {
                    "id": str(episode_id),
                    "timestamp": content_payload.get("timestamp", ""),
                    "user": content_payload.get("user", ""),
                    "assistant": content_payload.get("assistant", ""),
                }
            )

        return episodes

    def _parse_episode_payload(self, raw_content: str) -> Dict[str, str]:
        try:
            payload = json.loads(raw_content)
            if isinstance(payload, dict):
                return {
                    "timestamp": str(payload.get("timestamp", "")),
                    "user": str(payload.get("user", "")),
                    "assistant": str(payload.get("assistant", "")),
                }
        except Exception:
            pass

        return {
            "timestamp": "",
            "user": "",
            "assistant": raw_content,
        }

    def _build_prompt(self, episodes: Sequence[Dict[str, str]]) -> str:
        fragments: List[str] = []
        for item in episodes:
            fragments.append(
                "\n".join(
                    [
                        f"Episode ID: {item['id']}",
                        f"Timestamp: {item['timestamp']}",
                        f"User: {item['user']}",
                        f"Assistant: {item['assistant']}",
                    ]
                )
            )

        joined_fragments = "\n\n---\n\n".join(fragments)
        return (
            "You are Chronos Librarian for a novel-world memory system.\n"
            "Task: extract canonical invariants (stable facts, irreversible decisions, "
            "or immutable world rules) from episodic fragments.\n"
            "Reject preferences, temporary moods, and uncertain speculation.\n"
            "Return JSON only with this shape:\n"
            '{"invariants":[{"entity_name":"short topic","content":"single canonical fact"}]}\n'
            "Keep each content under 220 characters.\n\n"
            "EPISODIC FRAGMENTS:\n"
            f"{joined_fragments}"
        )

    def _extract_invariants(self, episodes: Sequence[Dict[str, str]]) -> Optional[List[Dict[str, str]]]:
        prompt = self._build_prompt(episodes)
        payload = {
            "model": self.model_id,
            "prompt": prompt,
            "stream": False,
            "options": {
                "num_gpu": 0,
                "temperature": 0.1,
            },
        }

        try:
            response = requests.post(
                "http://127.0.0.1:11434/api/generate",
                json=payload,
                timeout=120,
            )
            response.raise_for_status()
            data = response.json()
            raw_text = str(data.get("response", "")).strip()
            if not raw_text:
                return []

            parsed = self._parse_model_output(raw_text)
            if parsed is not None:
                return parsed

            logger.warning("Chronos Librarian received non-JSON output. Applying heuristic fallback.")
            return self._heuristic_extract(episodes)

        except requests.exceptions.RequestException as exc:
            logger.warning("Chronos Librarian synthesis request failed: %s", exc)
            return None
        except Exception as exc:
            logger.warning("Chronos Librarian synthesis parse failed: %s", exc)
            return None

    def _parse_model_output(self, raw_text: str) -> Optional[List[Dict[str, str]]]:
        candidate = raw_text

        code_block = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", raw_text, flags=re.DOTALL)
        if code_block:
            candidate = code_block.group(1)
        elif "{" in raw_text and "}" in raw_text:
            json_blob = re.search(r"\{.*\}", raw_text, flags=re.DOTALL)
            if json_blob:
                candidate = json_blob.group(0)

        try:
            parsed = json.loads(candidate)
        except Exception:
            return None

        raw_invariants = parsed.get("invariants", [])
        if not isinstance(raw_invariants, list):
            return []

        normalized: List[Dict[str, str]] = []
        seen = set()

        for item in raw_invariants:
            if not isinstance(item, dict):
                continue

            entity_name = str(item.get("entity_name", "")).strip()[:80]
            content = str(item.get("content", "")).strip()[:220]

            if not content:
                continue
            if not entity_name:
                entity_name = "Chronos Invariant"

            dedupe_key = content.lower()
            if dedupe_key in seen:
                continue
            seen.add(dedupe_key)

            normalized.append({"entity_name": entity_name, "content": content})

        return normalized

    def _heuristic_extract(self, episodes: Sequence[Dict[str, str]]) -> List[Dict[str, str]]:
        heuristics: List[Dict[str, str]] = []
        seen = set()

        for item in episodes:
            assistant_text = str(item.get("assistant", "")).strip()
            if not assistant_text:
                continue

            first_sentence = re.split(r"(?<=[.!?])\s+", assistant_text, maxsplit=1)[0].strip()
            if not first_sentence:
                continue

            candidate = first_sentence[:220]
            dedupe_key = candidate.lower()
            if dedupe_key in seen:
                continue

            seen.add(dedupe_key)
            heuristics.append(
                {
                    "entity_name": "Chronos Invariant",
                    "content": candidate,
                }
            )

        return heuristics

    def _flush_async_queue(self):
        queue_obj = getattr(umb, "write_queue", None)
        if queue_obj is not None:
            queue_obj.join()

    def _commit_invariants(self, invariants: Sequence[Dict[str, str]]) -> int:
        inserted = 0

        for item in invariants:
            entity_name = str(item.get("entity_name", "")).strip() or "Chronos Invariant"
            content = str(item.get("content", "")).strip()
            if not content:
                continue

            duplicate = umb.execute_read(
                "SELECT 1 FROM genesis_lore WHERE content = ? LIMIT 1",
                (content,),
            )
            if duplicate:
                continue

            umb.commit_async(
                "INSERT INTO genesis_lore (entity_name, content, embedding) VALUES (?, ?, NULL)",
                (entity_name, content),
            )
            inserted += 1

        if inserted > 0:
            self._flush_async_queue()

        return inserted

    def _archive_episodes(self, episode_ids: Sequence[int]):
        now = datetime.now(timezone.utc).isoformat()

        for episode_id in episode_ids:
            umb.commit_async(
                """
                INSERT OR IGNORE INTO episodic_memory_archive (episode_id, archived_at, archive_reason)
                VALUES (?, ?, ?)
                """,
                (episode_id, now, "chronos_invariant_extracted"),
            )

            if self._episodic_has_archived_column():
                umb.commit_async(
                    "UPDATE episodic_memory SET archived = 1 WHERE id = ?",
                    (episode_id,),
                )

        self._flush_async_queue()

    def _trigger_canvas_rebuild(self):
        if "/build_canvas" not in plugins.commands:
            plugins.load_all_plugins()

        result = plugins.execute_command("/build_canvas")
        logger.info("Chronos canvas remap: %s", result)

    def _run_synthesis_cycle(self):
        # Rule: Never start if VRAM is constrained or critical
        risk = arbiter.current_risk if arbiter.current_risk is not None else VRAMRisk.NORMAL
        if risk >= VRAMRisk.CONSTRAINED:
            logger.info("VRAM Pressure detected. Librarian yielding cycle.")
            return

        if self._gpu_busy():
            logger.info("Chronos Librarian paused: GPU inference lane currently active.")
            return

        episodes = self._fetch_unarchived_significant_episodes()
        if not episodes:
            return

        logger.info(
            "Chronos Librarian idle window detected. Synthesizing invariants from %s episodes.",
            len(episodes),
        )

        if self._gpu_busy() or not self._is_idle():
            logger.info("Chronos Librarian cycle preempted before synthesis.")
            return

        if not router.load_model(self.model_key):
            logger.warning("Chronos Librarian CPU model load denied by router.")
            return

        try:
            invariants = self._extract_invariants(episodes)
        finally:
            router.unload_model(self.model_key)

        if invariants is None:
            return

        if self._gpu_busy() or not self._is_idle():
            logger.info("Chronos Librarian cycle preempted before commit.")
            return

        episode_ids = [int(item["id"]) for item in episodes]

        inserted = self._commit_invariants(invariants)
        self._archive_episodes(episode_ids)

        if inserted > 0:
            self._trigger_canvas_rebuild()
            logger.info("Chronos Librarian committed %s invariant nodes.", inserted)
        else:
            logger.info("Chronos Librarian found no new invariant nodes to commit.")


librarian = ChronosLibrarian()


__all__ = ["ChronosLibrarian", "librarian"]




