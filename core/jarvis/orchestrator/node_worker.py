from __future__ import annotations

import time
import traceback
from typing import Any

from core.jarvis.orchestrator.node_registry import ensure_router_registry
from core.jarvis.orchestrator.temp_cache import TempCache
from core.jarvis.plugins.base import PluginExecutionContext, PluginExecutionResult
from core.jarvis.plugins.registry import get_node_plugin



def run_node_process(
    result_queue,
    *,
    execution_id: str,
    ui_session_id: str,
    node_payload: dict[str, Any],
    resolved_inputs: list[dict[str, Any]],
    cache_root: str,
) -> None:
    started_at = time.time()
    plugin = None
    model_loaded = False
    try:
        plugin = get_node_plugin(str(node_payload.get("template_id") or ""))
        cache = TempCache(cache_root)
        context = PluginExecutionContext.from_resolved_inputs(
            execution_id=execution_id,
            ui_session_id=ui_session_id,
            node_payload=node_payload,
            cache=cache,
            resolved_inputs=resolved_inputs,
        )
        if plugin.should_preload_model(context):
            model_loaded = _maybe_load_model(str(plugin.model_key or ""))
        try:
            result = _coerce_execution_result(plugin.execute(context))
        finally:
            _cleanup_model(str(plugin.model_key or ""))

        result_queue.put(
            {
                "success": True,
                "summary": result.summary,
                "outputs": list(result.outputs),
                "started_at": started_at,
                "finished_at": time.time(),
                "metadata": {
                    "template_id": plugin.template_id,
                    "executor_kind": plugin.executor_kind,
                    "model_loaded": model_loaded,
                    **dict(result.metadata or {}),
                },
            }
        )
    except Exception as exc:
        if plugin is not None:
            _cleanup_model(str(plugin.model_key or ""))
        result_queue.put(
            {
                "success": False,
                "error": str(exc),
                "traceback": traceback.format_exc(),
                "started_at": started_at,
                "finished_at": time.time(),
            }
        )



def _coerce_execution_result(value: Any) -> PluginExecutionResult:
    if isinstance(value, PluginExecutionResult):
        return value
    if isinstance(value, tuple) and len(value) == 2:
        outputs, summary = value
        return PluginExecutionResult(outputs=list(outputs or []), summary=str(summary or ""))
    if isinstance(value, dict):
        return PluginExecutionResult(
            outputs=list(value.get("outputs") or []),
            summary=str(value.get("summary") or ""),
            metadata=dict(value.get("metadata") or {}),
        )
    raise TypeError(f"Unsupported plugin execution result: {type(value).__name__}")



def _maybe_load_model(model_key: str) -> bool:
    if not model_key:
        return False
    ensure_router_registry()
    try:
        from core.jarvis.glm.inference_router import router

        return bool(router.load_model(model_key))
    except Exception:
        return False



def _cleanup_model(model_key: str) -> None:
    if not model_key:
        return
    try:
        from core.jarvis.glm.inference_router import router

        router.unload_model(model_key)
    except Exception:
        pass

    try:
        import torch

        if hasattr(torch, "cuda") and hasattr(torch.cuda, "empty_cache"):
            torch.cuda.empty_cache()
    except Exception:
        pass


__all__ = ["run_node_process"]

