from __future__ import annotations

import logging
import threading

from core.jarvis.glm.contracts import LeasePriority
from core.jarvis.os_bridge.context_hook import GlobalContextHook
from core.jarvis.os_bridge.contracts import ForegroundAppContext
from core.jarvis.os_bridge.foreground_classifier import ForegroundClassifier
from core.jarvis.os_bridge.qos_controller import QoSController
from core.jarvis.os_bridge.workload_registry import WorkloadRegistry
from core.jarvis.umb import events
from core.jarvis.umb.umb_daemon import umb

logger = logging.getLogger("OS_Symbiosis")


class OSSymbiosisService:
    def __init__(
        self,
        hook: GlobalContextHook | None = None,
        classifier: ForegroundClassifier | None = None,
        qos_controller: QoSController | None = None,
        workload_registry: WorkloadRegistry | None = None,
    ) -> None:
        self.classifier = classifier or ForegroundClassifier()
        self.qos_controller = qos_controller or QoSController()
        self.workload_registry = workload_registry or WorkloadRegistry()
        self.hook = hook or GlobalContextHook(classifier=self.classifier)
        self.hook.subscribe(self._handle_foreground_change)
        self._lock = threading.RLock()
        self._last_context: ForegroundAppContext | None = None
        self._demoted_module_ids: set[str] = set()

    def start(self) -> None:
        self.hook.start()

    def stop(self) -> None:
        self.hook.stop()

    def register_worker(self, module_id: str, pid: int, tid: int | None, role: str, priority: LeasePriority) -> None:
        self.workload_registry.register_worker(
            module_id=module_id,
            pid=pid,
            tid=tid,
            role=role,
            priority=LeasePriority.coerce(priority),
        )

    def _handle_foreground_change(self, context: ForegroundAppContext) -> None:
        with self._lock:
            self._last_context = context
        umb.append_journal_event(
            stream="os",
            event_type=events.OS_FOREGROUND_CHANGED,
            aggregate_id=str(context.pid),
            payload={
                "hwnd": int(context.hwnd),
                "pid": int(context.pid),
                "exe_path": context.exe_path,
                "exe_name": context.exe_name,
                "window_title": context.window_title,
                "profile": context.profile,
                "heavy_3d": bool(context.heavy_3d),
                "detected_at": float(context.detected_at),
            },
        )

        if context.heavy_3d:
            self._apply_background_policies(context)
        else:
            self._revert_background_policies(context)

    def _apply_background_policies(self, context: ForegroundAppContext) -> None:
        for worker in self.workload_registry.best_effort_workers():
            decision = self.qos_controller.apply_background_policy(
                pid=worker.pid,
                tid=worker.tid,
                reason=f"foreground_heavy_3d:{context.exe_name}",
            )
            self._demoted_module_ids.add(worker.module_id)
            umb.append_journal_event(
                stream="os",
                event_type=events.OS_QOS_APPLIED,
                aggregate_id=worker.module_id,
                payload={
                    "module_id": worker.module_id,
                    "pid": worker.pid,
                    "tid": worker.tid,
                    "role": worker.role,
                    "priority": worker.priority.value,
                    "ecoqos_enabled": decision.ecoqos_enabled,
                    "memory_priority": decision.memory_priority,
                    "background_lane": decision.background_lane,
                    "reason": decision.reason,
                },
            )

    def _revert_background_policies(self, context: ForegroundAppContext) -> None:
        for module_id in list(self._demoted_module_ids):
            worker = self.workload_registry.get_worker(module_id)
            if worker is None:
                self._demoted_module_ids.discard(module_id)
                continue
            decision = self.qos_controller.revert_policy(
                pid=worker.pid,
                tid=worker.tid,
                reason=f"foreground_relaxed:{context.exe_name}",
            )
            umb.append_journal_event(
                stream="os",
                event_type=events.OS_QOS_REVERTED,
                aggregate_id=worker.module_id,
                payload={
                    "module_id": worker.module_id,
                    "pid": worker.pid,
                    "tid": worker.tid,
                    "role": worker.role,
                    "priority": worker.priority.value,
                    "ecoqos_enabled": decision.ecoqos_enabled,
                    "memory_priority": decision.memory_priority,
                    "background_lane": decision.background_lane,
                    "reason": decision.reason,
                },
            )
            self._demoted_module_ids.discard(module_id)
