import logging
import threading
import time
from typing import Optional

from core.jarvis.chronos.elysium_heartbeat import heartbeat
from core.jarvis.chronos.librarian import librarian
from core.jarvis.glm.inference_router import router
from core.jarvis.os_bridge.affinity_manager import affinity
from core.jarvis.umb.umb_daemon import umb
from core.jarvis.umb.vector_engine import vector_engine

# Clinical logging
logger = logging.getLogger("Nocturnal_Forge")


class NocturnalForge:
    """
    V4 Autonomy Engine.
    Executes background worldbuilding, RAG indexing, and memory consolidation
    ONLY when the system is idle. Instantly yields to UI/realtime lanes.
    """

    def __init__(self, idle_threshold_seconds: int = 10):
        self.idle_threshold = idle_threshold_seconds
        self._active = False
        self.worker_thread: Optional[threading.Thread] = None
        self._idle_start_time: Optional[float] = None
        self.embedding_model = "nomic-embed-text"

        # Inject CPU-only indexing model into router registry.
        router.registry["indexer"] = {
            "id": self.embedding_model,
            "footprint_mb": 0,
            "lane": "batch",
        }

    def start(self):
        """Ignites the autonomous background worker."""
        if self._active:
            return
        self._active = True
        self.worker_thread = threading.Thread(
            target=self._forge_loop,
            daemon=True,
            name="Nocturnal_Forge_Worker",
        )
        self.worker_thread.start()
        librarian.start()
        logger.info(
            "Nocturnal Forge online. Awaiting system idle threshold (%ss).",
            self.idle_threshold,
        )

    def stop(self):
        """Graceful suspension."""
        self._active = False
        librarian.stop()
        if self.worker_thread:
            self.worker_thread.join(timeout=2.0)
        logger.info("Nocturnal Forge suspended.")

    def _forge_loop(self):
        """The continuous polling cycle for background compute opportunities."""
        affinity.enforce_thread_background()
        while self._active:
            state = heartbeat.current_state

            if state.get("focus_target") == "idle":
                if self._idle_start_time is None:
                    self._idle_start_time = time.time()

                idle_duration = time.time() - self._idle_start_time
                if idle_duration >= self.idle_threshold:
                    self._execute_indexing_cycle()
            else:
                self._idle_start_time = None

            # Preserve Ryzen cycles for active routes.
            time.sleep(2)

    def _execute_indexing_cycle(self):
        """Finds un-indexed lore and folds it into UMB vectors via VectorEngine."""
        query = "SELECT id, entity_name, content FROM genesis_lore WHERE embedding IS NULL LIMIT 1"
        results = umb.execute_read(query)

        if not results:
            return

        row = results[0]
        lore_id = int(row["id"])
        entity_name = str(row["entity_name"] or "Lore Node")
        content = str(row["content"] or "").strip()

        if not content:
            return

        logger.info("Idle window detected. Semantic folding Lore ID: %s...", lore_id)

        success = router.load_model("indexer")
        if not success:
            logger.warning("Router denied indexer load. Yielding cycle.")
            return

        try:
            # Preemption check before embedding.
            if heartbeat.current_state.get("focus_target") != "idle":
                logger.info("User interrupt detected. Skipping forge cycle for lore ID %s.", lore_id)
                return

            indexed = vector_engine.index_lore(
                text=content,
                metadata={
                    "lore_id": lore_id,
                    "entity_name": entity_name,
                    "source": "nocturnal_forge",
                },
            )
            if not indexed:
                logger.warning("VectorEngine failed to index Lore ID: %s", lore_id)
                return

            logger.info(
                "Lore ID %s indexed via VectorEngine (dim=%s, engine=%s).",
                lore_id,
                indexed.get("vector_dim", "?"),
                indexed.get("engine", "unknown"),
            )

        finally:
            router.unload_model("indexer")


# Global Singleton
forge = NocturnalForge()
