from __future__ import annotations

import json
import logging
import queue
import threading
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Callable
from uuid import uuid4

from core.jarvis.orchestration.worker_pool import DEFAULT_WORKER_CACHE_ROOT, get_shared_worker_pool
from core.jarvis.orchestrator.temp_cache import TempCache
from core.jarvis.os_bridge.contracts import ForegroundAppContext
from core.jarvis.umb import events
from core.jarvis.umb.umb_daemon import umb

logger = logging.getLogger("Anticipatory_Engine")

DEFAULT_RULES_PATH = Path(__file__).with_name("anticipatory_rules.json")
DEFAULT_UI_SESSION_ID = "anticipatory_engine"
DEFAULT_HIGH_FOCUS_EXECUTABLES = frozenset(
    {"code.exe", "codium.exe", "devenv.exe", "pycharm64.exe", "idea64.exe", "unrealeditor.exe", "unrealengine.exe", "uefn.exe"}
)
DEFAULT_HIGH_FOCUS_TOKENS = ("unreal", "visual studio", "jetbrains", "code")


class _SafeFormatDict(dict):
    def __missing__(self, key: str) -> str:
        return ""


class AnticipatoryRuleCancelled(RuntimeError):
    def __init__(self, reason: str, execution_id: str = "", node_id: str = "") -> None:
        super().__init__(str(reason or "cancelled"))
        self.reason = str(reason or "cancelled")
        self.execution_id = str(execution_id or "")
        self.node_id = str(node_id or "")


class AnticipatoryEngine:
    def __init__(
        self,
        *,
        context_source: Any | None = None,
        worker_pool: Any,
        workspace_root: str = "C:/Jarvis/workspace",
        cache_root: str = DEFAULT_WORKER_CACHE_ROOT,
        debounce_s: float = 20.0,
        high_focus_executables: set[str] | frozenset[str] | tuple[str, ...] | None = None,
        rules_path: str | Path | None = None,
        rules_manifest: Mapping[str, Any] | None = None,
        glm_manager: Any | None = None,
        index_manifest_callback: Callable[[dict[str, Any]], Mapping[str, Any]] | None = None,
        host_ram_prewarm_callback: Callable[[str, Mapping[str, Any]], Mapping[str, Any] | None] | None = None,
        gpu_prewarm_callback: Callable[[str, Mapping[str, Any]], Mapping[str, Any] | None] | None = None,
        evict_callback: Callable[[str, Mapping[str, Any] | None, int], Mapping[str, Any] | None] | None = None,
        time_fn: Callable[[], float] = time.time,
    ) -> None:
        self.worker_pool = worker_pool
        self.workspace_root = str(workspace_root)
        self.cache_root = str(cache_root)
        self.debounce_s = max(1.0, float(debounce_s))
        self.rules_path = Path(rules_path or DEFAULT_RULES_PATH)
        self.glm_manager = glm_manager
        self._time_fn = time_fn
        self._index_manifest_callback = index_manifest_callback or self._index_manifest
        self._host_ram_prewarm_callback = host_ram_prewarm_callback or self._prewarm_host_ram
        self._gpu_prewarm_callback = gpu_prewarm_callback or self._prewarm_gpu_model
        self._evict_callback = evict_callback or self._execute_emergency_evict
        self._high_focus_executables = {
            str(item).strip().lower() for item in (high_focus_executables or DEFAULT_HIGH_FOCUS_EXECUTABLES) if str(item).strip()
        }
        self._rules = self._compile_rules(dict(rules_manifest or self._load_rules_manifest(self.rules_path)))
        self._lock = threading.RLock()
        self._queue: "queue.Queue[dict[str, Any] | None]" = queue.Queue()
        self._thread: threading.Thread | None = None
        self._active = False
        self._rule_state = {
            str(rule["rule_id"]): {"inflight": False, "paused": False, "active_execution_id": "", "last_triggered_at": 0.0, "last_trigger_key": ""}
            for rule in self._rules
        }
        self._active_executions: dict[str, dict[str, Any]] = {}
        if context_source is not None and hasattr(context_source, "subscribe"):
            context_source.subscribe(self._handle_foreground_change)

    def start(self) -> None:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._active = True
            self._thread = threading.Thread(target=self._run, daemon=True, name="Anticipatory_Engine")
            self._thread.start()

    def stop(self, timeout_s: float = 2.0) -> None:
        with self._lock:
            self._active = False
            thread = self._thread
        self._queue.put(None)
        if thread is not None and thread.is_alive():
            thread.join(timeout=max(0.1, float(timeout_s)))

    def pause_rule(self, rule_id: str) -> bool:
        normalized = str(rule_id or "").strip()
        if not normalized:
            return False
        with self._lock:
            state = self._rule_state.get(normalized)
            if state is None:
                return False
            state["paused"] = True
        return True

    def resume_rule(self, rule_id: str) -> bool:
        normalized = str(rule_id or "").strip()
        if not normalized:
            return False
        with self._lock:
            state = self._rule_state.get(normalized)
            if state is None:
                return False
            state["paused"] = False
        return True

    def trigger_rule(self, rule_id: str, trigger_payload: Mapping[str, Any] | None = None) -> bool:
        normalized = str(rule_id or "").strip()
        if not normalized:
            return False
        rule = next((candidate for candidate in self._rules if str(candidate.get("rule_id") or "") == normalized), None)
        if rule is None:
            return False
        self.start()
        self.resume_rule(normalized)
        payload = dict(trigger_payload or {})
        payload.setdefault("workspace_root", self.workspace_root)
        payload.setdefault("source", "manual_trigger")
        return self._schedule(
            rule,
            {"kind": "manual_trigger"},
            payload,
            f"manual:{normalized}:{uuid4().hex}",
        )

    def cancel_execution(self, execution_id: str, reason: str = "cancelled") -> bool:
        normalized = str(execution_id or "").strip()
        if not normalized:
            return False
        with self._lock:
            active = dict(self._active_executions.get(normalized) or {})
        request_id = str(active.get("request_id") or "").strip()
        if not request_id:
            return False
        cancelled = bool(self.worker_pool.cancel(request_id, reason=str(reason or "cancelled")))
        if not cancelled:
            return False
        finished_at = float(self._time_fn())
        node_id = str(active.get("node_id") or "")
        template_id = str(active.get("template_id") or "")
        if node_id:
            umb.upsert_pipeline_node_run(
                normalized,
                node_id,
                template_id,
                int(active.get("ordinal") or 0),
                "cancelled",
                summary=str(reason or "cancelled"),
                error=str(reason or "cancelled"),
                started_at=active.get("started_at"),
                finished_at=finished_at,
            )
        umb.update_pipeline_execution(
            normalized,
            status="cancelled",
            current_node_id=node_id or None,
            error=str(reason or "cancelled"),
            finished_at=finished_at,
        )
        self._flush_umb()
        return True

    def resolve_rule_context(self, execution_id: str) -> dict[str, Any]:
        normalized = str(execution_id or "").strip()
        if not normalized:
            return {}
        with self._lock:
            active = self._active_executions.get(normalized)
            if active:
                return dict(active)
        try:
            rows = umb.execute_read(
                """
                SELECT blueprint_json
                FROM pipeline_executions
                WHERE execution_id = ?
                LIMIT 1
                """,
                (normalized,),
            )
        except Exception:
            return {}
        if not rows:
            return {}
        try:
            blueprint = json.loads(str(rows[0]["blueprint_json"] or "{}"))
        except Exception:
            return {}
        ui_context = dict(blueprint.get("ui_context") or {})
        return {
            "rule_id": str(ui_context.get("rule_id") or ""),
            "trigger_payload": dict(ui_context.get("trigger_payload") or {}),
            "execution_id": normalized,
        }

    def handle_idle_state(self, idle_seconds: float, *, cpu_utilization: float | None = None) -> bool:
        payload = {
            "workspace_root": self.workspace_root,
            "idle_seconds": max(0.0, float(idle_seconds or 0.0)),
            "cpu_utilization": float(cpu_utilization or 0.0),
            "source": "idle_duration",
        }
        matched = False
        for rule in self._rules:
            for trigger in rule["triggers"]:
                if trigger["kind"] == "idle_duration" and payload["idle_seconds"] >= float(trigger.get("idle_seconds_gte", 0.0) or 0.0):
                    matched = self._schedule(rule, trigger, payload, f"idle:{int(payload['idle_seconds'])}") or matched
        return matched

    def handle_watchdog_pressure(
        self,
        *,
        non_jarvis_vram_mb: int,
        reason: str = "watchdog_non_jarvis_vram",
        sample: Mapping[str, Any] | None = None,
    ) -> bool:
        payload = {
            "workspace_root": self.workspace_root,
            "non_jarvis_vram_mb": max(0, int(non_jarvis_vram_mb or 0)),
            "reason": str(reason or "watchdog_non_jarvis_vram"),
            "sample": dict(sample or {}),
        }
        matched = False
        for rule in self._rules:
            for trigger in rule["triggers"]:
                if trigger["kind"] == "watchdog_non_jarvis_vram_mb" and payload["non_jarvis_vram_mb"] >= int(trigger.get("threshold_mb", 0) or 0):
                    matched = self._schedule(rule, trigger, payload, f"watchdog:{payload['non_jarvis_vram_mb']}", immediate=True) or matched
        return matched

    def handle_watchdog_signal(
        self,
        *,
        local_usage_mb: int,
        jarvis_usage_mb: int,
        reason: str = "watchdog_signal",
        sample: Mapping[str, Any] | None = None,
    ) -> bool:
        return self.handle_watchdog_pressure(
            non_jarvis_vram_mb=max(0, int(local_usage_mb or 0) - int(jarvis_usage_mb or 0)),
            reason=reason,
            sample=sample,
        )

    def _run(self) -> None:
        while True:
            item = self._queue.get()
            if item is None:
                with self._lock:
                    if not self._active:
                        self._queue.task_done()
                        break
                self._queue.task_done()
                continue
            rule_id = str((item or {}).get("rule", {}).get("rule_id") or "")
            try:
                self._execute_job(item)
            except Exception:
                logger.exception("Anticipatory rule fault.")
            finally:
                self._finish_rule(rule_id)
                self._queue.task_done()

    def _handle_foreground_change(self, context: ForegroundAppContext) -> None:
        payload = self._context_payload(context)
        for rule in self._rules:
            for trigger in rule["triggers"]:
                if trigger["kind"] == "foreground_executable" and self._matches_foreground(rule, trigger, context):
                    self._schedule(rule, trigger, payload, self._trigger_key(rule, context))

    def _schedule(
        self,
        rule: Mapping[str, Any],
        trigger: Mapping[str, Any],
        payload: Mapping[str, Any],
        trigger_key: str,
        *,
        immediate: bool = False,
    ) -> bool:
        if not self._begin_rule(rule, payload, trigger_key):
            return False
        item = {
            "rule": dict(rule),
            "trigger": dict(trigger),
            "trigger_payload": dict(payload),
            "request_id": f"{str(rule.get('rule_id') or 'anticipatory')}-{uuid4().hex[:12]}",
        }
        if immediate:
            try:
                self._execute_job(item)
            finally:
                self._finish_rule(str(rule.get("rule_id") or ""))
        else:
            self._queue.put(item)
        return True

    def _begin_rule(self, rule: Mapping[str, Any], payload: Mapping[str, Any], trigger_key: str) -> bool:
        rule_id = str(rule.get("rule_id") or "")
        with self._lock:
            if not self._active:
                return False
            state = self._rule_state.setdefault(rule_id, {"inflight": False, "paused": False, "active_execution_id": "", "last_triggered_at": 0.0, "last_trigger_key": ""})
            if bool(state.get("paused")):
                self._emit_skip(rule, payload, "manually_paused")
                return False
            if bool(state["inflight"]):
                self._emit_skip(rule, payload, "refresh_inflight")
                return False
            debounce = max(1.0, float(rule.get("debounce_seconds") or self.debounce_s))
            now = float(self._time_fn())
            if str(state["last_trigger_key"] or "") == trigger_key and (now - float(state["last_triggered_at"] or 0.0)) < debounce:
                self._emit_skip(rule, payload, "debounced")
                return False
            state["inflight"] = True
            state["last_triggered_at"] = now
            state["last_trigger_key"] = trigger_key
        return True

    def _finish_rule(self, rule_id: str) -> None:
        if not rule_id:
            return
        with self._lock:
            state = self._rule_state.setdefault(rule_id, {"inflight": False, "paused": False, "active_execution_id": "", "last_triggered_at": 0.0, "last_trigger_key": ""})
            state["inflight"] = False
            state["active_execution_id"] = ""

    def _emit_skip(self, rule: Mapping[str, Any], payload: Mapping[str, Any], reason: str) -> None:
        if str(rule.get("rule_id") or "") == "librarian_context_refresh":
            umb.append_journal_event(
                stream="orchestration",
                event_type=events.ORCH_CONTEXT_REFRESH_SKIPPED,
                aggregate_id=str(payload.get("pid") or rule.get("rule_id") or "anticipatory"),
                payload={
                    "exe_name": str(payload.get("exe_name") or ""),
                    "window_title": str(payload.get("window_title") or ""),
                    "reason": str(reason),
                    "detected_at": float(payload.get("detected_at") or self._time_fn()),
                },
            )
            return
        umb.append_journal_event(
            stream="orchestration",
            event_type=events.ORCH_RULE_SKIPPED,
            aggregate_id=str(rule.get("rule_id") or "anticipatory"),
            payload={"rule_id": str(rule.get("rule_id") or ""), "reason": str(reason), "trigger_payload": dict(payload)},
        )

    def _execute_job(self, item: Mapping[str, Any]) -> None:
        rule = dict(item.get("rule") or {})
        payload = dict(item.get("trigger_payload") or {})
        request_id = str(item.get("request_id") or f"{rule.get('rule_id')}-{uuid4().hex[:12]}")
        action_results: dict[str, dict[str, Any]] = {}
        if str(rule.get("rule_id") or "") != "librarian_context_refresh":
            umb.append_journal_event(
                stream="orchestration",
                event_type=events.ORCH_RULE_TRIGGERED,
                aggregate_id=request_id,
                payload={
                    "rule_id": str(rule.get("rule_id") or ""),
                    "request_id": request_id,
                    "priority": str(rule.get("priority") or ""),
                    "trigger_payload": payload,
                },
            )
        try:
            for action in list(rule.get("actions") or []):
                action_id = str(action.get("action_id") or action.get("type") or uuid4().hex)
                action_results[action_id] = self._execute_action(dict(action), rule, request_id, payload, action_results)
            self._emit_completed(rule, request_id, payload, action_results)
        except AnticipatoryRuleCancelled as exc:
            self._emit_skip(rule, {**payload, "execution_id": exc.execution_id, "node_id": exc.node_id}, exc.reason)
        except Exception as exc:
            umb.append_journal_event(
                stream="orchestration",
                event_type=events.ORCH_RULE_FAILED,
                aggregate_id=request_id,
                payload={"rule_id": str(rule.get("rule_id") or ""), "request_id": request_id, "error": str(exc), "trigger_payload": payload},
            )
            raise

    def _execute_action(
        self,
        action: dict[str, Any],
        rule: Mapping[str, Any],
        request_id: str,
        payload: Mapping[str, Any],
        action_results: Mapping[str, Mapping[str, Any]],
    ) -> dict[str, Any]:
        action_type = str(action.get("type") or "").strip().lower()
        if action_type == "run_worker_node":
            return self._run_worker_node(action, rule, request_id, payload)
        if action_type == "index_refresh_manifest":
            source = dict(action_results.get(str(action.get("source_action_id") or ""), {}) or {})
            manifest = self._read_output_payload(source, str(action.get("output_port_id") or "manifest"))
            stats = dict(self._index_manifest_callback(manifest) or {})
            return {"type": action_type, "execution_id": source.get("execution_id"), "manifest": manifest, **stats, "scanned_files": int(manifest.get("scanned_files") or 0)}
        if action_type == "host_ram_prefetch":
            return dict(self._host_ram_prewarm_callback(str(action.get("model_key") or ""), action) or {})
        if action_type == "gpu_model_prewarm":
            return dict(self._gpu_prewarm_callback(str(action.get("model_key") or ""), action) or {})
        if action_type == "journal_worker_outputs":
            source = dict(action_results.get(str(action.get("source_action_id") or ""), {}) or {})
            entry = self._find_output_entry(source, str(action.get("output_port_id") or "output"))
            excerpt = self._read_text_output(entry)[: max(64, int(action.get("max_chars", 2048) or 2048))]
            event_type = str(action.get("event_type") or "orchestration.rule.output")
            umb.append_journal_event(
                stream="orchestration",
                event_type=event_type,
                aggregate_id=str(source.get("execution_id") or request_id),
                payload={
                    "rule_id": str(rule.get("rule_id") or ""),
                    "request_id": request_id,
                    "execution_id": str(source.get("execution_id") or ""),
                    "file_path": str(entry.get("file_path") or ""),
                    "content_excerpt": excerpt,
                    "trigger_payload": dict(payload),
                },
            )
            return {"type": action_type, "execution_id": source.get("execution_id"), "event_type": event_type, "content_excerpt": excerpt}
        if action_type == "glm_evict_all":
            return dict(self._evict_callback(str(action.get("reason") or "anticipatory_rule"), payload.get("sample"), int(payload.get("non_jarvis_vram_mb", 0) or 0)) or {})
        raise ValueError(f"Unsupported anticipatory action type '{action_type}'.")

    def _run_worker_node(
        self,
        action: Mapping[str, Any],
        rule: Mapping[str, Any],
        request_id: str,
        payload: Mapping[str, Any],
    ) -> dict[str, Any]:
        from core.jarvis.orchestrator.node_registry import normalize_node_payload

        action_id = str(action.get("action_id") or action.get("template_id") or uuid4().hex)
        node_id = str(action.get("node_id") or action_id)
        execution_id = f"anticipatory-{str(rule.get('rule_id') or action_id)}-{uuid4().hex}"
        graph_id = f"anticipatory::{str(rule.get('rule_id') or action_id)}"
        heartbeat_key = f"anticipatory::{execution_id}"
        node_payload = normalize_node_payload(
            {
                "id": node_id,
                "template_id": str(action.get("template_id") or ""),
                "title": str(action.get("title") or action.get("template_id") or node_id),
                "config": dict(action.get("config") or {}),
            }
        )
        blueprint = {
            "schema_version": "3.0",
            "execution_id": execution_id,
            "graph_id": graph_id,
            "ui_session_id": DEFAULT_UI_SESSION_ID,
            "heartbeat_key": heartbeat_key,
            "submitted_at": float(self._time_fn()),
            "topological_order": [node_id],
            "nodes": [node_payload],
            "edges": [],
            "ui_context": {
                "source": DEFAULT_UI_SESSION_ID,
                "rule_id": str(rule.get("rule_id") or ""),
                "priority": str(rule.get("priority") or ""),
                "trigger_payload": dict(payload),
            },
        }
        resolved_inputs = self._build_resolved_inputs(action, execution_id, node_id, payload)
        prompt_entry = next(
            (
                entry
                for entry in resolved_inputs
                if str(entry.get("target_port_id") or "").strip().lower() == "draft"
                and str(entry.get("payload_type") or "").strip().lower() == "text"
            ),
            None,
        )
        if prompt_entry is not None:
            prompt_path = Path(str(prompt_entry.get("file_path") or "")).expanduser()
            if prompt_path.exists():
                blueprint["ui_context"]["debug_prompt"] = prompt_path.read_text(encoding="utf-8", errors="replace")
                blueprint["ui_context"]["debug_prompt_path"] = prompt_path.as_posix()
        if str(rule.get("rule_id") or "") == "librarian_context_refresh":
            umb.append_journal_event(
                stream="orchestration",
                event_type=events.ORCH_CONTEXT_REFRESH_QUEUED,
                aggregate_id=request_id,
                payload={
                    "request_id": request_id,
                    "execution_id": execution_id,
                    "trigger_exe": str(payload.get("exe_name") or ""),
                    "trigger_pid": int(payload.get("pid", 0) or 0),
                    "workspace_root": self.workspace_root,
                },
            )
        umb.create_pipeline_execution(execution_id, graph_id, DEFAULT_UI_SESSION_ID, heartbeat_key, "queued", blueprint, source=DEFAULT_UI_SESSION_ID, submitted_at=float(self._time_fn()))
        umb.upsert_pipeline_node_run(execution_id, node_id, str(node_payload.get("template_id") or ""), 0, "queued", summary="Queued by AnticipatoryEngine.")
        started_at = float(self._time_fn())
        umb.update_pipeline_execution(execution_id, status="running", current_node_id=node_id, started_at=started_at)
        umb.upsert_pipeline_node_run(execution_id, node_id, str(node_payload.get("template_id") or ""), 0, "running", summary=f"Running {str(node_payload.get('title') or node_id)}.", started_at=started_at)
        with self._lock:
            self._active_executions[execution_id] = {
                "execution_id": execution_id,
                "request_id": request_id,
                "rule_id": str(rule.get("rule_id") or ""),
                "node_id": node_id,
                "template_id": str(node_payload.get("template_id") or ""),
                "ordinal": 0,
                "started_at": started_at,
                "trigger_payload": dict(payload),
            }
            self._rule_state.setdefault(
                str(rule.get("rule_id") or ""),
                {"inflight": False, "paused": False, "active_execution_id": "", "last_triggered_at": 0.0, "last_trigger_key": ""},
            )["active_execution_id"] = execution_id
        try:
            result = dict(
                self.worker_pool.execute_node(
                    execution_id=execution_id,
                    ui_session_id=DEFAULT_UI_SESSION_ID,
                    node_payload=node_payload,
                    resolved_inputs=resolved_inputs,
                    timeout_sec=int(action.get("timeout_sec") or node_payload.get("runtime", {}).get("timeout_sec") or 180),
                    cache_root=self.cache_root,
                    request_id=request_id,
                )
                or {}
            )
            finished_at = float(self._time_fn())
            success = bool(result.get("success", True))
            outputs = list(result.get("outputs") or [])
            if success:
                for output in outputs:
                    umb.append_pipeline_result(
                        execution_id,
                        DEFAULT_UI_SESSION_ID,
                        node_id,
                        str(output.get("output_port_id") or "output"),
                        str(output.get("payload_type") or "text"),
                        str(output.get("file_path") or ""),
                        summary=str(output.get("summary") or ""),
                        metadata=output.get("metadata"),
                        timestamp=float(output.get("timestamp") or finished_at),
                    )
                umb.upsert_pipeline_node_run(execution_id, node_id, str(node_payload.get("template_id") or ""), 0, "completed", summary=str(result.get("summary") or "Completed."), output_manifest=outputs, started_at=started_at, finished_at=finished_at)
                umb.update_pipeline_execution(execution_id, status="completed", current_node_id=node_id, finished_at=finished_at)
                self._flush_umb()
                return {"type": "worker_node", "action_id": action_id, "execution_id": execution_id, "node_id": node_id, "template_id": str(node_payload.get("template_id") or ""), "outputs": outputs, "resolved_inputs": resolved_inputs, "summary": str(result.get("summary") or "")}
            error = str(result.get("error") or f"Anticipatory node '{node_id}' failed.")
            failure_kind = str(result.get("failure_kind") or "").strip().lower()
            status = "cancelled" if failure_kind == "cancelled" else "failed"
            umb.upsert_pipeline_node_run(execution_id, node_id, str(node_payload.get("template_id") or ""), 0, status, summary=error, error=str(result.get("traceback") or error), started_at=started_at, finished_at=finished_at)
            umb.update_pipeline_execution(execution_id, status=status, current_node_id=node_id, error=error, finished_at=finished_at)
            self._flush_umb()
            if failure_kind == "cancelled":
                raise AnticipatoryRuleCancelled(error, execution_id=execution_id, node_id=node_id)
            raise RuntimeError(error)
        finally:
            with self._lock:
                self._active_executions.pop(execution_id, None)
                rule_state = self._rule_state.get(str(rule.get("rule_id") or ""))
                if rule_state is not None and str(rule_state.get("active_execution_id") or "") == execution_id:
                    rule_state["active_execution_id"] = ""

    def _build_resolved_inputs(self, action: Mapping[str, Any], execution_id: str, node_id: str, payload: Mapping[str, Any]) -> list[dict[str, Any]]:
        cache = TempCache(self.cache_root)
        source_node_id = f"{node_id}_trigger"
        formatter = _SafeFormatDict({key: value for key, value in dict(payload).items()})
        resolved: list[dict[str, Any]] = []
        for index, spec in enumerate(list(action.get("resolved_inputs") or []), start=1):
            target_port_id = str(spec.get("target_port_id") or "input")
            payload_type = str(spec.get("payload_type") or "text").lower()
            raw_payload = spec.get("payload") if "payload" in spec else str(spec.get("text_template") or "").format_map(formatter)
            manifest = cache.write_artifact(execution_id, source_node_id, f"{target_port_id}_{index}", raw_payload, payload_type, summary=f"Anticipatory input for {target_port_id}.", metadata={"kind": "anticipatory_input", "target_port_id": target_port_id})
            resolved.append({"source_node_id": source_node_id, "source_port_id": str(manifest.get("output_port_id") or ""), "output_port_id": str(manifest.get("output_port_id") or ""), "target_port_id": target_port_id, "payload_type": str(manifest.get("payload_type") or payload_type), "file_path": str(manifest.get("file_path") or ""), "summary": str(manifest.get("summary") or ""), "metadata": dict(manifest.get("metadata") or {})})
        return resolved

    @staticmethod
    def _find_output_entry(result: Mapping[str, Any], output_port_id: str) -> dict[str, Any]:
        entry = next((item for item in list(result.get("outputs") or []) if str(item.get("output_port_id") or "") == str(output_port_id)), None)
        if entry is None:
            raise RuntimeError(f"Anticipatory action did not emit output port '{output_port_id}'.")
        return dict(entry)

    def _read_output_payload(self, result: Mapping[str, Any], output_port_id: str) -> dict[str, Any]:
        payload = json.loads(Path(str(self._find_output_entry(result, output_port_id).get("file_path") or "")).expanduser().read_text(encoding="utf-8"))
        if not isinstance(payload, dict):
            raise TypeError("Anticipatory artifact must deserialize to a JSON object.")
        return payload

    @staticmethod
    def _read_text_output(entry: Mapping[str, Any]) -> str:
        file_path = Path(str(entry.get("file_path") or "")).expanduser()
        return file_path.read_text(encoding="utf-8", errors="replace") if file_path.exists() else ""

    def _emit_completed(
        self,
        rule: Mapping[str, Any],
        request_id: str,
        payload: Mapping[str, Any],
        action_results: Mapping[str, Mapping[str, Any]],
    ) -> None:
        rule_id = str(rule.get("rule_id") or "")
        if rule_id == "librarian_context_refresh":
            worker_result = next((dict(result) for result in action_results.values() if str(result.get("type") or "") == "worker_node"), {})
            index_result = next((dict(result) for result in action_results.values() if str(result.get("type") or "") == "index_refresh_manifest"), {})
            manifest = dict(index_result.get("manifest") or {})
            umb.append_journal_event(
                stream="orchestration",
                event_type=events.ORCH_CONTEXT_REFRESH_COMPLETED,
                aggregate_id=request_id,
                payload={
                    "request_id": request_id,
                    "execution_id": str(worker_result.get("execution_id") or ""),
                    "trigger_exe": str(payload.get("exe_name") or ""),
                    "trigger_pid": int(payload.get("pid", 0) or 0),
                    "workspace_root": str(manifest.get("workspace_root") or self.workspace_root),
                    "changed_files": int(index_result.get("changed_files", len(manifest.get("changed_files") or [])) or 0),
                    "deleted_files": int(index_result.get("deleted_files", len(manifest.get("deleted_files") or [])) or 0),
                    "scanned_files": int(index_result.get("scanned_files", manifest.get("scanned_files", 0)) or 0),
                    "indexed_files": int(index_result.get("indexed_files", 0) or 0),
                    "removed_files": int(index_result.get("removed_files", 0) or 0),
                },
            )
            return
        umb.append_journal_event(
            stream="orchestration",
            event_type=events.ORCH_RULE_COMPLETED,
            aggregate_id=request_id,
            payload={
                "rule_id": rule_id,
                "request_id": request_id,
                "priority": str(rule.get("priority") or ""),
                "trigger_payload": dict(payload),
                "actions": [{"type": str(result.get("type") or ""), "execution_id": str(result.get("execution_id") or ""), "model_key": str(result.get("model_key") or ""), "event_type": str(result.get("event_type") or "")} for result in action_results.values()],
            },
        )

    def _index_manifest(self, manifest: dict[str, Any]) -> Mapping[str, Any]:
        ensure_started = getattr(umb, "ensure_lore_services_started", None)
        if callable(ensure_started):
            ensure_started(workspace_root=self.workspace_root)
        embedding_router = getattr(umb, "embedding_router", None)
        vector_engine = getattr(umb, "vector_engine", None)
        changed_files = [str(item) for item in list(manifest.get("changed_files") or []) if str(item).strip()]
        deleted_files = [str(item) for item in list(manifest.get("deleted_files") or []) if str(item).strip()]
        indexed_files = 0
        removed_files = 0
        for source_path in deleted_files:
            if embedding_router is not None and hasattr(embedding_router, "delete_source"):
                embedding_router.delete_source(source_path)
                removed_files += 1
            elif vector_engine is not None and hasattr(vector_engine, "delete_source"):
                vector_engine.delete_source(source_path)
                removed_files += 1
        for source_path in changed_files:
            if embedding_router is not None and hasattr(embedding_router, "process_text_file"):
                indexed_files += 1 if bool(embedding_router.process_text_file(source_path)) else 0
        queue_obj = getattr(embedding_router, "_queue", None)
        if queue_obj is not None and hasattr(queue_obj, "join"):
            queue_obj.join()
        return {"changed_files": len(changed_files), "deleted_files": len(deleted_files), "indexed_files": indexed_files, "removed_files": removed_files}

    def _prewarm_host_ram(self, model_key: str, action: Mapping[str, Any]) -> Mapping[str, Any]:
        warmed_paths: list[str] = []
        warmed_bytes = 0
        for candidate in self._candidate_model_paths(model_key, action):
            path = Path(candidate).expanduser()
            if path.exists() and path.is_file():
                with path.open("rb") as handle:
                    while True:
                        chunk = handle.read(8 * 1024 * 1024)
                        if not chunk:
                            break
                        warmed_bytes += len(chunk)
                warmed_paths.append(path.resolve().as_posix())
        payload = {"type": "host_ram_prefetch", "model_key": str(model_key), "warmed_paths": warmed_paths, "warmed_bytes": int(warmed_bytes)}
        umb.append_journal_event(stream="orchestration", event_type=events.ORCH_MODEL_PREWARMED, aggregate_id=str(model_key or "host_ram_prefetch"), payload=payload)
        return payload

    def _prewarm_gpu_model(self, model_key: str, action: Mapping[str, Any]) -> Mapping[str, Any]:
        from core.jarvis.orchestrator.node_registry import ensure_router_registry

        ensure_router_registry()
        router = getattr(__import__("core.jarvis.glm.inference_router", fromlist=["router"]), "router")
        priority = str(action.get("priority") or "besteffort").strip().lower() or "besteffort"
        loaded = bool(router.load_model(model_key, lane=priority))
        payload = {"type": "gpu_model_prewarm", "model_key": str(model_key), "priority": priority, "loaded": loaded}
        umb.append_journal_event(stream="orchestration", event_type=events.ORCH_GPU_PREWARMED, aggregate_id=str(model_key or "gpu_prewarm"), payload=payload)
        return payload

    def _execute_emergency_evict(self, reason: str, sample: Mapping[str, Any] | None, non_jarvis_vram_mb: int) -> Mapping[str, Any]:
        glm = self.glm_manager or getattr(__import__("core.jarvis.glm.lease_manager", fromlist=["glm"]), "glm")
        handler = getattr(glm, "handle_emergency_evict", None)
        if not callable(handler):
            raise RuntimeError("GLM emergency eviction handler is unavailable.")
        handler(reason=str(reason or "anticipatory_wddm_reflex"), sample=sample)
        payload = {"type": "glm_evict_all", "reason": str(reason or "anticipatory_wddm_reflex"), "target": "HOST_RAM", "non_jarvis_vram_mb": int(non_jarvis_vram_mb or 0), "sample": dict(sample or {})}
        umb.append_journal_event(stream="orchestration", event_type=events.ORCH_WDDM_REFLEX, aggregate_id="wddm_reflex_guard", payload=payload)
        return payload

    def _candidate_model_paths(self, model_key: str, action: Mapping[str, Any]) -> tuple[str, ...]:
        candidates = [str(item).strip() for item in list(action.get("candidate_paths") or []) if str(item).strip()]
        try:
            from core.jarvis.orchestrator.node_registry import ensure_router_registry

            ensure_router_registry()
            router = getattr(__import__("core.jarvis.glm.inference_router", fromlist=["router"]), "router")
            manifest = dict(getattr(router, "registry", {}).get(str(model_key), {}) or {})
            for key in ("model_path", "mmproj_path"):
                value = str(manifest.get(key) or "").strip()
                if value:
                    candidates.append(value)
            model_id = str(manifest.get("id") or "").strip()
            if model_id:
                candidates.append(f"C:/Jarvis/models/llm/{model_id.replace(':', '-')}.gguf")
        except Exception:
            logger.debug("Anticipatory engine could not resolve candidate model paths for %s.", model_key, exc_info=True)
        return tuple(dict.fromkeys(candidates))

    @staticmethod
    def _flush_umb() -> None:
        flush = getattr(umb, "flush_async_writes", None)
        if callable(flush):
            flush()

    def _matches_foreground(self, rule: Mapping[str, Any], trigger: Mapping[str, Any], context: ForegroundAppContext) -> bool:
        exe_name = str(context.exe_name or "").strip().lower()
        if exe_name in {str(item).strip().lower() for item in list(trigger.get("executables") or []) if str(item).strip()}:
            return True
        if str(rule.get("rule_id") or "") != "librarian_context_refresh":
            return False
        combined = " ".join([str(context.exe_name or "").strip().lower(), str(context.exe_path or "").strip().lower(), str(context.window_title or "").strip().lower()])
        return any(token in combined for token in DEFAULT_HIGH_FOCUS_TOKENS)

    @staticmethod
    def _trigger_key(rule: Mapping[str, Any], context: ForegroundAppContext) -> str:
        return f"{str(rule.get('rule_id') or '').strip().lower()}:{str(context.exe_name or '').strip().lower()}:{str(context.window_title or '').strip().lower()}"

    def _context_payload(self, context: ForegroundAppContext) -> dict[str, Any]:
        return {
            "hwnd": int(context.hwnd),
            "pid": int(context.pid),
            "exe_path": str(context.exe_path or ""),
            "exe_name": str(context.exe_name or "").strip().lower(),
            "window_title": str(context.window_title or ""),
            "profile": str(context.profile or ""),
            "heavy_3d": bool(context.heavy_3d),
            "detected_at": float(context.detected_at),
            "workspace_root": self.workspace_root,
        }

    @staticmethod
    def _load_rules_manifest(path: Path) -> dict[str, Any]:
        target = Path(path).expanduser()
        if not target.exists():
            return {"schema_version": "1.0", "rules": []}
        payload = json.loads(target.read_text(encoding="utf-8"))
        return payload if isinstance(payload, dict) else {"schema_version": "1.0", "rules": []}

    def _compile_rules(self, manifest: Mapping[str, Any]) -> tuple[dict[str, Any], ...]:
        rules: list[dict[str, Any]] = []
        for raw_rule in list(manifest.get("rules") or []):
            rule_id = str(raw_rule.get("rule_id") or "").strip()
            if not rule_id:
                continue
            triggers: list[dict[str, Any]] = []
            for raw_trigger in list(raw_rule.get("triggers") or []):
                kind = str(raw_trigger.get("kind") or "").strip().lower()
                if kind == "foreground_executable":
                    executables = [str(item).strip().lower() for item in list(raw_trigger.get("executables") or []) if str(item).strip()]
                    if rule_id == "librarian_context_refresh" and self._high_focus_executables:
                        executables = sorted(set(self._high_focus_executables))
                    triggers.append({"kind": kind, "executables": tuple(sorted(set(executables)))})
                elif kind == "idle_duration":
                    triggers.append({"kind": kind, "idle_seconds_gte": float(raw_trigger.get("idle_seconds_gte", 0.0) or 0.0)})
                elif kind == "watchdog_non_jarvis_vram_mb":
                    triggers.append({"kind": kind, "threshold_mb": int(raw_trigger.get("threshold_mb", 0) or 0)})
            actions = [dict(raw_action or {}, type=str(raw_action.get("type") or "").strip().lower(), action_id=str(raw_action.get("action_id") or f"{rule_id}_{index}").strip()) for index, raw_action in enumerate(list(raw_rule.get("actions") or []), start=1)]
            if triggers and actions:
                rules.append({"rule_id": rule_id, "priority": str(raw_rule.get("priority") or "medium").strip().lower(), "debounce_seconds": float(raw_rule.get("debounce_seconds", 0.0) or 0.0), "triggers": tuple(triggers), "actions": tuple(actions)})
        return tuple(rules)


_SHARED_ENGINE: AnticipatoryEngine | None = None
_SHARED_ENGINE_LOCK = threading.Lock()


def get_shared_anticipatory_engine(
    *,
    workspace_root: str = "C:/Jarvis/workspace",
    cache_root: str = DEFAULT_WORKER_CACHE_ROOT,
    auto_start: bool = True,
) -> AnticipatoryEngine:
    global _SHARED_ENGINE
    with _SHARED_ENGINE_LOCK:
        if _SHARED_ENGINE is None:
            _SHARED_ENGINE = AnticipatoryEngine(
                worker_pool=get_shared_worker_pool(cache_root=cache_root),
                workspace_root=workspace_root,
                cache_root=cache_root,
            )
        engine = _SHARED_ENGINE
    if auto_start:
        engine.start()
    return engine


__all__ = ["AnticipatoryEngine", "DEFAULT_HIGH_FOCUS_EXECUTABLES", "DEFAULT_RULES_PATH", "get_shared_anticipatory_engine"]
