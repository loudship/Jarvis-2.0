from __future__ import annotations

import multiprocessing as mp
import queue
import threading
import time
from typing import Any

from core.jarvis.orchestrator.gpu_lease import GpuLease
from core.jarvis.orchestrator.node_registry import get_node_definition
from core.jarvis.orchestrator.node_worker import run_node_process
from core.jarvis.orchestrator.prefetcher import Prefetcher
from core.jarvis.orchestrator.temp_cache import DEFAULT_CACHE_ROOT
from core.jarvis.umb.umb_daemon import umb


class ExecutionCancelled(RuntimeError):
    pass


class DagRunner:
    def __init__(self, lease: GpuLease, prefetcher: Prefetcher, cache_root: str = str(DEFAULT_CACHE_ROOT)):
        self.lease = lease
        self.prefetcher = prefetcher
        self.cache_root = cache_root
        self._cancel_reason = ""
        self._active_lock = threading.Lock()
        self._active_process = None
        self._active_context: dict[str, Any] = {}

    def cancel(self, reason: str) -> None:
        self._cancel_reason = str(reason or "cancelled")
        with self._active_lock:
            process = self._active_process
        if process is not None and process.is_alive():
            self._terminate_process(process)

    def active_context(self) -> dict[str, Any] | None:
        with self._active_lock:
            return dict(self._active_context) if self._active_context else None

    def run(self, blueprint: dict[str, Any]) -> dict[str, Any]:
        self._cancel_reason = ""
        prepared = self._prepare_blueprint(blueprint)
        execution_id = prepared["execution_id"]
        ui_session_id = prepared["ui_session_id"]
        nodes_by_id = {node["id"]: node for node in prepared["nodes"]}
        incoming_edges = self._incoming_edge_map(prepared["edges"])
        outputs_by_node: dict[str, list[dict[str, Any]]] = {}
        current_node: dict[str, Any] | None = None
        current_ordinal = -1
        node_started_at = 0.0

        umb.update_pipeline_execution(execution_id, status="running", started_at=time.time())
        umb.log_event(
            "PIPELINE_EXECUTION_STATUS",
            {"execution_id": execution_id, "status": "running", "timestamp": time.time()},
        )

        try:
            for current_ordinal, node_id in enumerate(prepared["topological_order"]):
                self._raise_if_cancelled()
                current_node = nodes_by_id[node_id]
                definition = get_node_definition(current_node["template_id"])
                node_started_at = time.time()
                umb.update_pipeline_execution(execution_id, status="running", current_node_id=node_id)
                umb.upsert_pipeline_node_run(
                    execution_id,
                    node_id,
                    current_node["template_id"],
                    current_ordinal,
                    "running",
                    summary=f"Executing {current_node['title']}.",
                    started_at=node_started_at,
                )
                umb.log_event(
                    "PIPELINE_NODE_STATUS",
                    {
                        "execution_id": execution_id,
                        "node_id": node_id,
                        "status": "running",
                        "template_id": current_node["template_id"],
                        "timestamp": node_started_at,
                    },
                )

                resolved_inputs = self._resolve_inputs(node_id, incoming_edges, outputs_by_node)
                active_gpu = definition.device_preference.lower() == "gpu"
                if active_gpu:
                    if not self.lease.acquire(execution_id, node_id, definition.model_key, timeout=30.0):
                        raise RuntimeError(f"Timed out waiting for GPU lease for {node_id}.")

                try:
                    next_node = self._next_node(prepared, current_ordinal, nodes_by_id)
                    result = self._spawn_node_process(
                        execution_id=execution_id,
                        ui_session_id=ui_session_id,
                        node_payload=current_node,
                        resolved_inputs=resolved_inputs,
                        timeout_sec=int(definition.timeout_sec),
                        next_node=next_node,
                    )
                finally:
                    if active_gpu:
                        self.lease.hard_purge(definition.model_key, reason="node_exit")
                        self.lease.release(execution_id, node_id)

                if not result.get("success"):
                    raise RuntimeError(str(result.get("error") or f"Node {node_id} failed."))

                manifests = list(result.get("outputs") or [])
                outputs_by_node[node_id] = manifests
                finished_at = float(result.get("finished_at") or time.time())
                umb.upsert_pipeline_node_run(
                    execution_id,
                    node_id,
                    current_node["template_id"],
                    current_ordinal,
                    "succeeded",
                    summary=str(result.get("summary") or "Node completed."),
                    output_manifest=manifests,
                    started_at=node_started_at,
                    finished_at=finished_at,
                )
                umb.log_event(
                    "PIPELINE_NODE_STATUS",
                    {
                        "execution_id": execution_id,
                        "node_id": node_id,
                        "status": "succeeded",
                        "template_id": current_node["template_id"],
                        "summary": str(result.get("summary") or "Node completed."),
                        "timestamp": finished_at,
                    },
                )
                for manifest in manifests:
                    final_metadata = dict(manifest.get("metadata") or {})
                    final_metadata["event"] = "final_artifact"
                    umb.append_pipeline_result(
                        execution_id,
                        ui_session_id,
                        node_id,
                        str(manifest.get("output_port_id") or "output"),
                        str(manifest.get("payload_type") or "text"),
                        str(manifest.get("file_path") or ""),
                        summary=str(manifest.get("summary") or result.get("summary") or ""),
                        metadata=final_metadata,
                        timestamp=float(manifest.get("timestamp") or finished_at),
                    )

            finished_at = time.time()
            umb.update_pipeline_execution(
                execution_id,
                status="succeeded",
                current_node_id="",
                finished_at=finished_at,
            )
            umb.log_event(
                "PIPELINE_EXECUTION_STATUS",
                {"execution_id": execution_id, "status": "succeeded", "timestamp": finished_at},
            )
            return {"ok": True, "execution_id": execution_id}
        except Exception as exc:
            failed_at = time.time()
            failure_reason = str(exc)
            status = "failed"
            if self._cancel_reason:
                status = "failed" if "stale_ui_heartbeat" in self._cancel_reason else "cancelled"
                failure_reason = self._cancel_reason

            if current_node is not None:
                umb.upsert_pipeline_node_run(
                    execution_id,
                    current_node["id"],
                    current_node["template_id"],
                    current_ordinal,
                    status,
                    summary=failure_reason,
                    error=failure_reason,
                    started_at=node_started_at or None,
                    finished_at=failed_at,
                )
                umb.log_event(
                    "PIPELINE_NODE_STATUS",
                    {
                        "execution_id": execution_id,
                        "node_id": current_node["id"],
                        "status": status,
                        "template_id": current_node["template_id"],
                        "summary": failure_reason,
                        "timestamp": failed_at,
                    },
                )

            umb.update_pipeline_execution(
                execution_id,
                status=status,
                current_node_id=current_node["id"] if current_node else "",
                error=failure_reason,
                finished_at=failed_at,
            )
            umb.log_event(
                "PIPELINE_EXECUTION_STATUS",
                {
                    "execution_id": execution_id,
                    "status": status,
                    "error": failure_reason,
                    "timestamp": failed_at,
                },
            )
            return {"ok": False, "execution_id": execution_id, "error": failure_reason}
        finally:
            with self._active_lock:
                self._active_process = None
                self._active_context = {}

    def _prepare_blueprint(self, blueprint: dict[str, Any]) -> dict[str, Any]:
        nodes = list(blueprint.get("nodes") or [])
        edges = list(blueprint.get("edges") or [])
        order = list(blueprint.get("topological_order") or [])
        if not nodes:
            raise ValueError("Pipeline blueprint contains no nodes.")
        if not order:
            raise ValueError("Pipeline blueprint is missing topological_order.")

        node_ids = [str(node.get("id") or "") for node in nodes]
        if len(node_ids) != len(set(node_ids)):
            raise ValueError("Pipeline blueprint contains duplicate node ids.")

        computed_order = self._topological_sort(node_ids, edges)
        return {
            **blueprint,
            "topological_order": computed_order,
            "nodes": nodes,
            "edges": edges,
        }

    def _incoming_edge_map(self, edges: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
        incoming: dict[str, list[dict[str, Any]]] = {}
        for edge in edges:
            incoming.setdefault(str(edge.get("target_node_id") or ""), []).append(edge)
        return incoming

    def _resolve_inputs(
        self,
        node_id: str,
        incoming_edges: dict[str, list[dict[str, Any]]],
        outputs_by_node: dict[str, list[dict[str, Any]]],
    ) -> list[dict[str, Any]]:
        resolved: list[dict[str, Any]] = []
        for edge in incoming_edges.get(node_id, []):
            source_outputs = outputs_by_node.get(str(edge.get("source_node_id") or ""), [])
            manifest = next(
                (item for item in source_outputs if str(item.get("output_port_id") or "") == str(edge.get("source_port_id") or "")),
                None,
            )
            if manifest is None and source_outputs:
                manifest = source_outputs[0]
            if manifest is None:
                raise RuntimeError(f"Missing upstream output for node {node_id}.")
            resolved.append(
                {
                    **manifest,
                    "source_node_id": str(edge.get("source_node_id") or ""),
                    "source_port_id": str(edge.get("source_port_id") or ""),
                    "target_port_id": str(edge.get("target_port_id") or ""),
                    "port_type": str(edge.get("port_type") or ""),
                }
            )
        return resolved

    def _next_node(
        self,
        blueprint: dict[str, Any],
        ordinal: int,
        nodes_by_id: dict[str, dict[str, Any]],
    ) -> dict[str, Any] | None:
        if ordinal + 1 >= len(blueprint["topological_order"]):
            return None
        next_id = blueprint["topological_order"][ordinal + 1]
        return nodes_by_id.get(next_id)

    def _spawn_node_process(
        self,
        *,
        execution_id: str,
        ui_session_id: str,
        node_payload: dict[str, Any],
        resolved_inputs: list[dict[str, Any]],
        timeout_sec: int,
        next_node: dict[str, Any] | None,
    ) -> dict[str, Any]:
        context = mp.get_context("spawn")
        result_queue = context.Queue(maxsize=1)
        process = context.Process(
            target=run_node_process,
            name=f"PipelineNode_{node_payload['id']}",
            kwargs={
                "result_queue": result_queue,
                "execution_id": execution_id,
                "ui_session_id": ui_session_id,
                "node_payload": node_payload,
                "resolved_inputs": resolved_inputs,
                "cache_root": self.cache_root,
            },
        )
        with self._active_lock:
            self._active_process = process
            definition = get_node_definition(node_payload["template_id"])
            self._active_context = {
                "execution_id": execution_id,
                "node_id": node_payload["id"],
                "template_id": node_payload["template_id"],
                "model_key": definition.model_key,
            }

        process.start()
        if next_node is not None:
            next_definition = get_node_definition(next_node["template_id"])
            self.prefetcher.request_prefetch(
                next_definition.prefetch_key,
                execution_id=execution_id,
                node_id=next_node["id"],
                prefetch_paths=tuple(next_definition.prefetch_paths),
                metadata={"template_id": next_node["template_id"]},
            )

        deadline = time.time() + max(5, int(timeout_sec))
        try:
            while process.is_alive():
                if self._cancel_reason:
                    self._terminate_process(process)
                    raise ExecutionCancelled(self._cancel_reason)
                if time.time() > deadline:
                    self._terminate_process(process)
                    raise TimeoutError(f"Node {node_payload['id']} exceeded timeout {timeout_sec}s.")
                process.join(timeout=0.2)

            process.join(timeout=0.2)
            try:
                result = result_queue.get(timeout=1.0)
            except queue.Empty:
                result = None

            if result is None:
                raise RuntimeError(f"Node {node_payload['id']} exited without a result payload.")
            return result
        finally:
            try:
                result_queue.close()
                result_queue.join_thread()
            except Exception:
                pass
            with self._active_lock:
                self._active_process = None
                self._active_context = {}

    @staticmethod
    def _terminate_process(process) -> None:
        if process is None:
            return
        if process.is_alive():
            process.terminate()
            process.join(timeout=1.5)
        if process.is_alive() and hasattr(process, "kill"):
            process.kill()
            process.join(timeout=1.0)

    def _raise_if_cancelled(self) -> None:
        if self._cancel_reason:
            raise ExecutionCancelled(self._cancel_reason)

    @staticmethod
    def _topological_sort(node_ids: list[str], edges: list[dict[str, Any]]) -> list[str]:
        adjacency = {node_id: [] for node_id in node_ids}
        in_degree = {node_id: 0 for node_id in node_ids}
        ordering = {node_id: index for index, node_id in enumerate(node_ids)}

        for edge in edges:
            source = str(edge.get("source_node_id") or "")
            target = str(edge.get("target_node_id") or "")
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


__all__ = ["DagRunner", "ExecutionCancelled"]
