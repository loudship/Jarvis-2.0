from __future__ import annotations

import json
import logging
import queue
import threading
import time
from datetime import datetime, timezone
from typing import Any

from core.jarvis.orchestrator.dag_runner import DagRunner
from core.jarvis.orchestrator.gpu_lease import GpuLease
from core.jarvis.orchestrator.heartbeat_monitor import HeartbeatMonitor
from core.jarvis.orchestrator.node_registry import get_node_definition, normalize_node_payload
from core.jarvis.orchestrator.prefetcher import Prefetcher
from core.jarvis.ui.matrix.runtime_state_store import persist_blueprint_state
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
        self._heartbeat_monitor = HeartbeatMonitor(self._active_execution_snapshot, self._handle_stale_heartbeat)

    def start(self) -> None:
        if self._active:
            return
        self._active = True
        self._prefetcher.start()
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

    def update_blueprint(self, payload: dict[str, Any]) -> tuple[bool, str]:
        if not isinstance(payload, dict):
            raise ValueError("Blueprint delta payload must be a JSON object.")

        graph_id = str(payload.get("graph_id") or "").strip()
        source_execution_id = str(payload.get("source_execution_id") or "").strip()
        delta_manifest = payload.get("delta_manifest")
        if not graph_id:
            raise ValueError("Blueprint delta requires graph_id.")
        if not isinstance(delta_manifest, dict):
            raise ValueError("Blueprint delta requires a delta_manifest object.")

        base_execution_id, base_blueprint, execution_row = self._load_blueprint_record(graph_id, source_execution_id)
        updated_blueprint = self._apply_blueprint_delta(base_blueprint, delta_manifest)
        updated_blueprint["graph_id"] = graph_id
        updated_blueprint["execution_id"] = str(updated_blueprint.get("execution_id") or base_execution_id)
        updated_blueprint["ui_session_id"] = str(
            payload.get("ui_session_id")
            or updated_blueprint.get("ui_session_id")
            or execution_row.get("ui_session_id")
            or ""
        )
        updated_blueprint["heartbeat_key"] = str(
            updated_blueprint.get("heartbeat_key") or execution_row.get("heartbeat_key") or ""
        )
        updated_blueprint["submitted_at"] = updated_blueprint.get("submitted_at") or datetime.now(timezone.utc).isoformat()
        ui_context = dict(updated_blueprint.get("ui_context") or {})
        ui_context["graph_id"] = graph_id
        ui_context["source_execution_id"] = source_execution_id or base_execution_id
        updated_blueprint["ui_context"] = ui_context

        umb.update_pipeline_blueprint(
            base_execution_id,
            graph_id=graph_id,
            blueprint=updated_blueprint,
            ui_session_id=str(payload.get("ui_session_id") or execution_row.get("ui_session_id") or ""),
            heartbeat_key=str(updated_blueprint.get("heartbeat_key") or execution_row.get("heartbeat_key") or ""),
            source=str(payload.get("source") or execution_row.get("source") or "matrix_frontend"),
        )
        persist_blueprint_state(graph_id, updated_blueprint, source_execution_id=source_execution_id or base_execution_id)
        return True, f"Blueprint layout updated for {graph_id}."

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

            runner = DagRunner(self._lease, self._prefetcher)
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
        recursive_node_ids = {
            str(node["id"])
            for node in nodes
            if bool(get_node_definition(str(node.get("template_id") or "")).recursive_compatible)
        }
        computed_order = self._topological_sort(node_ids, edges, recursive_node_ids=recursive_node_ids)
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

    @classmethod
    def _topological_sort(
        cls,
        node_ids: list[str],
        edges: list[dict[str, Any]],
        *,
        recursive_node_ids: set[str] | None = None,
    ) -> list[str]:
        remaining_edges = list(edges)
        recursive_targets = set(recursive_node_ids or set())

        while True:
            adjacency = {node_id: [] for node_id in node_ids}
            in_degree = {node_id: 0 for node_id in node_ids}
            ordering = {node_id: index for index, node_id in enumerate(node_ids)}

            for edge in remaining_edges:
                source = edge["source_node_id"]
                target = edge["target_node_id"]
                if source not in adjacency or target not in adjacency:
                    raise ValueError("Pipeline blueprint contains an edge to an unknown node.")
                adjacency[source].append(target)
                in_degree[target] += 1

            ready = sorted(
                [node_id for node_id, degree in in_degree.items() if degree == 0],
                key=lambda item: ordering[item],
            )
            ordered: list[str] = []

            while ready:
                current = ready.pop(0)
                ordered.append(current)
                for target in sorted(adjacency[current], key=lambda item: ordering[item]):
                    in_degree[target] -= 1
                    if in_degree[target] == 0:
                        ready.append(target)
                        ready.sort(key=lambda item: ordering[item])

            if len(ordered) == len(node_ids):
                return ordered

            cyclic_nodes = set(node_ids) - set(ordered)
            removable_edge_ids = {
                str(edge["id"])
                for edge in remaining_edges
                if edge["source_node_id"] in cyclic_nodes
                and edge["target_node_id"] in cyclic_nodes
                and edge["target_node_id"] in recursive_targets
            }
            if not removable_edge_ids:
                raise ValueError("Cycle detected in pipeline blueprint.")
            remaining_edges = [edge for edge in remaining_edges if str(edge["id"]) not in removable_edge_ids]

    def _load_blueprint_record(
        self,
        graph_id: str,
        source_execution_id: str,
    ) -> tuple[str, dict[str, Any], dict[str, Any]]:
        queries = []
        if source_execution_id:
            queries.append(
                (
                    """
                    SELECT execution_id, graph_id, ui_session_id, heartbeat_key, source, blueprint_json
                    FROM pipeline_executions
                    WHERE execution_id = ?
                    LIMIT 1
                    """,
                    (source_execution_id,),
                )
            )
        queries.append(
            (
                """
                SELECT execution_id, graph_id, ui_session_id, heartbeat_key, source, blueprint_json
                FROM pipeline_executions
                WHERE graph_id = ?
                ORDER BY updated_at DESC
                LIMIT 1
                """,
                (graph_id,),
            )
        )

        for query, params in queries:
            rows = umb.execute_read(query, params)
            if not rows:
                continue
            row = rows[0]
            blueprint = row["blueprint_json"]
            if isinstance(blueprint, str):
                try:
                    payload = json.loads(blueprint)
                except Exception as exc:
                    raise ValueError(f"Stored blueprint for {graph_id} is invalid: {exc}") from exc
            else:
                payload = dict(blueprint or {})
            if not isinstance(payload, dict):
                raise ValueError(f"Stored blueprint for {graph_id} is invalid.")
            return str(row["execution_id"] or ""), payload, dict(row)

        raise ValueError(f"No stored pipeline blueprint found for graph_id '{graph_id}'.")

    def _apply_blueprint_delta(self, base_blueprint: dict[str, Any], delta_manifest: dict[str, Any]) -> dict[str, Any]:
        nodes_by_id = {
            str(node.get("id") or ""): normalize_node_payload(node)
            for node in list(base_blueprint.get("nodes") or [])
            if isinstance(node, dict) and str(node.get("id") or "").strip()
        }
        edges_by_id = {
            str(edge.get("id") or ""): self._normalize_edge(edge)
            for edge in list(base_blueprint.get("edges") or [])
            if isinstance(edge, dict) and str(edge.get("id") or "").strip()
        }

        deleted_nodes = {str(node_id).strip() for node_id in list(delta_manifest.get("deleted_nodes") or []) if str(node_id).strip()}
        for node_id in deleted_nodes:
            nodes_by_id.pop(node_id, None)
        if deleted_nodes:
            edges_by_id = {
                edge_id: edge
                for edge_id, edge in edges_by_id.items()
                if edge["source_node_id"] not in deleted_nodes and edge["target_node_id"] not in deleted_nodes
            }

        for node_payload in list(delta_manifest.get("created_nodes") or []):
            if not isinstance(node_payload, dict):
                continue
            normalized = normalize_node_payload(node_payload)
            nodes_by_id[str(normalized["id"])] = normalized

        for node_payload in list(delta_manifest.get("updated_nodes") or []):
            if not isinstance(node_payload, dict):
                continue
            normalized = normalize_node_payload(node_payload)
            nodes_by_id[str(normalized["id"])] = normalized

        for update in list(delta_manifest.get("updated_edges") or []):
            if not isinstance(update, dict):
                continue
            operation = str(update.get("op") or "").strip().lower()
            if operation == "delete":
                edge_id = str(update.get("edge_id") or "").strip()
                if edge_id:
                    edges_by_id.pop(edge_id, None)
                continue
            edge_payload = update.get("edge")
            if operation != "upsert" or not isinstance(edge_payload, dict):
                continue
            normalized = self._normalize_edge(edge_payload)
            edges_by_id[str(normalized["id"])] = normalized

        edges_by_id = {
            edge_id: edge
            for edge_id, edge in edges_by_id.items()
            if edge["source_node_id"] in nodes_by_id and edge["target_node_id"] in nodes_by_id
        }
        node_ids = list(nodes_by_id.keys())
        recursive_node_ids = {
            node_id
            for node_id, node in nodes_by_id.items()
            if bool(get_node_definition(str(node.get("template_id") or "")).recursive_compatible)
        }
        topological_order = self._topological_sort(node_ids, list(edges_by_id.values()), recursive_node_ids=recursive_node_ids)
        return {
            "schema_version": str(base_blueprint.get("schema_version") or "3.0"),
            "execution_id": str(base_blueprint.get("execution_id") or ""),
            "graph_id": str(base_blueprint.get("graph_id") or ""),
            "ui_session_id": str(base_blueprint.get("ui_session_id") or ""),
            "heartbeat_key": str(base_blueprint.get("heartbeat_key") or ""),
            "submitted_at": base_blueprint.get("submitted_at") or datetime.now(timezone.utc).isoformat(),
            "topological_order": topological_order,
            "nodes": [nodes_by_id[node_id] for node_id in topological_order],
            "edges": list(edges_by_id.values()),
            "ui_context": dict(base_blueprint.get("ui_context") or {}),
        }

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
