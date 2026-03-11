from __future__ import annotations

import copy
import json
import logging
import multiprocessing as mp
import queue
import threading
import time
from pathlib import Path
from typing import Any
from uuid import uuid4

from core.jarvis.orchestrator.gpu_lease import GpuLease
from core.jarvis.orchestrator.node_registry import get_node_definition
from core.jarvis.orchestrator.node_worker import run_node_process
from core.jarvis.orchestrator.prefetcher import Prefetcher
from core.jarvis.orchestrator.temp_cache import DEFAULT_CACHE_ROOT, TempCache
from core.jarvis.umb.umb_daemon import umb

logger = logging.getLogger("Matrix_DagRunner")


class ExecutionCancelled(RuntimeError):
    pass


class NodeProcessFailure(RuntimeError):
    def __init__(
        self,
        message: str,
        *,
        node_id: str,
        template_id: str,
        failure_kind: str,
        process_exitcode: int | None = None,
        traceback_text: str = "",
        result_payload: dict[str, Any] | None = None,
    ):
        super().__init__(str(message or f"Node {node_id} failed."))
        self.node_id = str(node_id)
        self.template_id = str(template_id)
        self.failure_kind = str(failure_kind or "worker_failed")
        self.process_exitcode = None if process_exitcode is None else int(process_exitcode)
        self.traceback_text = str(traceback_text or "")
        self.result_payload = dict(result_payload or {})

    @property
    def summary(self) -> str:
        return str(self.args[0]) if self.args else f"Node {self.node_id} failed."

    def detail_text(self) -> str:
        lines = [self.summary, f"failure_kind={self.failure_kind}"]
        if self.process_exitcode is not None:
            lines.append(f"process_exitcode={self.process_exitcode}")
        raw_error = str(self.result_payload.get("error") or "").strip()
        if raw_error and raw_error != self.summary:
            lines.append(raw_error)
        traceback_text = self.traceback_text.strip()
        if traceback_text:
            lines.append("traceback:")
            lines.append(traceback_text)
        return "\n".join(line for line in lines if line)

    @classmethod
    def from_result(cls, node_payload: dict[str, Any], result: dict[str, Any]) -> "NodeProcessFailure":
        node_id = str(node_payload.get("id") or "")
        template_id = str(node_payload.get("template_id") or "")
        error_text = str(result.get("error") or f"Node {node_id} failed.")
        return cls(
            error_text,
            node_id=node_id,
            template_id=template_id,
            failure_kind=str(result.get("failure_kind") or "worker_failed"),
            process_exitcode=result.get("process_exitcode"),
            traceback_text=str(result.get("traceback") or ""),
            result_payload=result,
        )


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
                    raise NodeProcessFailure.from_result(current_node, result)

                finished_at = float(result.get("finished_at") or time.time())
                manifests = list(result.get("outputs") or [])
                propagated_manifests = copy.deepcopy(manifests)
                ui_only_ports = self._maybe_splice_generate_image_output(
                    execution_id=execution_id,
                    ui_session_id=ui_session_id,
                    source_node=current_node,
                    manifests=manifests,
                )
                outputs_by_node[node_id] = propagated_manifests
                umb.upsert_pipeline_node_run(
                    execution_id,
                    node_id,
                    current_node["template_id"],
                    current_ordinal,
                    "succeeded",
                    summary=str(result.get("summary") or "Node completed."),
                    output_manifest=propagated_manifests,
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
                    if str(manifest.get("output_port_id") or "output") in ui_only_ports:
                        continue
                    self._emit_ui_event(
                        execution_id=execution_id,
                        ui_session_id=ui_session_id,
                        node_id=node_id,
                        manifest=manifest,
                        fallback_summary=str(result.get("summary") or "Node completed."),
                        fallback_timestamp=finished_at,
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
            status = "failed"
            failure = self._build_failure_record(exc)
            failure_summary = str(failure["summary"])
            failure_detail = str(failure["detail"])
            failure_kind = str(failure["failure_kind"])
            process_exitcode = failure.get("process_exitcode")
            traceback_text = str(failure.get("traceback") or "")

            if self._cancel_reason:
                status = "failed" if "stale_ui_heartbeat" in self._cancel_reason else "cancelled"
                failure_summary = self._cancel_reason
                failure_detail = self._cancel_reason
                failure_kind = "cancelled"
                process_exitcode = failure.get("process_exitcode")
                traceback_text = ""

            if current_node is not None:
                umb.upsert_pipeline_node_run(
                    execution_id,
                    current_node["id"],
                    current_node["template_id"],
                    current_ordinal,
                    status,
                    summary=failure_summary,
                    error=failure_detail,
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
                        "summary": failure_summary,
                        "timestamp": failed_at,
                    },
                )
                umb.log_event(
                    "PIPELINE_NODE_FAILURE_DETAIL",
                    {
                        "execution_id": execution_id,
                        "node_id": current_node["id"],
                        "template_id": current_node["template_id"],
                        "status": status,
                        "summary": failure_summary,
                        "error": failure_detail,
                        "failure_kind": failure_kind,
                        "process_exitcode": process_exitcode,
                        "traceback": traceback_text,
                        "timestamp": failed_at,
                    },
                )

            umb.update_pipeline_execution(
                execution_id,
                status=status,
                current_node_id=current_node["id"] if current_node else "",
                error=failure_summary,
                finished_at=failed_at,
            )
            umb.log_event(
                "PIPELINE_EXECUTION_STATUS",
                {
                    "execution_id": execution_id,
                    "status": status,
                    "error": failure_summary,
                    "timestamp": failed_at,
                },
            )
            logger.warning(
                "Pipeline execution %s %s at node %s: %s",
                execution_id,
                status,
                current_node["id"] if current_node else "<none>",
                failure_summary,
            )
            return {"ok": False, "execution_id": execution_id, "error": failure_summary}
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
            process_exitcode = process.exitcode
            try:
                result = result_queue.get(timeout=1.0)
            except queue.Empty:
                result = None

            if result is None:
                raise NodeProcessFailure(
                    f"Node {node_payload['id']} exited without a result payload.",
                    node_id=str(node_payload["id"]),
                    template_id=str(node_payload["template_id"]),
                    failure_kind="no_result_payload",
                    process_exitcode=process_exitcode,
                )
            if not isinstance(result, dict):
                raise NodeProcessFailure(
                    f"Node {node_payload['id']} returned an invalid result payload.",
                    node_id=str(node_payload["id"]),
                    template_id=str(node_payload["template_id"]),
                    failure_kind="invalid_result_payload",
                    process_exitcode=process_exitcode,
                )

            normalized = dict(result)
            normalized.setdefault("process_exitcode", process_exitcode)
            if not normalized.get("success") and process_exitcode not in (None, 0):
                normalized.setdefault("failure_kind", "worker_failed")
            return normalized
        finally:
            try:
                result_queue.close()
                result_queue.join_thread()
            except Exception:
                pass
            with self._active_lock:
                self._active_process = None
                self._active_context = {}

    def _maybe_splice_generate_image_output(
        self,
        *,
        execution_id: str,
        ui_session_id: str,
        source_node: dict[str, Any],
        manifests: list[dict[str, Any]],
    ) -> set[str]:
        if str(source_node.get("template_id") or "") != "omni_agent":
            return set()

        response_manifest = next(
            (item for item in manifests if str(item.get("output_port_id") or "") == "response"),
            None,
        )
        request = self._parse_generate_image_request(response_manifest)
        if request is None:
            return set()

        prompt = str(request["prompt"])
        transient_node_id = f"{source_node['id']}_flux_{uuid4().hex[:8]}"
        cache = TempCache(self.cache_root)
        prompt_manifest = cache.write_artifact(
            execution_id,
            transient_node_id,
            "prompt",
            prompt,
            "text",
            summary="Transient FLUX prompt.",
        )
        flux_node_payload = {
            "id": transient_node_id,
            "template_id": "flux_generator",
            "title": "FLUX Generator",
            "config": {},
            "runtime": get_node_definition("flux_generator").runtime_manifest(),
        }
        resolved_inputs = [
            {
                **prompt_manifest,
                "source_node_id": str(source_node.get("id") or ""),
                "source_port_id": "response",
                "target_port_id": "prompt",
                "port_type": "text",
            }
        ]

        try:
            result = self._execute_transient_node(
                execution_id=execution_id,
                ui_session_id=ui_session_id,
                node_payload=flux_node_payload,
                resolved_inputs=resolved_inputs,
            )
            if not result.get("success"):
                raise NodeProcessFailure.from_result(flux_node_payload, result)
            flux_outputs = list(result.get("outputs") or [])
            image_manifest = next(
                (item for item in flux_outputs if str(item.get("output_port_id") or "") == "image_path"),
                None,
            )
            image_path = self._read_manifest_text(image_manifest).strip()
            if not image_path:
                raise RuntimeError("Transient FLUX execution returned no image path.")
            image_file = Path(image_path).expanduser().resolve()
            image_uri = image_file.as_uri()
            markdown_text = f"![Generated Image]({image_uri})"
            rewritten_response = cache.write_artifact(
                execution_id,
                f"{str(source_node.get('id') or 'omni_agent')}_ui_{uuid4().hex[:8]}",
                "response",
                markdown_text,
                "text",
                summary="Generated image ready.",
                metadata={
                    **dict(response_manifest.get("metadata") or {}),
                    "render_as": "markdown",
                    "replace_stream_key": f"{source_node['id']}.response",
                    "generated_image_path": image_file.as_posix(),
                    "generated_image_uri": image_uri,
                    "source_action": "generate_image",
                },
            )
            self._emit_ui_event(
                execution_id=execution_id,
                ui_session_id=ui_session_id,
                node_id=str(source_node.get("id") or "omni_agent"),
                manifest=rewritten_response,
                fallback_summary="Generated image ready.",
            )
        except Exception as exc:
            logger.warning("DagRunner: image generation splice skipped for %s: %s", source_node.get("id"), exc)
            return set()

        return {"response"}

    def _emit_ui_event(
        self,
        *,
        execution_id: str,
        ui_session_id: str,
        node_id: str,
        manifest: dict[str, Any],
        fallback_summary: str = "",
        fallback_timestamp: float | None = None,
    ) -> None:
        final_metadata = dict(manifest.get("metadata") or {})
        final_metadata["event"] = "final_artifact"
        umb.append_pipeline_result(
            execution_id,
            ui_session_id,
            node_id,
            str(manifest.get("output_port_id") or "output"),
            str(manifest.get("payload_type") or "text"),
            str(manifest.get("file_path") or ""),
            summary=str(manifest.get("summary") or fallback_summary or ""),
            metadata=final_metadata,
            timestamp=float(manifest.get("timestamp") or fallback_timestamp or time.time()),
        )

    def _execute_transient_node(
        self,
        *,
        execution_id: str,
        ui_session_id: str,
        node_payload: dict[str, Any],
        resolved_inputs: list[dict[str, Any]],
    ) -> dict[str, Any]:
        definition = get_node_definition(str(node_payload.get("template_id") or ""))
        active_gpu = definition.device_preference.lower() == "gpu"
        node_id = str(node_payload.get("id") or "")
        if active_gpu and not self.lease.acquire(execution_id, node_id, definition.model_key, timeout=30.0):
            raise RuntimeError(f"Timed out waiting for GPU lease for {node_id}.")

        try:
            return self._spawn_node_process(
                execution_id=execution_id,
                ui_session_id=ui_session_id,
                node_payload=node_payload,
                resolved_inputs=resolved_inputs,
                timeout_sec=int(definition.timeout_sec),
                next_node=None,
            )
        finally:
            if active_gpu:
                self.lease.hard_purge(definition.model_key, reason="node_exit")
                self.lease.release(execution_id, node_id)

    @staticmethod
    def _parse_generate_image_request(manifest: dict[str, Any] | None) -> dict[str, str] | None:
        if not manifest:
            return None
        raw_text = DagRunner._read_manifest_text(manifest).strip()
        if not raw_text:
            return None
        try:
            payload = json.loads(raw_text)
        except Exception:
            return None
        if not isinstance(payload, dict):
            return None
        if set(payload.keys()) != {"action", "prompt"}:
            return None
        if str(payload.get("action") or "") != "generate_image":
            return None
        prompt = str(payload.get("prompt") or "").strip()
        if not prompt:
            return None
        return {"action": "generate_image", "prompt": prompt}

    @staticmethod
    def _read_manifest_text(manifest: dict[str, Any] | None) -> str:
        if not manifest:
            return ""
        file_path = str(manifest.get("file_path") or "").strip()
        if not file_path:
            return ""
        try:
            return Path(file_path).read_text(encoding="utf-8")
        except Exception:
            return ""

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
    def _build_failure_record(exc: Exception) -> dict[str, Any]:
        if isinstance(exc, NodeProcessFailure):
            return {
                "summary": exc.summary,
                "detail": exc.detail_text(),
                "failure_kind": exc.failure_kind,
                "process_exitcode": exc.process_exitcode,
                "traceback": exc.traceback_text,
            }
        if isinstance(exc, TimeoutError):
            summary = str(exc) or "Node execution timed out."
            return {
                "summary": summary,
                "detail": f"{summary}\nfailure_kind=timeout",
                "failure_kind": "timeout",
                "process_exitcode": None,
                "traceback": "",
            }
        if isinstance(exc, ExecutionCancelled):
            summary = str(exc) or "cancelled"
            return {
                "summary": summary,
                "detail": f"{summary}\nfailure_kind=cancelled",
                "failure_kind": "cancelled",
                "process_exitcode": None,
                "traceback": "",
            }
        summary = str(exc) or exc.__class__.__name__
        return {
            "summary": summary,
            "detail": f"{summary}\nfailure_kind=runner_exception",
            "failure_kind": "runner_exception",
            "process_exitcode": None,
            "traceback": "",
        }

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


__all__ = ["DagRunner", "ExecutionCancelled", "NodeProcessFailure"]
