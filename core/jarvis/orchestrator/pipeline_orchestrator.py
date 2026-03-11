from __future__ import annotations

import logging
import queue
import threading
import time
from datetime import datetime, timezone
from typing import Any

from core.jarvis.orchestrator.dag_runner import DagRunner
from core.jarvis.orchestrator.gpu_lease import GpuLease
from core.jarvis.orchestrator.heartbeat_monitor import HeartbeatMonitor
from core.jarvis.orchestrator.node_registry import normalize_node_payload
from core.jarvis.orchestrator.prefetcher import Prefetcher
from core.jarvis.orchestrator.worker_pool import WorkerPool
from core.jarvis.umb.umb_daemon import umb

logger = logging.getLogger("Matrix_PipelineOrchestrator")


class PipelineOrchestrator:
    REQUIRED_FIELDS = ("execution_id", "ui_session_id", "heartbeat_key", "topological_order", "nodes", "edges")

    def __init__(self):
        self._queue: "queue.Queue[dict[str, Any] | None]" = queue.Queue()
        self._active = False
        self._thread: threading.Thread | None = None
        self._state_lock = threading.Lock()
        self._active_runner: DagRunner | None = None
        self._active_execution: dict[str, Any] = {}
        self._lease = GpuLease()
        self._prefetcher = Prefetcher()
        self._worker_pool = WorkerPool()
        self._heartbeat_monitor = HeartbeatMonitor(self._active_execution_snapshot, self._handle_stale_heartbeat)

    def start(self) -> None:
        if self._active:
            return
        self._active = True
        self._prefetcher.start()
        self._worker_pool.start()
        self._heartbeat_monitor.start()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="Pipeline_Orchestrator")
        self._thread.start()
        umb.log_event("PIPELINE_ORCHESTRATOR_STATUS", {"state": "online", "timestamp": time.time()})

    def stop(self) -> None:
        self._active = False
        self.cancel_active_execution(reason="orchestrator_shutdown")
        self._queue.put(None)
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None
        self._heartbeat_monitor.stop()
        self._prefetcher.stop()
        self._worker_pool.stop()
        umb.log_event("PIPELINE_ORCHESTRATOR_STATUS", {"state": "offline", "timestamp": time.time()})

    def submit_blueprint(self, blueprint: dict[str, Any]) -> tuple[bool, str]:
        prepared = self._prepare_blueprint(blueprint)
        execution_id = prepared["execution_id"]
        self.start()

        submit_ts = self._coerce_timestamp(prepared.get("submitted_at"))
        umb.create_pipeline_execution(
            execution_id,
            str(prepared.get("graph_id") or execution_id),
            str(prepared.get("ui_session_id") or ""),
            str(prepared.get("heartbeat_key") or ""),
            "queued",
            prepared,
            source=str(prepared.get("ui_context", {}).get("source") or "matrix_window"),
            submitted_at=submit_ts,
        )
        for ordinal, node_id in enumerate(prepared["topological_order"]):
            node_payload = next(node for node in prepared["nodes"] if str(node.get("id") or "") == node_id)
            umb.upsert_pipeline_node_run(
                execution_id,
                node_id,
                str(node_payload.get("template_id") or ""),
                ordinal,
                "queued",
                summary="Queued for sequential execution.",
            )

        umb.log_event(
            "PIPELINE_BLUEPRINT_QUEUED",
            {
                "execution_id": execution_id,
                "graph_id": prepared.get("graph_id"),
                "node_count": len(prepared["nodes"]),
                "edge_count": len(prepared["edges"]),
                "topological_order": list(prepared["topological_order"]),
                "timestamp": time.time(),
                "source": str(prepared.get("ui_context", {}).get("source") or "matrix_window"),
            },
        )
        umb.log_event(
            "PIPELINE_EXECUTION_STATUS",
            {"execution_id": execution_id, "status": "queued", "timestamp": time.time()},
        )
        self._queue.put(prepared)
        return True, f"Pipeline blueprint queued: {execution_id}."

    def cancel_active_execution(self, execution_id: str | None = None, reason: str = "cancelled") -> bool:
        with self._state_lock:
            runner = self._active_runner
            active = dict(self._active_execution)
        if runner is None or not active:
            return False
        active_execution_id = str(active.get("execution_id") or "")
        if execution_id and active_execution_id and execution_id != active_execution_id:
            return False

        runner.cancel(reason)
        active_context = runner.active_context() or active
        self._lease.hard_purge(str(active_context.get("model_key") or ""), reason=reason)
        umb.log_event(
            "PIPELINE_EXECUTION_CANCEL",
            {
                "execution_id": active_execution_id,
                "reason": reason,
                "timestamp": time.time(),
            },
        )
        return True

    def _loop(self) -> None:
        while self._active or not self._queue.empty():
            try:
                item = self._queue.get(timeout=0.5)
            except queue.Empty:
                continue

            if item is None:
                self._queue.task_done()
                continue

            runner = DagRunner(self._lease, self._prefetcher, worker_pool=self._worker_pool)
            with self._state_lock:
                self._active_runner = runner
                self._active_execution = {
                    "execution_id": item["execution_id"],
                    "heartbeat_key": item["heartbeat_key"],
                    "graph_id": item.get("graph_id"),
                    "ui_session_id": item.get("ui_session_id"),
                }
            try:
                runner.run(item)
            except Exception as exc:
                logger.exception("Pipeline execution fault: %s", exc)
            finally:
                with self._state_lock:
                    self._active_runner = None
                    self._active_execution = {}
                self._queue.task_done()

    def _active_execution_snapshot(self) -> dict[str, Any] | None:
        with self._state_lock:
            runner = self._active_runner
            active = dict(self._active_execution)
        if not active:
            return None
        if runner is not None:
            context = runner.active_context()
            if context:
                active.update(context)
        return active

    def _handle_stale_heartbeat(self, execution_id: str, reason: str) -> None:
        self.cancel_active_execution(execution_id=execution_id, reason=reason)

    def _prepare_blueprint(self, blueprint: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(blueprint, dict):
            raise ValueError("Pipeline blueprint payload must be a JSON object.")
        for field in self.REQUIRED_FIELDS:
            value = blueprint.get(field)
            if value in (None, ""):
                raise ValueError(f"Pipeline blueprint missing required field '{field}'.")

        nodes = [normalize_node_payload(node) for node in list(blueprint.get("nodes") or [])]
        edges = [self._normalize_edge(edge) for edge in list(blueprint.get("edges") or [])]
        order = list(blueprint.get("topological_order") or [])
        node_ids = [str(node["id"]) for node in nodes]
        computed_order = self._topological_sort(node_ids, edges)
        if order != computed_order:
            order = computed_order

        return {
            "schema_version": str(blueprint.get("schema_version") or "3.0"),
            "execution_id": str(blueprint.get("execution_id") or "").strip(),
            "graph_id": str(blueprint.get("graph_id") or blueprint.get("execution_id") or "").strip(),
            "ui_session_id": str(blueprint.get("ui_session_id") or "").strip(),
            "heartbeat_key": str(blueprint.get("heartbeat_key") or "").strip(),
            "submitted_at": blueprint.get("submitted_at") or datetime.now(timezone.utc).isoformat(),
            "topological_order": order,
            "nodes": nodes,
            "edges": edges,
            "ui_context": dict(blueprint.get("ui_context") or {}),
        }

    @staticmethod
    def _normalize_edge(edge: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(edge, dict):
            raise ValueError("Each blueprint edge must be a JSON object.")
        normalized = {
            "id": str(edge.get("id") or "").strip(),
            "source_node_id": str(edge.get("source_node_id") or "").strip(),
            "source_port_id": str(edge.get("source_port_id") or "").strip(),
            "target_node_id": str(edge.get("target_node_id") or "").strip(),
            "target_port_id": str(edge.get("target_port_id") or "").strip(),
            "port_type": str(edge.get("port_type") or "").strip(),
        }
        if not normalized["source_node_id"] or not normalized["target_node_id"]:
            raise ValueError("Each blueprint edge requires source_node_id and target_node_id.")
        if not normalized["id"]:
            normalized["id"] = (
                f"{normalized['source_node_id']}:{normalized['source_port_id']}->"
                f"{normalized['target_node_id']}:{normalized['target_port_id']}"
            )
        return normalized

    @staticmethod
    def _topological_sort(node_ids: list[str], edges: list[dict[str, Any]]) -> list[str]:
        adjacency = {node_id: [] for node_id in node_ids}
        in_degree = {node_id: 0 for node_id in node_ids}
        ordering = {node_id: index for index, node_id in enumerate(node_ids)}

        for edge in edges:
            source = edge["source_node_id"]
            target = edge["target_node_id"]
            if source not in adjacency or target not in adjacency:
                raise ValueError("Pipeline blueprint contains an edge to an unknown node.")
            adjacency[source].append(target)
            in_degree[target] += 1

        ready = sorted([node_id for node_id, degree in in_degree.items() if degree == 0], key=lambda item: ordering[item])
        ordered: list[str] = []
        while ready:
            current = ready.pop(0)
            ordered.append(current)
            for target in sorted(adjacency[current], key=lambda item: ordering[item]):
                in_degree[target] -= 1
                if in_degree[target] == 0:
                    ready.append(target)
                    ready.sort(key=lambda item: ordering[item])

        if len(ordered) != len(node_ids):
            raise ValueError("Cycle detected in pipeline blueprint.")
        return ordered

    @staticmethod
    def _coerce_timestamp(value: Any) -> float:
        if isinstance(value, (int, float)):
            return float(value)
        if isinstance(value, str) and value.strip():
            text = value.strip().replace("Z", "+00:00")
            try:
                return datetime.fromisoformat(text).timestamp()
            except ValueError:
                pass
        return time.time()


pipeline_orchestrator = PipelineOrchestrator()


__all__ = ["PipelineOrchestrator", "pipeline_orchestrator"]
