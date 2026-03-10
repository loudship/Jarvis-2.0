import json
import logging
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

import requests

from core.jarvis.umb.umb_daemon import umb
from core.jarvis.umb.vector_search import search_lore

logger = logging.getLogger("Temporal_Memory")


class TemporalMemoryMatrix:
    """
    V4 Episodic & Temporal Memory.
    Consolidates raw chat turns into significant events for long-horizon recall.
    """

    def __init__(self):
        self.working_memory_limit = 15  # turns
        self.consolidation_threshold = 20  # turns
        self._ensure_schema()

    def _ensure_schema(self) -> None:
        """Create episodic memory table if absent."""
        umb.execute_read(
            """
            CREATE TABLE IF NOT EXISTS episodic_memory (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT NOT NULL,
                content TEXT NOT NULL,
                significance REAL NOT NULL DEFAULT 0.5,
                is_permanent INTEGER NOT NULL DEFAULT 0,
                embedding BLOB
            )
            """
        )
        umb.execute_read(
            "CREATE INDEX IF NOT EXISTS idx_episodic_memory_ts ON episodic_memory(timestamp)"
        )
        umb.execute_read(
            "CREATE INDEX IF NOT EXISTS idx_episodic_memory_sig ON episodic_memory(significance)"
        )

    def _embed_text(self, text: str) -> Optional[List[float]]:
        payload = {
            "model": "nomic-embed-text",
            "prompt": text,
            "options": {"num_gpu": 0},
        }

        try:
            response = requests.post(
                "http://127.0.0.1:11434/api/embeddings",
                json=payload,
                timeout=15,
            )
            response.raise_for_status()
            data = response.json()

            vector = data.get("embedding")
            if not vector and isinstance(data.get("data"), list) and data["data"]:
                vector = data["data"][0].get("embedding")

            if isinstance(vector, list) and vector:
                return [float(v) for v in vector]
        except requests.exceptions.RequestException as exc:
            logger.debug("Temporal embedding request failed: %s", exc)
        except Exception as exc:
            logger.debug("Temporal embedding parse failure: %s", exc)

        return None

    def commit_episode(self, user_text: str, assistant_response: str, significance: float = 0.5):
        """
        Commits a raw interaction to the UMB.
        significance > 0.8 marks it for permanent-vault status.
        """
        timestamp = datetime.now().isoformat()
        bounded_significance = max(0.0, min(1.0, float(significance)))
        is_permanent = 1 if bounded_significance > 0.8 else 0

        payload: Dict[str, Any] = {
            "timestamp": timestamp,
            "user": user_text,
            "assistant": assistant_response,
            "significance": bounded_significance,
        }

        embedding_input = f"USER: {user_text}\nASSISTANT: {assistant_response}"
        embedding_vector = self._embed_text(embedding_input)
        embedding_blob = json.dumps(embedding_vector) if embedding_vector else None

        query = (
            "INSERT INTO episodic_memory "
            "(timestamp, content, significance, is_permanent, embedding) "
            "VALUES (?, ?, ?, ?, ?)"
        )
        umb.commit_async(
            query,
            (timestamp, json.dumps(payload), bounded_significance, is_permanent, embedding_blob),
        )
        logger.debug("Episodic fragment committed to Temporal Matrix.")

    def retrieve_relevant_episodes(self, query_vector: List[float], top_k: int = 5) -> str:
        """
        Queries the Temporal Vault for past sessions relevant to the current thought.
        """
        results = search_lore(
            query_vector,
            table="episodic_memory",
            content_column="content",
            label_column=None,
            top_k=top_k,
        )

        if not results:
            return "No relevant past episodes found."

        formatted_history = "\n-- PAST MEMORY RECALL --\n"
        for entry in results:
            try:
                data = json.loads(entry)
            except Exception:
                logger.debug("Malformed episodic entry skipped during recall")
                continue

            ts = str(data.get("timestamp", "unknown"))
            user_q = str(data.get("user", "")).strip()
            outcome = str(data.get("assistant", "")).strip()

            formatted_history += (
                f"[{ts[:10]}] User asked: {user_q} | "
                f"Outcome: {outcome[:100]}...\n"
            )

        return formatted_history.rstrip()

    def consolidate_low_significance(self, older_than_hours: int = 24) -> None:
        """Optional compaction for low-significance fragments to control growth."""
        cutoff = (datetime.now() - timedelta(hours=max(1, older_than_hours))).isoformat()
        umb.commit_async(
            "DELETE FROM episodic_memory WHERE significance < ? AND timestamp < ?",
            (0.25, cutoff),
        )


# Global Singleton
temporal_matrix = TemporalMemoryMatrix()


__all__ = ["TemporalMemoryMatrix", "temporal_matrix"]
