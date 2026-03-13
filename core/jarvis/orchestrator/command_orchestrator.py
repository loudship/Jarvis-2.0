import json
import logging
import threading
import time
from typing import Any, Dict, Optional, Tuple

from core.jarvis.arbiter.vram_daemon import arbiter
from core.jarvis.glm.inference_router import router
from core.jarvis.orchestration.anticipatory_engine import get_shared_anticipatory_engine
from core.jarvis.orchestrator.director import director
from core.jarvis.orchestrator.pipeline_orchestrator import pipeline_orchestrator
from core.jarvis.orchestrator.plugin_matrix import plugins
from core.jarvis.os_bridge.affinity_manager import affinity
from core.jarvis.umb.umb_daemon import umb

logger = logging.getLogger("Command_Orchestrator")


class CommandOrchestrator:
    """Consumes UI_COMMAND events from UMB and executes router/plugin actions."""

    def __init__(self, poll_interval_ms: int = 100):
        self.poll_interval = max(50, int(poll_interval_ms)) / 1000.0
        self._active = False
        self._thread: Optional[threading.Thread] = None
        self._last_event_id = 0
        self._thread_lane = "background"

    def start(self):
        if self._active:
            return

        try:
            latest = umb.execute_read(
                "SELECT COALESCE(MAX(id), 0) AS n FROM system_events WHERE event_type = 'UI_COMMAND'"
            )
            self._last_event_id = int(latest[0]["n"]) if latest else self._last_event_id
        except Exception:
            pass

        self._active = True
        self._thread = threading.Thread(
            target=self._loop,
            daemon=True,
            name="UI_Command_Orchestrator",
        )
        self._thread.start()
        umb.log_event("COMMAND_ORCHESTRATOR_STATUS", {"state": "online", "timestamp": time.time()})
        logger.info("Command orchestrator online.")

    def stop(self):
        self._active = False
        if self._thread:
            self._thread.join(timeout=1.5)
        umb.log_event("COMMAND_ORCHESTRATOR_STATUS", {"state": "offline", "timestamp": time.time()})
        logger.info("Command orchestrator offline.")

    def _loop(self):
        # Keep this worker on efficiency lanes by default.
        if affinity.enforce_thread_background():
            self._thread_lane = "background"

        while self._active:
            try:
                rows = umb.execute_read(
                    """
                    SELECT id, payload
                    FROM system_events
                    WHERE event_type = 'UI_COMMAND'
                      AND id > ?
                    ORDER BY id ASC
                    """,
                    (self._last_event_id,),
                )
            except Exception as exc:
                logger.debug("UI command fetch fault: %s", exc)
                time.sleep(self.poll_interval)
                continue

            for row in rows:
                event_id = int(row["id"])
                payload = self._decode_payload(row["payload"])
                self._last_event_id = event_id
                self._handle_command(event_id, payload)

            time.sleep(self.poll_interval)

    def _decode_payload(self, payload: Any) -> Dict[str, Any]:
        if isinstance(payload, dict):
            return payload

        if payload is None:
            return {}

        raw = payload.decode("utf-8", errors="replace") if isinstance(payload, (bytes, bytearray)) else str(payload)

        try:
            data = json.loads(raw)
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    @staticmethod
    def _normalize_args(args: Any) -> Tuple[Any, ...]:
        if args is None:
            return ()
        if isinstance(args, (list, tuple)):
            return tuple(args)
        return (args,)

    @staticmethod
    def _decode_blueprint(raw_blueprint: Any) -> Dict[str, Any]:
        if isinstance(raw_blueprint, dict):
            return dict(raw_blueprint)
        if raw_blueprint in (None, ""):
            return {}
        try:
            payload = json.loads(str(raw_blueprint))
        except Exception:
            return {}
        return payload if isinstance(payload, dict) else {}

    def _resolve_rule_context(self, execution_id: str) -> Dict[str, Any]:
        normalized = str(execution_id or "").strip()
        if not normalized:
            return {}
        try:
            engine = get_shared_anticipatory_engine(auto_start=False)
            resolved = engine.resolve_rule_context(normalized)
            if resolved:
                return resolved
        except Exception:
            logger.debug("Rule context lookup via anticipatory engine failed for %s.", normalized, exc_info=True)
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
        blueprint = self._decode_blueprint(rows[0]["blueprint_json"])
        ui_context = blueprint.get("ui_context")
        if not isinstance(ui_context, dict):
            return {}
        return {
            "rule_id": str(ui_context.get("rule_id") or ""),
            "trigger_payload": dict(ui_context.get("trigger_payload") or {}),
        }

    def _handle_command(self, event_id: int, payload: Dict[str, Any]):
        cmd = str(payload.get("cmd", "")).strip()
        args = payload.get("args", "")

        success, message = self._dispatch(cmd, args)

        umb.log_event(
            "UI_COMMAND_RESULT",
            {
                "event_id": event_id,
                "cmd": cmd,
                "success": bool(success),
                "message": str(message),
                "timestamp": time.time(),
            },
        )

    def _flush_models(self) -> int:
        unload_targets = list(router.loaded_models.keys())

        # Fallback to known registry aliases if metadata was not preserved.
        for key in ("elysium_core", "genesis_vision", "vision_vlm", "transcription"):
            if key not in unload_targets:
                unload_targets.append(key)

        evicted = 0
        for model_key in unload_targets:
            try:
                if model_key in router.loaded_models or model_key in router.active_models:
                    evicted += 1
                router.unload_model(model_key)
            except Exception as exc:
                logger.debug("Flush fault for %s: %s", model_key, exc)

        return evicted

    def _toggle_affinity_lane(self) -> str:
        if self._thread_lane == "background":
            if affinity.enforce_thread_realtime():
                self._thread_lane = "realtime"
        else:
            if affinity.enforce_thread_background():
                self._thread_lane = "background"
        return self._thread_lane

    def _build_stats_report(self) -> Dict[str, Any]:
        report: Dict[str, Any] = {
            "timestamp": time.time(),
            "thread_lane": self._thread_lane,
            "loaded_models": sorted(list(router.loaded_models.keys())),
            "active_targets": dict(router.active_models),
            "arbiter": {
                "risk": str(getattr(arbiter.current_risk, "name", "UNKNOWN")),
                "usage_mb": int(getattr(arbiter, "current_usage_mb", 0) or 0),
                "budget_mb": int(getattr(arbiter, "current_budget_mb", 0) or 0),
            },
        }

        try:
            total_rows = umb.execute_read("SELECT COUNT(*) AS n FROM system_events")
            report["event_count"] = int(total_rows[0]["n"]) if total_rows else 0
        except Exception:
            report["event_count"] = -1

        try:
            recent_types = umb.execute_read(
                """
                SELECT event_type, COUNT(*) AS c
                FROM (
                    SELECT event_type
                    FROM system_events
                    ORDER BY id DESC
                    LIMIT 200
                )
                GROUP BY event_type
                ORDER BY c DESC
                LIMIT 12
                """
            )
            report["recent_event_types"] = [
                {"event_type": str(row["event_type"]), "count": int(row["c"])}
                for row in recent_types
            ]
        except Exception:
            report["recent_event_types"] = []

        return report

    def _dispatch(self, cmd: str, args: Any) -> Tuple[bool, str]:
        normalized = cmd.lower().strip()

        if normalized in {"/load_model", "load_model"}:
            model_id = str(args or "").strip()
            if not model_id:
                return False, "Missing model id."
            ok = bool(router.load_model(model_id))
            return ok, f"Load {'ok' if ok else 'failed'} for {model_id}."

        if normalized in {"/unload_model", "unload_model"}:
            model_id = str(args or "").strip()
            if not model_id:
                return False, "Missing model id."
            router.unload_model(model_id)
            return True, f"Unload requested for {model_id}."

        if normalized in {"/flush", "flush"}:
            evicted = self._flush_models()
            return True, f"Flush complete. Eviction signals issued for {evicted} model(s)."

        if normalized in {"/shift", "shift"}:
            lane = self._toggle_affinity_lane()
            return True, f"Orchestrator thread lane set to {lane}."

        if normalized in {"/stats", "stats"}:
            report = self._build_stats_report()
            return True, json.dumps(report, ensure_ascii=False)

        if normalized in {"/agent", "agent", "/ping_agent", "ping_agent"}:
            if isinstance(args, dict):
                agent = str(args.get("agent") or "").strip().lower()
                query = str(args.get("query") or "").strip()
            else:
                pieces = str(args or "").strip().split(maxsplit=1)
                agent = str(pieces[0]).strip().lower() if pieces else ""
                query = str(pieces[1]).strip() if len(pieces) > 1 else ""

            if agent not in {"librarian", "critic", "researcher"}:
                return False, "Usage: /agent <librarian|critic|researcher> [optional query]"

            umb.log_event(
                "AGENT_PING",
                {
                    "agent": agent,
                    "query": query,
                    "timestamp": time.time(),
                    "source": "command_orchestrator",
                },
            )
            return True, f"Agent ping queued: {agent}."

        if normalized in {"/critique", "critique"}:
            manuscript_text = None
            if isinstance(args, dict):
                raw_text = args.get("text")
                if raw_text is not None and str(raw_text).strip():
                    manuscript_text = str(raw_text)
            else:
                raw_text = str(args or "").strip()
                if raw_text:
                    manuscript_text = raw_text

            result = director.request_critique(
                manuscript_text=manuscript_text,
                timeout=150.0,
            )
            return bool(result.get("ok")), str(result.get("message") or result.get("summary") or "Critique complete.")

        if normalized in {"/research", "research"}:
            manuscript_text = None
            query = ""
            if isinstance(args, dict):
                raw_text = args.get("text")
                if raw_text is not None and str(raw_text).strip():
                    manuscript_text = str(raw_text)
                query = str(args.get("query") or "").strip()
            else:
                query = str(args or "").strip()

            result = director.request_research(
                query=query or None,
                manuscript_text=manuscript_text,
                timeout=180.0,
            )
            return bool(result.get("ok")), str(result.get("message") or result.get("summary") or "Research complete.")

        if normalized in {"/synthesize", "synthesize"}:
            manuscript_text = None
            if isinstance(args, dict):
                raw_text = args.get("text")
                if raw_text is not None and str(raw_text).strip():
                    manuscript_text = str(raw_text)
            else:
                raw_text = str(args or "").strip()
                if raw_text:
                    manuscript_text = raw_text

            result = director.request_live_synthesis(
                manuscript_text=manuscript_text,
                timeout=210.0,
            )
            return bool(result.get("ok")), str(result.get("message") or "Live synthesis complete.")

        if normalized in {"/pipeline_blueprint", "pipeline_blueprint"}:
            if not isinstance(args, dict):
                return False, "Pipeline blueprint payload must be a JSON object."

            try:
                return pipeline_orchestrator.submit_blueprint(args)
            except Exception as exc:
                logger.exception("Pipeline blueprint submission fault: %s", exc)
                return False, str(exc)

        if normalized in {"/update_blueprint", "update_blueprint"}:
            if not isinstance(args, dict):
                return False, "Blueprint delta payload must be a JSON object."

            try:
                return pipeline_orchestrator.update_blueprint(args)
            except Exception as exc:
                logger.exception("Blueprint delta update fault: %s", exc)
                return False, str(exc)

        if normalized in {"/pipeline_cancel", "pipeline_cancel"}:
            if isinstance(args, dict):
                execution_id = str(args.get("execution_id") or "").strip() or None
                rule_id = str(args.get("rule_id") or "").strip()
                reason = str(args.get("reason") or "cancelled").strip() or "cancelled"
            else:
                execution_id = str(args or "").strip() or None
                rule_id = ""
                reason = "cancelled"
            engine = get_shared_anticipatory_engine(auto_start=False)
            cancelled = False
            if execution_id is not None:
                cancelled = pipeline_orchestrator.cancel_active_execution(execution_id=execution_id, reason=reason)
                if not cancelled:
                    cancelled = bool(engine.cancel_execution(execution_id, reason=reason))
            elif rule_id:
                cancelled = bool(engine.cancel_rule(rule_id, reason=reason))
            else:
                cancelled = pipeline_orchestrator.cancel_active_execution(execution_id=None, reason=reason)
            if cancelled:
                return True, f"Pipeline cancellation requested for {rule_id or execution_id or 'active execution'}."
            return False, "No matching active execution to cancel."

        if normalized in {"/pipeline_pause", "pipeline_pause"}:
            if isinstance(args, dict):
                execution_id = str(args.get("execution_id") or "").strip()
                rule_id = str(args.get("rule_id") or "").strip()
                reason = str(args.get("reason") or "user_paused").strip() or "user_paused"
            else:
                execution_id = str(args or "").strip()
                rule_id = ""
                reason = "user_paused"
            if not execution_id and not rule_id:
                return False, "Pipeline pause requires an execution_id or rule_id."

            engine = get_shared_anticipatory_engine(auto_start=False)
            if not rule_id and execution_id:
                context = self._resolve_rule_context(execution_id)
                rule_id = str(context.get("rule_id") or "").strip()
            cancelled = False
            if execution_id:
                cancelled = pipeline_orchestrator.cancel_active_execution(execution_id=execution_id, reason=reason)
                if not cancelled:
                    cancelled = bool(engine.cancel_execution(execution_id, reason=reason))
            elif rule_id:
                cancelled = bool(engine.cancel_rule(rule_id, reason=reason))
            paused = bool(rule_id and engine.pause_rule(rule_id))
            if cancelled or paused:
                target = rule_id or execution_id
                return True, f"Pipeline paused for {target}."
            return False, "No matching pipeline or anticipatory rule was available to pause."

        if normalized in {"/rule_trigger", "rule_trigger"}:
            if not isinstance(args, dict):
                return False, "Rule trigger payload must be a JSON object."
            rule_id = str(args.get("rule_id") or "").strip()
            if not rule_id:
                return False, "Rule trigger requires a rule_id."
            trigger_payload = args.get("trigger_payload")
            if trigger_payload is not None and not isinstance(trigger_payload, dict):
                return False, "trigger_payload must be a JSON object when provided."
            triggered = get_shared_anticipatory_engine().trigger_rule(rule_id, trigger_payload=trigger_payload or {})
            if triggered:
                return True, f"Manual trigger requested for {rule_id}."
            return False, f"Rule trigger failed for {rule_id}."

        if normalized in {"/plugin_reload", "plugin_reload"}:
            count = int(plugins.load_all_plugins())
            return True, f"Plugin matrix synchronized ({count} modules)."

        if normalized in {"/plugin", "plugin"}:
            if isinstance(args, dict):
                plugin_cmd = str(args.get("name", "")).strip()
                plugin_args = self._normalize_args(args.get("args", ()))
            else:
                plugin_cmd = str(args or "").strip()
                plugin_args = ()

            if not plugin_cmd:
                return False, "Missing plugin command name."

            result = plugins.execute_command(plugin_cmd, *plugin_args)
            success = "not recognized" not in str(result).lower()
            return success, str(result)

        # Fallback: treat '/foo' as plugin command name 'foo'.
        fallback_cmd = normalized.lstrip("/")
        if fallback_cmd:
            result = plugins.execute_command(fallback_cmd, args)
            success = "not recognized" not in str(result).lower()
            return success, str(result)

        return False, "No command specified."


command_orchestrator = CommandOrchestrator()

__all__ = ["CommandOrchestrator", "command_orchestrator"]





