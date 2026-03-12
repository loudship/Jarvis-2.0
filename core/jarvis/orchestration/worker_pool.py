from __future__ import annotations

import multiprocessing as mp
import os
import queue
import threading
import time
from collections.abc import Mapping
from dataclasses import asdict
from typing import Any

from core.jarvis.glm.contracts import LeasePriority
from core.jarvis.orchestration.contracts import (
    WorkerCommand,
    WorkerControlEvent,
    WorkerDescriptor,
    WorkerEventEnvelope,
    WorkerEventKind,
    WorkerExecutionRequest,
    WorkerExecutionResult,
    WorkerState,
    default_pool_size,
)
from core.jarvis.os_bridge.affinity_manager import affinity
from core.jarvis.umb import events
from core.jarvis.umb.umb_daemon import attach_worker_transport, detach_worker_transport, umb

DEFAULT_WORKER_CACHE_ROOT = r"C:\Jarvis\cache\dag_workers"
ORCHESTRATION_STREAM = "orchestration"
_SHARED_POOL: "WorkerPool | None" = None
_SHARED_POOL_LOCK = threading.Lock()


class WorkerUmbTransport:
    def __init__(self, worker_id: str, event_queue) -> None:
        self.worker_id = str(worker_id)
        self.event_queue = event_queue

    def append_journal_event(
        self,
        stream: str,
        event_type: str,
        aggregate_id: str,
        payload: Mapping[str, Any],
        *,
        causation_id: str | None = None,
        correlation_id: str | None = None,
    ) -> int:
        self.event_queue.put(
            WorkerEventEnvelope(
                kind=WorkerEventKind.JOURNAL,
                worker_id=self.worker_id,
                payload={
                    "stream": str(stream),
                    "event_type": str(event_type),
                    "aggregate_id": str(aggregate_id),
                    "payload": dict(payload),
                    "causation_id": causation_id,
                    "correlation_id": correlation_id,
                },
            )
        )
        return 0

    def append_pipeline_result(
        self,
        execution_id: str,
        ui_session_id: str,
        node_id: str,
        output_port_id: str,
        payload_type: str,
        file_path: str,
        *,
        summary: str = "",
        metadata: Any | None = None,
        timestamp: float | None = None,
    ) -> None:
        self.event_queue.put(
            WorkerEventEnvelope(
                kind=WorkerEventKind.PIPELINE_RESULT,
                worker_id=self.worker_id,
                payload={
                    "execution_id": str(execution_id),
                    "ui_session_id": str(ui_session_id),
                    "node_id": str(node_id),
                    "output_port_id": str(output_port_id),
                    "payload_type": str(payload_type),
                    "file_path": str(file_path),
                    "summary": str(summary),
                    "metadata": metadata,
                    "timestamp": float(timestamp if timestamp is not None else time.time()),
                },
            )
        )

    def log_event(self, event_type: str, data: Any) -> int:
        payload = data if isinstance(data, dict) else {"message": data}
        aggregate_id = str(payload.get("module_id") or payload.get("execution_id") or event_type)
        return self.append_journal_event(
            stream=str(event_type).split(".", 1)[0] if "." in str(event_type) else "system",
            event_type=str(event_type),
            aggregate_id=aggregate_id,
            payload=payload,
        )


def _persistent_worker_main(worker_id: str, request_queue, result_queue, event_queue, cancelled_requests) -> None:
    from core.jarvis.orchestrator.node_worker import run_node_process

    transport = WorkerUmbTransport(worker_id=worker_id, event_queue=event_queue)
    attach_worker_transport(transport)
    try:
        try:
            affinity.enforce_thread_background()
        except Exception:
            pass

        transport.append_journal_event(
            stream=ORCHESTRATION_STREAM,
            event_type=events.ORCH_WORKER_STARTED,
            aggregate_id=worker_id,
            payload={"worker_id": worker_id, "pid": os.getpid(), "state": WorkerState.STARTING.value},
        )
        event_queue.put(
            WorkerEventEnvelope(
                kind=WorkerEventKind.CONTROL,
                worker_id=worker_id,
                payload=asdict(
                    WorkerControlEvent(
                        worker_id=worker_id,
                        pid=os.getpid(),
                        state=WorkerState.IDLE,
                    )
                ),
            )
        )

        while True:
            message = request_queue.get()
            if not isinstance(message, dict):
                continue
            command = WorkerCommand(str(message.get("command") or WorkerCommand.EXECUTE.value))
            if command == WorkerCommand.STOP:
                break

            raw_request = message.get("request") or {}
            request = WorkerExecutionRequest(**dict(raw_request))
            cancel_reason = str(cancelled_requests.get(request.request_id) or "").strip()
            if cancel_reason:
                result_queue.put(
                    WorkerExecutionResult(
                        request_id=request.request_id,
                        worker_id=worker_id,
                        payload={
                            "success": False,
                            "error": cancel_reason,
                            "failure_kind": "cancelled",
                            "started_at": float(request.submitted_at),
                            "finished_at": time.time(),
                            "process_exitcode": -1,
                        },
                        process_exitcode=-1,
                    )
                )
                event_queue.put(
                    WorkerEventEnvelope(
                        kind=WorkerEventKind.CONTROL,
                        worker_id=worker_id,
                        payload=asdict(
                            WorkerControlEvent(
                                worker_id=worker_id,
                                pid=os.getpid(),
                                state=WorkerState.IDLE,
                            )
                        ),
                    )
                )
                continue
            event_queue.put(
                WorkerEventEnvelope(
                    kind=WorkerEventKind.CONTROL,
                    worker_id=worker_id,
                    payload=asdict(
                        WorkerControlEvent(
                            worker_id=worker_id,
                            pid=os.getpid(),
                            state=WorkerState.BUSY,
                            request_id=request.request_id,
                        )
                    ),
                )
            )
            local_result_queue: queue.SimpleQueue[dict[str, Any]] = queue.SimpleQueue()
            run_node_process(
                local_result_queue,
                execution_id=request.execution_id,
                ui_session_id=request.ui_session_id,
                node_payload=request.node_payload,
                resolved_inputs=request.resolved_inputs,
                cache_root=request.cache_root,
            )
            payload = local_result_queue.get()
            result_queue.put(
                WorkerExecutionResult(
                    request_id=request.request_id,
                    worker_id=worker_id,
                    payload=payload if isinstance(payload, dict) else None,
                    process_exitcode=int(payload.get("process_exitcode", 0)) if isinstance(payload, dict) else 0,
                )
            )
            event_queue.put(
                WorkerEventEnvelope(
                    kind=WorkerEventKind.CONTROL,
                    worker_id=worker_id,
                    payload=asdict(
                        WorkerControlEvent(
                            worker_id=worker_id,
                            pid=os.getpid(),
                            state=WorkerState.IDLE,
                        )
                    ),
                )
            )
    finally:
        try:
            transport.append_journal_event(
                stream=ORCHESTRATION_STREAM,
                event_type=events.ORCH_WORKER_STOPPED,
                aggregate_id=worker_id,
                payload={"worker_id": worker_id, "pid": os.getpid(), "state": WorkerState.STOPPED.value},
            )
            event_queue.put(
                WorkerEventEnvelope(
                    kind=WorkerEventKind.CONTROL,
                    worker_id=worker_id,
                    payload=asdict(
                        WorkerControlEvent(
                            worker_id=worker_id,
                            pid=os.getpid(),
                            state=WorkerState.STOPPED,
                        )
                    ),
                )
            )
        except Exception:
            pass
        detach_worker_transport()


class WorkerPool:
    def __init__(
        self,
        *,
        worker_count: int | None = None,
        cache_root: str = DEFAULT_WORKER_CACHE_ROOT,
        symbiosis_service: Any | None = None,
    ) -> None:
        self.cache_root = str(cache_root)
        self.worker_count = int(worker_count if worker_count is not None else default_pool_size())
        self.symbiosis_service = symbiosis_service
        self._ctx = mp.get_context("spawn")
        self._manager = None
        self._cancelled_requests = None
        self._request_queue = None
        self._result_queue = None
        self._event_queue = None
        self._started = False
        self._stopping = False
        self._lock = threading.RLock()
        self._result_condition = threading.Condition(self._lock)
        self._result_thread: threading.Thread | None = None
        self._event_thread: threading.Thread | None = None
        self._workers: dict[str, Any] = {}
        self._descriptors: dict[str, WorkerDescriptor] = {}
        self._worker_slots: dict[str, int] = {}
        self._request_to_worker: dict[str, str] = {}
        self._request_meta: dict[str, dict[str, Any]] = {}
        self._completed_results: dict[str, WorkerExecutionResult] = {}

    def start(self) -> None:
        with self._lock:
            if self._started:
                return
            self._stopping = False
            self._manager = self._ctx.Manager()
            self._cancelled_requests = self._manager.dict()
            self._request_queue = self._ctx.Queue()
            self._result_queue = self._ctx.Queue()
            self._event_queue = self._ctx.Queue()
            self._started = True
            self._result_thread = threading.Thread(target=self._result_loop, daemon=True, name="WorkerPool_Results")
            self._event_thread = threading.Thread(target=self._event_loop, daemon=True, name="WorkerPool_Events")
            self._result_thread.start()
            self._event_thread.start()
            for index in range(self.worker_count):
                self._spawn_worker_locked(index)

        umb.append_journal_event(
            stream=ORCHESTRATION_STREAM,
            event_type=events.ORCH_POOL_ONLINE,
            aggregate_id="worker_pool",
            payload={"worker_count": self.worker_count, "cache_root": self.cache_root},
        )

    def stop(self, timeout_s: float = 5.0) -> None:
        with self._lock:
            if not self._started:
                return
            self._stopping = True
            request_queue = self._request_queue
            workers = list(self._workers.values())

        if request_queue is not None:
            for _ in workers:
                request_queue.put({"command": WorkerCommand.STOP.value})

        deadline = time.time() + max(0.5, float(timeout_s))
        for process in workers:
            remaining = max(0.1, deadline - time.time())
            try:
                process.join(timeout=remaining)
            except Exception:
                pass
            if process.is_alive():
                self._terminate_process(process)

        with self._lock:
            self._started = False
            self._workers.clear()
            self._descriptors.clear()
            self._worker_slots.clear()
            self._request_to_worker.clear()
            self._request_meta.clear()
            self._completed_results.clear()
            result_thread = self._result_thread
            event_thread = self._event_thread
            self._result_thread = None
            self._event_thread = None
            manager = self._manager
            self._manager = None
            self._cancelled_requests = None
            queues = (self._request_queue, self._result_queue, self._event_queue)
            self._request_queue = None
            self._result_queue = None
            self._event_queue = None
            self._result_condition.notify_all()

        for thread in (result_thread, event_thread):
            if thread is not None and thread.is_alive():
                thread.join(timeout=1.0)

        for ipc_queue in queues:
            if ipc_queue is None:
                continue
            try:
                ipc_queue.close()
                ipc_queue.join_thread()
            except Exception:
                pass
        if manager is not None:
            try:
                manager.shutdown()
            except Exception:
                pass

        umb.append_journal_event(
            stream=ORCHESTRATION_STREAM,
            event_type=events.ORCH_POOL_OFFLINE,
            aggregate_id="worker_pool",
            payload={"worker_count": self.worker_count},
        )

    def execute_node(
        self,
        *,
        execution_id: str,
        ui_session_id: str,
        node_payload: dict[str, Any],
        resolved_inputs: list[dict[str, Any]],
        timeout_sec: int,
        cache_root: str,
        request_id: str,
    ) -> dict[str, Any] | None:
        self.start()
        request = WorkerExecutionRequest(
            request_id=str(request_id),
            execution_id=str(execution_id),
            ui_session_id=str(ui_session_id),
            node_payload=dict(node_payload or {}),
            resolved_inputs=list(resolved_inputs or []),
            cache_root=str(cache_root),
            timeout_sec=int(timeout_sec),
        )
        with self._lock:
            self._request_meta[request.request_id] = {
                "execution_id": request.execution_id,
                "node_id": str(request.node_payload.get("id") or ""),
                "template_id": str(request.node_payload.get("template_id") or ""),
                "submitted_at": request.submitted_at,
            }
            self._completed_results.pop(request.request_id, None)
            request_queue = self._request_queue

        if request_queue is None:
            raise RuntimeError("Worker pool is offline.")

        request_queue.put({"command": WorkerCommand.EXECUTE.value, "request": asdict(request)})
        deadline = time.time() + max(5, int(timeout_sec))

        with self._result_condition:
            while request.request_id not in self._completed_results:
                remaining = deadline - time.time()
                if remaining <= 0:
                    break
                self._result_condition.wait(timeout=min(0.25, remaining))

            result = self._completed_results.pop(request.request_id, None)

        if result is None:
            self.cancel(request.request_id, reason=f"timeout:{timeout_sec}s")
            raise TimeoutError(f"Node {request.node_payload.get('id')} exceeded timeout {timeout_sec}s.")

        with self._lock:
            meta = self._request_meta.setdefault(request.request_id, {})
            meta["last_process_exitcode"] = result.process_exitcode

        return dict(result.payload) if isinstance(result.payload, dict) else None

    def cancel(self, request_id: str, reason: str = "cancelled") -> bool:
        with self._lock:
            normalized = str(request_id or "").strip()
            if not normalized:
                return False
            worker_id = self._request_to_worker.get(normalized, "")
            process = self._workers.get(worker_id) if worker_id else None
            meta = dict(self._request_meta.get(normalized) or {})
            cancelled_requests = self._cancelled_requests
            if cancelled_requests is not None:
                cancelled_requests[normalized] = str(reason)
            if normalized not in self._completed_results:
                self._completed_results[normalized] = WorkerExecutionResult(
                    request_id=normalized,
                    worker_id=worker_id or "",
                    payload={
                        "success": False,
                        "error": str(reason),
                        "failure_kind": "cancelled",
                        "started_at": float(meta.get("submitted_at") or time.time()),
                        "finished_at": time.time(),
                        "process_exitcode": -1,
                    },
                    process_exitcode=-1,
                )
            self._result_condition.notify_all()

        umb.append_journal_event(
            stream=ORCHESTRATION_STREAM,
            event_type=events.ORCH_WORKER_CANCELLED,
            aggregate_id=normalized,
            payload={
                "request_id": normalized,
                "worker_id": worker_id,
                "reason": str(reason),
                "execution_id": str(meta.get("execution_id") or ""),
                "node_id": str(meta.get("node_id") or ""),
            },
        )

        if process is not None and process.is_alive():
            self._terminate_process(process)
            self._respawn_worker(worker_id)
        return True

    def describe_request(self, request_id: str) -> dict[str, Any]:
        with self._lock:
            worker_id = self._request_to_worker.get(str(request_id or ""), "")
            descriptor = self._descriptors.get(worker_id)
            result = self._completed_results.get(str(request_id or ""))
            process = self._workers.get(worker_id)
            meta = dict(self._request_meta.get(str(request_id or "")) or {})
            return {
                "worker_id": worker_id,
                "pid": int(descriptor.pid) if descriptor is not None else 0,
                "state": descriptor.state.value if descriptor is not None else "",
                "process": process,
                "process_exitcode": result.process_exitcode if result is not None else meta.get("last_process_exitcode"),
            }

    def describe_workers(self) -> list[dict[str, Any]]:
        with self._lock:
            descriptors = sorted(self._descriptors.values(), key=lambda descriptor: int(descriptor.worker_index))
            return [
                {
                    "worker_id": str(descriptor.worker_id),
                    "worker_index": int(descriptor.worker_index),
                    "pid": int(descriptor.pid or 0),
                    "state": descriptor.state.value,
                    "active_request_id": str(descriptor.active_request_id or ""),
                    "started_at": float(descriptor.started_at),
                    "last_event_at": float(descriptor.last_event_at),
                }
                for descriptor in descriptors
            ]

    def _spawn_worker_locked(self, index: int, worker_id: str | None = None) -> None:
        request_queue = self._request_queue
        result_queue = self._result_queue
        event_queue = self._event_queue
        if request_queue is None or result_queue is None or event_queue is None:
            raise RuntimeError("Worker pool queues are not initialized.")
        cancelled_requests = self._cancelled_requests
        if cancelled_requests is None:
            raise RuntimeError("Worker pool cancellation map is not initialized.")

        worker_key = str(worker_id or f"warm-worker-{index}")
        previous_flag = os.environ.get("JARVIS_WORKER_POOL_CHILD")
        os.environ["JARVIS_WORKER_POOL_CHILD"] = "1"
        process = self._ctx.Process(
            target=_persistent_worker_main,
            name=f"JarvisWarmWorker_{index}",
            args=(worker_key, request_queue, result_queue, event_queue, cancelled_requests),
        )
        try:
            process.start()
        finally:
            if previous_flag is None:
                os.environ.pop("JARVIS_WORKER_POOL_CHILD", None)
            else:
                os.environ["JARVIS_WORKER_POOL_CHILD"] = previous_flag

        descriptor = WorkerDescriptor(
            worker_id=worker_key,
            worker_index=int(index),
            pid=int(process.pid or 0),
            state=WorkerState.STARTING,
        )
        self._workers[worker_key] = process
        self._descriptors[worker_key] = descriptor
        self._worker_slots[worker_key] = int(index)

        if process.pid:
            try:
                affinity.restrict_worker_pool_process(int(process.pid))
            except Exception:
                pass
            if self.symbiosis_service is not None:
                try:
                    self.symbiosis_service.register_worker(
                        module_id=worker_key,
                        pid=int(process.pid),
                        tid=None,
                        role="dag_worker",
                        priority=LeasePriority.BEST_EFFORT,
                    )
                except Exception:
                    pass

    def _respawn_worker(self, worker_id: str) -> None:
        with self._lock:
            if self._stopping or not self._started:
                return
            index = int(self._worker_slots.get(str(worker_id), len(self._worker_slots)))
            self._workers.pop(str(worker_id), None)
            self._descriptors.pop(str(worker_id), None)
            self._spawn_worker_locked(index, worker_id=str(worker_id))

    def _result_loop(self) -> None:
        while True:
            with self._lock:
                if not self._started and self._stopping:
                    break
                result_queue = self._result_queue
            if result_queue is None:
                break
            try:
                envelope = result_queue.get(timeout=0.25)
            except queue.Empty:
                continue
            if not isinstance(envelope, WorkerExecutionResult):
                continue
            cancelled_requests = self._cancelled_requests
            if cancelled_requests is not None:
                try:
                    cancelled_requests.pop(envelope.request_id, None)
                except Exception:
                    pass
            with self._result_condition:
                self._completed_results[envelope.request_id] = envelope
                self._result_condition.notify_all()

    def _event_loop(self) -> None:
        while True:
            with self._lock:
                if not self._started and self._stopping:
                    break
                event_queue = self._event_queue
            if event_queue is None:
                break
            try:
                envelope = event_queue.get(timeout=0.25)
            except queue.Empty:
                continue
            if not isinstance(envelope, WorkerEventEnvelope):
                continue
            if envelope.kind == WorkerEventKind.CONTROL:
                self._handle_control_event(envelope)
            elif envelope.kind == WorkerEventKind.JOURNAL:
                payload = dict(envelope.payload)
                umb.append_journal_event(
                    stream=str(payload.get("stream") or ORCHESTRATION_STREAM),
                    event_type=str(payload.get("event_type") or events.ORCH_NODE_FAILED),
                    aggregate_id=str(payload.get("aggregate_id") or envelope.worker_id),
                    payload=dict(payload.get("payload") or {}),
                    causation_id=payload.get("causation_id"),
                    correlation_id=payload.get("correlation_id"),
                )
            elif envelope.kind == WorkerEventKind.PIPELINE_RESULT:
                payload = dict(envelope.payload)
                umb.append_pipeline_result(
                    str(payload.get("execution_id") or ""),
                    str(payload.get("ui_session_id") or ""),
                    str(payload.get("node_id") or ""),
                    str(payload.get("output_port_id") or "output"),
                    str(payload.get("payload_type") or "text"),
                    str(payload.get("file_path") or ""),
                    summary=str(payload.get("summary") or ""),
                    metadata=payload.get("metadata"),
                    timestamp=float(payload.get("timestamp") or time.time()),
                )

    def _handle_control_event(self, envelope: WorkerEventEnvelope) -> None:
        payload = dict(envelope.payload)
        raw_state = payload.get("state")
        state = raw_state if isinstance(raw_state, WorkerState) else WorkerState(str(raw_state or WorkerState.FAILED.value))
        worker_id = str(payload.get("worker_id") or envelope.worker_id)
        request_id = str(payload.get("request_id") or "")
        with self._lock:
            descriptor = self._descriptors.get(worker_id)
            if descriptor is None:
                descriptor = WorkerDescriptor(worker_id=worker_id, worker_index=0)
                self._descriptors[worker_id] = descriptor
            descriptor.pid = int(payload.get("pid") or descriptor.pid or 0)
            descriptor.state = state
            descriptor.active_request_id = request_id if state == WorkerState.BUSY else ""
            descriptor.last_event_at = float(payload.get("timestamp") or time.time())
            if request_id:
                self._request_to_worker[request_id] = worker_id

        event_type = {
            WorkerState.IDLE: events.ORCH_WORKER_IDLE,
            WorkerState.BUSY: events.ORCH_WORKER_BUSY,
            WorkerState.STOPPED: events.ORCH_WORKER_STOPPED,
            WorkerState.STARTING: events.ORCH_WORKER_STARTED,
        }.get(state, events.ORCH_WORKER_STOPPED)
        umb.append_journal_event(
            stream=ORCHESTRATION_STREAM,
            event_type=event_type,
            aggregate_id=worker_id,
            payload={
                "worker_id": worker_id,
                "pid": int(payload.get("pid") or 0),
                "state": state.value,
                "request_id": request_id,
            },
        )

    @staticmethod
    def _terminate_process(process) -> None:
        try:
            if process is not None and process.is_alive():
                process.terminate()
                process.join(timeout=1.0)
        except Exception:
            pass
        try:
            if process is not None and process.is_alive() and hasattr(process, "kill"):
                process.kill()
                process.join(timeout=1.0)
        except Exception:
            pass


def get_shared_worker_pool(cache_root: str = DEFAULT_WORKER_CACHE_ROOT) -> WorkerPool:
    global _SHARED_POOL
    with _SHARED_POOL_LOCK:
        if _SHARED_POOL is None:
            _SHARED_POOL = WorkerPool(cache_root=cache_root)
        return _SHARED_POOL


__all__ = ["DEFAULT_WORKER_CACHE_ROOT", "WorkerPool", "WorkerUmbTransport", "get_shared_worker_pool"]
