import logging
from typing import List, Optional

import requests
from PyQt6.QtCore import QThread, pyqtSignal

from core.jarvis.umb.umb_daemon import umb
from core.jarvis.umb.vector_search import search_lore

logger = logging.getLogger("Semantic_Search_Worker")


class SemanticSearchWorker(QThread):
    """
    CPU-bound semantic search worker.
    Embeds the query using local Ollama (num_gpu=0) and performs in-memory
    cosine similarity search against lore embeddings.
    """

    results_ready = pyqtSignal(list)
    error_occurred = pyqtSignal(str)

    def __init__(self, query: str, top_k: int = 3):
        super().__init__()
        self.query = query
        self.top_k = top_k

    def _embed_query(self) -> Optional[List[float]]:
        payload = {
            "model": "nomic-embed-text",
            "prompt": self.query,
            "options": {
                "num_gpu": 0,
            },
        }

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

        return None

    def _fallback_like_search(self) -> List[str]:
        words = self.query.lower().replace("?", "").replace(".", "").split()
        context_blocks: List[str] = []

        for word in words:
            if len(word) < 4:
                continue

            query = (
                "SELECT entity_name, content "
                "FROM genesis_lore "
                "WHERE LOWER(entity_name) LIKE ? OR LOWER(content) LIKE ? "
                "LIMIT 2"
            )
            results = umb.execute_read(query, (f"%{word}%", f"%{word}%"))
            for name, content in results:
                block = f"[{name}]: {content}"
                if block not in context_blocks:
                    context_blocks.append(block)

        return context_blocks

    def run(self):
        try:
            vector = self._embed_query()
            if vector:
                hits = search_lore(query_vector=vector, top_k=self.top_k)
                if hits:
                    self.results_ready.emit(hits)
                    return

            # If embedding path fails or returns no hits, fallback without crashing UI.
            fallback_hits = self._fallback_like_search()
            self.results_ready.emit(fallback_hits)

        except requests.exceptions.RequestException as exc:
            logger.warning("Semantic embed request failed, using SQL fallback: %s", exc)
            self.results_ready.emit(self._fallback_like_search())
        except Exception as exc:
            logger.exception("Semantic search worker fault")
            self.error_occurred.emit(str(exc))
