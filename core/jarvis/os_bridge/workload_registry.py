from __future__ import annotations

import threading
from dataclasses import replace

from core.jarvis.glm.contracts import LeasePriority
from core.jarvis.os_bridge.contracts import WorkerRegistration


class WorkloadRegistry:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._workers: dict[str, WorkerRegistration] = {}

    def register_worker(
        self,
        module_id: str,
        pid: int,
        tid: int | None,
        role: str,
        priority: LeasePriority,
    ) -> WorkerRegistration:
        registration = WorkerRegistration(
            module_id=str(module_id),
            pid=int(pid),
            tid=int(tid) if tid is not None else None,
            role=str(role),
            priority=LeasePriority.coerce(priority),
        )
        with self._lock:
            self._workers[registration.module_id] = registration
        return registration

    def list_workers(self) -> list[WorkerRegistration]:
        with self._lock:
            return list(self._workers.values())

    def get_worker(self, module_id: str) -> WorkerRegistration | None:
        with self._lock:
            return self._workers.get(str(module_id))

    def best_effort_workers(self) -> list[WorkerRegistration]:
        with self._lock:
            return [item for item in self._workers.values() if item.priority == LeasePriority.BEST_EFFORT]

    def realtime_workers(self) -> list[WorkerRegistration]:
        with self._lock:
            return [item for item in self._workers.values() if item.priority == LeasePriority.REALTIME]

    def update_priority(self, module_id: str, priority: LeasePriority) -> WorkerRegistration | None:
        with self._lock:
            existing = self._workers.get(str(module_id))
            if existing is None:
                return None
            updated = replace(existing, priority=LeasePriority.coerce(priority))
            self._workers[str(module_id)] = updated
            return updated

