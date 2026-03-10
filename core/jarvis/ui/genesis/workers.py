import logging
import threading
from typing import Dict, List, Optional

import requests
from PyQt6.QtCore import QThread, pyqtSignal

from core.jarvis.glm.inference_router import router
from core.jarvis.orchestrator.plugin_manager import plugins
from core.jarvis.orchestrator.swarm_agent import SwarmAgent
from core.jarvis.sandbox.sandbox_executor import sandbox
from core.jarvis.ui.genesis.vision_worker import DiffusionStreamWorker
from core.jarvis.umb.temporal_memory import temporal_matrix
from core.jarvis.umb.umb_daemon import umb
from core.jarvis.umb.vector_search import search_lore

logger = logging.getLogger("LLM_Worker")


class LLMStreamWorker(QThread):
    """
    Autonomous ReAct worker.
    Uses SwarmAgent to reason, call tools, and continue generation while preserving
    GLM lease discipline and UI thread safety.
    """

    token_received = pyqtSignal(str)
    sentence_generated = pyqtSignal(str)
    generation_complete = pyqtSignal()
    error_occurred = pyqtSignal(str)

    def __init__(self, prompt: str, model_id: str = "elysium_core"):
        super().__init__()
        self.user_prompt = prompt
        self.model_key = model_id
        self.ollama_tag = "qwen2.5:32b"
        self._sentence_buffer = ""

    def _embed_query_vector(self) -> Optional[List[float]]:
        payload = {
            "model": "nomic-embed-text",
            "prompt": self.user_prompt,
            "options": {
                "num_gpu": 0,
            },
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

            logger.warning("Embedding response did not contain a usable vector. Falling back to SQL LIKE.")
            return None
        except requests.exceptions.RequestException as exc:
            logger.warning("Embedding request failed: %s. Falling back to SQL LIKE.", exc)
            return None
        except Exception as exc:
            logger.warning("Embedding parse failure: %s. Falling back to SQL LIKE.", exc)
            return None

    def _retrieve_lore_context_fallback(self) -> str:
        words = self.user_prompt.lower().replace("?", "").replace(".", "").split()
        context_blocks = []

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

        if not context_blocks:
            return "No specific lore retrieved."

        return "\n".join(context_blocks)

    def _retrieve_lore_context(self, query_vector: Optional[List[float]] = None) -> str:
        vector = query_vector if query_vector else self._embed_query_vector()
        if vector:
            try:
                semantic_matches = search_lore(query_vector=vector, top_k=3)
                if semantic_matches:
                    logger.info("Semantic retrieval matched %d lore nodes.", len(semantic_matches))
                    return "\n".join(semantic_matches)

                logger.info("Vector index returned no semantic hits. Falling back to SQL LIKE.")
            except Exception as exc:
                logger.warning("Vector search fault: %s. Falling back to SQL LIKE.", exc)

        return self._retrieve_lore_context_fallback()

    def _emit_status(self, text: str) -> None:
        if text:
            self.token_received.emit(text)

    @staticmethod
    def _sanitize_sentence(sentence: str) -> str:
        cleaned = " ".join(sentence.split())
        if not cleaned:
            return ""
        if cleaned.startswith("[SYSTEM"):
            return ""
        if cleaned.startswith("<tool_call"):
            return ""
        return cleaned

    @staticmethod
    def _find_sentence_boundary(buffer: str) -> int:
        for index, char in enumerate(buffer):
            if char not in ".!?":
                continue

            probe = index + 1
            while probe < len(buffer) and buffer[probe] in "\"')]}":
                probe += 1

            if probe < len(buffer) and buffer[probe].isspace():
                return probe + 1

        return -1

    def _emit_available_sentences(self, force: bool = False) -> None:
        while True:
            boundary = self._find_sentence_boundary(self._sentence_buffer)
            if boundary < 0:
                break

            sentence = self._sentence_buffer[:boundary]
            self._sentence_buffer = self._sentence_buffer[boundary:].lstrip()

            cleaned = self._sanitize_sentence(sentence)
            if cleaned:
                self.sentence_generated.emit(cleaned)

        if force:
            trailing = self._sanitize_sentence(self._sentence_buffer)
            self._sentence_buffer = ""
            if trailing and len(trailing.split()) >= 3:
                self.sentence_generated.emit(trailing)

    def _on_assistant_token(self, text: str) -> None:
        if not text:
            return

        self.token_received.emit(text)
        self._sentence_buffer += text
        self._emit_available_sentences(force=False)

    @staticmethod
    def _compute_significance(prompt: str) -> float:
        lowered = prompt.lower()
        high_markers = ("remember", "decide", "lore")
        if any(marker in lowered for marker in high_markers):
            return 0.9
        return 0.5

    def _commit_episode_non_blocking(self, full_assistant_response: str) -> None:
        response_text = (full_assistant_response or "").strip()
        if not response_text:
            return

        significance = self._compute_significance(self.user_prompt)

        thread = threading.Thread(
            target=temporal_matrix.commit_episode,
            args=(self.user_prompt, response_text, significance),
            daemon=True,
            name="TemporalEpisodeCommit",
        )
        thread.start()

    def run(self):
        self._sentence_buffer = ""
        full_assistant_response = ""

        try:
            if not router.load_model(self.model_key):
                self.error_occurred.emit(
                    "\n[SYSTEM FAULT: GLM DENIED VRAM LEASE. WDDM THRASH PREVENTED.]\n"
                )
                return

            query_vector = self._embed_query_vector()

            memory_recall = "No relevant past episodes found."
            if query_vector:
                try:
                    memory_recall = temporal_matrix.retrieve_relevant_episodes(
                        query_vector=query_vector,
                        top_k=5,
                    )
                except Exception as exc:
                    logger.warning("Temporal memory recall fault: %s", exc)
            else:
                logger.info("Temporal recall skipped: no query embedding available.")

            lore = self._retrieve_lore_context(query_vector=query_vector)
            combined_context = f"{memory_recall}\n\n{lore}"

            if memory_recall and memory_recall != "No relevant past episodes found.":
                preview = " ".join(memory_recall.split())
                self.token_received.emit(
                    f"\n[SYSTEM: Temporal Recall Injected -> {preview[:80]}...]\n"
                )

            if lore != "No specific lore retrieved.":
                self.token_received.emit(
                    f"\n[SYSTEM: Retrieved Local Context -> {lore[:80]}...]\n"
                )

            plugins.load_all_plugins()

            agent = SwarmAgent(
                plugin_manager=plugins,
                sandbox_executor=sandbox,
                router=router,
                model_tag=self.ollama_tag,
                token_callback=self._on_assistant_token,
                status_callback=self._emit_status,
            )

            result: Dict[str, object] = agent.run(self.user_prompt, lore_context=combined_context)
            full_assistant_response = str(result.get("final_text", "")).strip()

            if not bool(result.get("success", True)):
                self.token_received.emit(
                    f"\n[SYSTEM]: Swarm router completed with warnings -> {result.get('error', 'UNKNOWN')}\n"
                )

        except Exception as exc:
            logger.exception("LLM worker crashed")
            self.error_occurred.emit(f"\n[INFERENCE EXCEPTION: {exc}]\n")
        finally:
            self._commit_episode_non_blocking(full_assistant_response)
            self._emit_available_sentences(force=True)
            self.generation_complete.emit()


__all__ = ["LLMStreamWorker", "DiffusionStreamWorker"]
