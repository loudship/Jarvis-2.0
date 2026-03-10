import logging
import time
from typing import Dict

from core.jarvis.glm.vram_arbiter import glm

# Clinical logging to match the Arbiter
logging.basicConfig(level=logging.INFO, format='[%(asctime)s] [INFERENCE-ROUTER] %(message)s')
logger = logging.getLogger("Inference_Router")


class LocalInferenceRouter:
    """
    Directs model loads based strictly on GLM VRAM availability and hardware manifest constraints.
    Zero cloud fallback.
    """

    def __init__(self):
        # Hardware realities mapped from config/system/model_manifest.yaml
        self.registry: Dict[str, Dict[str, object]] = {
            "elysium_core": {
                "id": "Qwen3.5-35B-A3B-MoE",
                "footprint_mb": 6144,
                "lane": "realtime",
            },
            "genesis_vision": {
                "id": "FLUX.1-dev",
                "footprint_mb": 6000,
                "lane": "batch",
            },
            "vision_vlm": {
                "id": "gemma2-9b-it-vision",
                "footprint_mb": 5632,  # 5.5GB strict VLM lease
                "lane": "batch",
            },
            "transcription": {
                "id": "faster-whisper-large-v3-turbo",
                "footprint_mb": 0,  # Mandated to Ryzen CPU
                "lane": "realtime",
            },
        }
        self.active_models: Dict[str, str] = {}

    def verify_lease(self, model_key: str, required_mb: int) -> bool:
        """Strictly verify GLM lease size before model load use."""
        leased = int(glm.active_leases.get(model_key, 0))
        return leased >= int(required_mb)

    def load_model(self, model_key: str) -> bool:
        """Attempts to load a model into hardware memory following the WDDM shield protocols."""
        if model_key not in self.registry:
            logger.error("Model %s not in registry. Rejecting load.", model_key)
            return False

        manifest = self.registry[model_key]
        footprint_mb = int(manifest["footprint_mb"])

        # 1. CPU-Only Mandate (Ryzen 9 9950X)
        if footprint_mb == 0:
            logger.info("Routing %s to Ryzen 9 9950X (CPU-only lane).", manifest["id"])
            self._execute_local_load(str(manifest["id"]), target="cpu")
            self.active_models[model_key] = "cpu"
            return True

        # 2. VRAM Lease Request (RTX 5070 12GB Ceiling)
        logger.info("Requesting %dMB lease for %s...", footprint_mb, manifest["id"])
        lease_granted = glm.request_lease(
            module_id=model_key,
            requested_mb=footprint_mb,
            priority=str(manifest["lane"]),
        )

        if not lease_granted:
            logger.error(
                "WDDM Paging threshold protected. %s load ABORTED to prevent thrash.",
                manifest["id"],
            )
            return False

        if not self.verify_lease(model_key=model_key, required_mb=footprint_mb):
            logger.error(
                "Lease verification failed for %s (%sMB required). Aborting load.",
                model_key,
                footprint_mb,
            )
            glm.release_lease(model_key)
            return False

        logger.info("Lease secured. Loading %s into RTX 5070 VRAM.", manifest["id"])
        self._execute_local_load(str(manifest["id"]), target="gpu")
        self.active_models[model_key] = "gpu"
        return True

    def unload_model(self, model_key: str):
        """Unloads the model and surrenders the VRAM lease."""
        if model_key in self.active_models:
            target = self.active_models.pop(model_key)
            if target == "gpu":
                glm.release_lease(model_key)

            logger.info("Unloaded %s from %s.", self.registry[model_key]["id"], str(target).upper())
            # TODO: Emit unload command to Ollama/Playwright/Audio daemon

    def _execute_local_load(self, model_id: str, target: str):
        """
        Placeholder for the actual subprocess or API call to local Ollama / faster-whisper instances.
        """
        # E.g., requests.post("http://127.0.0.1:11434/api/generate", json={"model": model_id, "keep_alive": -1})
        time.sleep(0.5)  # Simulate hardware load time
        logger.info("[%s] Active on %s.", model_id, target.upper())


# Singleton instantiation for the workspace
router = LocalInferenceRouter()
