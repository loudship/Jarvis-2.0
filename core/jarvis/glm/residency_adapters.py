from __future__ import annotations

import logging
from dataclasses import asdict
from typing import TYPE_CHECKING, Any

from core.jarvis.glm.contracts import ResidencyAdapter

if TYPE_CHECKING:
    from core.jarvis.glm.inference_router import InferenceRouter, ModelResidency

logger = logging.getLogger("GLM_Residency_Adapters")


class InferenceRouterResidencyAdapter(ResidencyAdapter):
    def __init__(self, router: "InferenceRouter"):
        self.router = router

    def snapshot_state(self, model_key: str) -> dict[str, Any]:
        with self.router._lock:
            loaded_meta = dict(self.router.loaded_models.get(model_key, {}))
            residency = self.router._residencies.get(model_key)
            if residency is not None:
                loaded_meta["residency"] = self._residency_snapshot(residency)
            return loaded_meta

    def offload_to_host(self, model_key: str) -> bool:
        with self.router._lock:
            backend = str(self.router.loaded_models.get(model_key, {}).get("backend") or "")
            flux_pipeline = self.router._flux_pipeline if self.router._flux_model_key == model_key else None

        if backend != "flux_diffusers" or flux_pipeline is None:
            return False

        moved = False
        try:
            if hasattr(flux_pipeline, "to"):
                flux_pipeline.to("cpu")
                moved = True
            elif hasattr(flux_pipeline, "enable_model_cpu_offload"):
                flux_pipeline.enable_model_cpu_offload()
                moved = True
        except Exception:
            logger.debug("Router residency offload fault for %s", model_key, exc_info=True)
            moved = False

        if moved:
            self.router._empty_torch_cache()
            with self.router._lock:
                loaded_meta = dict(self.router.loaded_models.get(model_key, {}))
                loaded_meta["target"] = "cpu"
                loaded_meta["last_used_at"] = loaded_meta.get("last_used_at")
                self.router.loaded_models[model_key] = loaded_meta
                self.router.active_models[model_key] = "cpu"
        return moved

    def unload_from_gpu(self, model_key: str) -> bool:
        self.router.unload_model(model_key, release_lease=False)
        return True

    def reload_to_gpu(self, model_key: str) -> bool:
        return bool(self.router.load_model(model_key))

    def reclaimable_vram_mb(self, model_key: str) -> int:
        with self.router._lock:
            loaded_meta = dict(self.router.loaded_models.get(model_key, {}))
            residency = self.router._residencies.get(model_key)
        if loaded_meta:
            return int(loaded_meta.get("footprint_mb", 0) or 0)
        if residency is not None:
            return int(residency.estimated_vram_mb)
        return 0

    @staticmethod
    def _residency_snapshot(residency: "ModelResidency") -> dict[str, Any]:
        snapshot = asdict(residency)
        if "llama_instance" in snapshot:
            snapshot["llama_instance"] = bool(snapshot["llama_instance"])
        return snapshot
