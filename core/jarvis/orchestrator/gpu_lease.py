from __future__ import annotations

import importlib
import logging
import threading
import time
from typing import Any

from core.jarvis.glm.inference_router import router
from core.jarvis.umb.umb_daemon import umb

logger = logging.getLogger("Matrix_GpuLease")


class GpuLease:
    def __init__(self):
        self._lock = threading.Lock()
        self._state_lock = threading.Lock()
        self._owner: dict[str, Any] | None = None

    def acquire(self, execution_id: str, node_id: str, model_key: str, timeout: float = 30.0) -> bool:
        ok = self._lock.acquire(timeout=max(0.1, float(timeout)))
        if not ok:
            return False
        with self._state_lock:
            self._owner = {
                "execution_id": execution_id,
                "node_id": node_id,
                "model_key": model_key,
                "acquired_at": time.time(),
            }
        umb.log_event(
            "PIPELINE_GPU_LEASE",
            {
                "state": "acquired",
                "execution_id": execution_id,
                "node_id": node_id,
                "model_key": model_key,
                "timestamp": time.time(),
            },
        )
        return True

    def release(self, execution_id: str, node_id: str) -> None:
        with self._state_lock:
            owner = dict(self._owner or {})
            self._owner = None
        if self._lock.locked():
            self._lock.release()
        umb.log_event(
            "PIPELINE_GPU_LEASE",
            {
                "state": "released",
                "execution_id": execution_id,
                "node_id": node_id,
                "model_key": owner.get("model_key", ""),
                "timestamp": time.time(),
            },
        )

    def owner(self) -> dict[str, Any] | None:
        with self._state_lock:
            return dict(self._owner) if self._owner else None

    def hard_purge(self, model_key: str | None = None, reason: str = "") -> None:
        targets = []
        if model_key:
            targets.append(str(model_key))
        for loaded_key in list(getattr(router, "loaded_models", {}).keys()):
            if loaded_key not in targets:
                targets.append(loaded_key)

        for target in targets:
            try:
                router.unload_model(target)
            except Exception as exc:
                logger.debug("GPU purge unload fault for %s: %s", target, exc)

        self._empty_torch_cache()
        umb.log_event(
            "PIPELINE_GPU_PURGE",
            {
                "model_key": model_key or "",
                "reason": reason or "unspecified",
                "timestamp": time.time(),
            },
        )

    @staticmethod
    def _empty_torch_cache() -> None:
        try:
            torch = importlib.import_module("torch")
            cuda = getattr(torch, "cuda", None)
            if cuda is not None and hasattr(cuda, "empty_cache"):
                cuda.empty_cache()
        except Exception:
            logger.debug("torch.cuda.empty_cache unavailable during purge.")


__all__ = ["GpuLease"]
