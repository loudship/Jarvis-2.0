from __future__ import annotations

import logging
import queue
import threading
import time
from pathlib import Path
from typing import Any

from core.jarvis.umb.umb_daemon import umb

logger = logging.getLogger("Matrix_Prefetcher")


class Prefetcher:
    def __init__(self):
        self._queue: "queue.Queue[dict[str, Any]]" = queue.Queue()
        self._active = False
        self._thread: threading.Thread | None = None
        self._stage_lock = threading.Lock()
        self._staged: dict[str, dict[str, Any]] = {}

    def start(self) -> None:
        if self._active:
            return
        self._active = True
        self._thread = threading.Thread(target=self._loop, daemon=True, name="Pipeline_Prefetcher")
        self._thread.start()

    def stop(self) -> None:
        self._active = False
        self._queue.put({})
        if self._thread is not None:
            self._thread.join(timeout=1.5)
            self._thread = None

    def request_prefetch(
        self,
        prefetch_key: str,
        *,
        execution_id: str,
        node_id: str,
        prefetch_paths: tuple[str, ...] = (),
        metadata: dict[str, Any] | None = None,
    ) -> None:
        if not prefetch_key:
            return
        self._queue.put(
            {
                "prefetch_key": prefetch_key,
                "execution_id": execution_id,
                "node_id": node_id,
                "prefetch_paths": tuple(prefetch_paths),
                "metadata": dict(metadata or {}),
            }
        )

    def get_stage(self, prefetch_key: str) -> dict[str, Any] | None:
        with self._stage_lock:
            stage = self._staged.get(prefetch_key)
            return dict(stage) if stage else None

    def _loop(self) -> None:
        while self._active or not self._queue.empty():
            try:
                request = self._queue.get(timeout=0.5)
            except queue.Empty:
                continue

            try:
                if not request:
                    continue
                self._process_request(request)
            finally:
                self._queue.task_done()

    def _process_request(self, request: dict[str, Any]) -> None:
        prefetch_key = str(request.get("prefetch_key") or "")
        if not prefetch_key:
            return

        warmed_bytes = 0
        warmed_paths: list[str] = []
        for raw_path in tuple(request.get("prefetch_paths") or ()):
            path = Path(raw_path)
            if not path.exists() or not path.is_file():
                continue
            warmed_bytes += self._warm_file(path)
            warmed_paths.append(str(path))

        stage = {
            "prefetch_key": prefetch_key,
            "execution_id": str(request.get("execution_id") or ""),
            "node_id": str(request.get("node_id") or ""),
            "warmed_paths": warmed_paths,
            "warmed_bytes": warmed_bytes,
            "metadata": dict(request.get("metadata") or {}),
            "timestamp": time.time(),
        }
        with self._stage_lock:
            self._staged[prefetch_key] = stage

        umb.log_event("PIPELINE_PREFETCH_READY", stage)

    @staticmethod
    def _warm_file(path: Path) -> int:
        total = 0
        with path.open("rb") as handle:
            while True:
                chunk = handle.read(8 * 1024 * 1024)
                if not chunk:
                    break
                total += len(chunk)
        return total


__all__ = ["Prefetcher"]
