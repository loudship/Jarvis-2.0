import logging
import time
from typing import Dict, Optional, Tuple

import requests

from core.jarvis.glm.lease_manager import glm

logger = logging.getLogger("Inference_Router")


class InferenceRouter:
    """
    The Physical Muscle. Executes model loads/unloads based on
    GLM (GPU Lease Manager) authority.
    """

    def __init__(self, base_url: str = "http://127.0.0.1:11434", eviction_deadline_ms: int = 50):
        self.base_url = base_url.rstrip("/")
        self.eviction_deadline_ms = int(eviction_deadline_ms)

        # Compatibility surfaces used across the workspace.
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
                "footprint_mb": 5632,
                "lane": "batch",
            },
            "transcription": {
                "id": "faster-whisper-large-v3-turbo",
                "footprint_mb": 0,
                "lane": "realtime",
            },
        }
        self.loaded_models: Dict[str, Dict[str, object]] = {}
        self.active_models: Dict[str, str] = {}  # key -> cpu/gpu

    def _resolve_manifest(self, model_key_or_id: str, lane: Optional[str]) -> Tuple[str, Dict[str, object]]:
        if model_key_or_id in self.registry:
            key = model_key_or_id
            manifest = dict(self.registry[key])
        else:
            key = model_key_or_id
            manifest = {
                "id": model_key_or_id,
                "footprint_mb": 0,
                "lane": lane or "batch",
            }

        if lane:
            manifest["lane"] = lane

        return key, manifest

    def verify_lease(self, model_key: str, required_mb: int) -> bool:
        leased = int(getattr(glm, "active_leases", {}).get(model_key, 0))
        return leased >= int(required_mb)

    def _request_lease(self, model_key: str, requested_mb: int, lane: str) -> bool:
        request_fn = getattr(glm, "request_lease", None)
        if not callable(request_fn):
            logger.error("Router: GLM request_lease API unavailable.")
            return False

        # Preferred explicit signature.
        try:
            return bool(
                request_fn(
                    module_id=model_key,
                    requested_mb=int(requested_mb),
                    priority=str(lane),
                )
            )
        except TypeError:
            pass

        # Positional variants for evolving GLM contracts.
        for args in (
            (model_key, int(requested_mb), str(lane)),
            (model_key, str(lane)),
        ):
            try:
                return bool(request_fn(*args))
            except TypeError:
                continue
            except Exception as exc:
                logger.error("Router: GLM lease request failed for %s: %s", model_key, exc)
                return False

        logger.error("Router: Unsupported GLM request_lease signature.")
        return False

    def _release_lease(self, model_key: str):
        release_fn = getattr(glm, "release_lease", None)
        if not callable(release_fn):
            return

        try:
            release_fn(model_key)
        except TypeError:
            try:
                release_fn(module_id=model_key)
            except Exception:
                pass
        except Exception:
            pass

    def _physical_load(self, model_id: str, timeout: float = 10.0) -> bool:
        try:
            response = requests.post(
                f"{self.base_url}/api/show",
                json={"model": model_id},
                timeout=timeout,
            )
            if response.status_code == 200:
                return True

            logger.error("Router: /api/show failed for %s (status=%s).", model_id, response.status_code)
            return False
        except Exception as exc:
            logger.error("Router: Load failed for %s: %s", model_id, exc)
            return False

    def _physical_unload(self, model_id: str, timeout: float = 0.2) -> bool:
        """
        Force eviction hint for Ollama by setting keep_alive=0.
        """
        try:
            response = requests.post(
                f"{self.base_url}/api/generate",
                json={
                    "model": model_id,
                    "prompt": "",
                    "stream": False,
                    "keep_alive": 0,
                },
                timeout=timeout,
            )
            return response.status_code == 200
        except Exception:
            return False

    def _evict_non_realtime(self):
        deadline = time.perf_counter() + (self.eviction_deadline_ms / 1000.0)
        eviction_candidates = [
            key
            for key, meta in list(self.loaded_models.items())
            if str(meta.get("lane", "batch")).lower() != "realtime"
        ]

        for key in eviction_candidates:
            self.unload_model(key)
            if time.perf_counter() >= deadline:
                logger.warning("Router: Eviction deadline reached (%sms).", self.eviction_deadline_ms)
                break

    def load_model(self, model_id: str, lane: Optional[str] = None) -> bool:
        """
        Loads a model under GLM authority.
        Compatibility: existing callers may pass a registry key only.
        """
        model_key, manifest = self._resolve_manifest(model_id, lane)
        lane_value = str(manifest.get("lane", "batch")).lower()
        physical_model_id = str(manifest.get("id", model_id))
        footprint_mb = int(manifest.get("footprint_mb", 0) or 0)

        # Hard eviction pathway for RealTime lane requests.
        if lane_value == "realtime":
            self._evict_non_realtime()

        # CPU model path (zero VRAM).
        if footprint_mb <= 0:
            if not self._physical_load(physical_model_id):
                logger.error("Router: CPU model warmup failed for %s.", physical_model_id)
                return False

            self.loaded_models[model_key] = {
                "model_id": physical_model_id,
                "lane": lane_value,
                "target": "cpu",
            }
            self.active_models[model_key] = "cpu"
            logger.info("Router: %s active on CPU lane.", physical_model_id)
            return True

        # GPU lease request through GLM.
        if not self._request_lease(model_key=model_key, requested_mb=footprint_mb, lane=lane_value):
            logger.error("Router: Lease denied for %s.", model_key)
            return False

        if not self.verify_lease(model_key=model_key, required_mb=footprint_mb):
            logger.error("Router: Lease verification failed for %s.", model_key)
            self._release_lease(model_key)
            return False

        if not self._physical_load(physical_model_id):
            self._release_lease(model_key)
            logger.error("Router: Physical load failed for %s.", physical_model_id)
            return False

        self.loaded_models[model_key] = {
            "model_id": physical_model_id,
            "lane": lane_value,
            "target": "gpu",
            "footprint_mb": footprint_mb,
        }
        self.active_models[model_key] = "gpu"
        logger.info("Router: %s resident in VRAM.", physical_model_id)
        return True

    def unload_model(self, model_id: str):
        """Forcefully evicts a model from VRAM/CPU cache and releases GLM lease."""
        model_key = model_id
        model_meta = self.loaded_models.get(model_key)

        if model_meta is None and model_id in self.registry:
            # best-effort fallback if metadata was lost
            model_meta = {
                "model_id": str(self.registry[model_id].get("id", model_id)),
                "target": self.active_models.get(model_id, "gpu"),
                "lane": str(self.registry[model_id].get("lane", "batch")),
            }

        if model_meta is None:
            return

        physical_model_id = str(model_meta.get("model_id", model_id))
        logger.info("Router: Evicting %s from residency.", physical_model_id)
        self._physical_unload(physical_model_id)

        target = str(model_meta.get("target", self.active_models.get(model_key, "gpu"))).lower()
        if target == "gpu":
            self._release_lease(model_key)

        self.loaded_models.pop(model_key, None)
        self.active_models.pop(model_key, None)


# Backward-compatible alias for older imports.
LocalInferenceRouter = InferenceRouter

# Singleton router used across the workspace.
router = InferenceRouter()


__all__ = ["InferenceRouter", "LocalInferenceRouter", "router"]
