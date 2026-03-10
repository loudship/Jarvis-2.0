from __future__ import annotations

import json
import subprocess
import time
import traceback
from pathlib import Path
from typing import Any

from core.jarvis.orchestrator.node_registry import ensure_router_registry, get_node_definition
from core.jarvis.orchestrator.temp_cache import TempCache
from core.jarvis.umb.umb_daemon import umb
from core.jarvis.umb.vector_engine import vector_engine


def run_node_process(
    result_queue,
    *,
    execution_id: str,
    node_payload: dict[str, Any],
    resolved_inputs: list[dict[str, Any]],
    cache_root: str,
) -> None:
    started_at = time.time()
    try:
        definition = get_node_definition(str(node_payload.get("template_id") or ""))
        cache = TempCache(cache_root)
        inputs = _load_inputs(resolved_inputs)
        model_loaded = _maybe_load_model(definition.model_key)
        outputs, summary = _execute_node(definition, node_payload, inputs)
        manifests = [
            cache.write_artifact(
                execution_id,
                str(node_payload.get("id") or "unknown"),
                output["port_id"],
                output["payload"],
                output["payload_type"],
                summary=output.get("summary") or summary,
                metadata=output.get("metadata") or {},
            )
            for output in outputs
        ]
        _cleanup_model(definition.model_key)
        result_queue.put(
            {
                "success": True,
                "summary": summary,
                "outputs": manifests,
                "started_at": started_at,
                "finished_at": time.time(),
                "metadata": {
                    "template_id": definition.template_id,
                    "executor_kind": definition.executor_kind,
                    "model_loaded": model_loaded,
                },
            }
        )
    except Exception as exc:
        result_queue.put(
            {
                "success": False,
                "error": str(exc),
                "traceback": traceback.format_exc(),
                "started_at": started_at,
                "finished_at": time.time(),
            }
        )


def _load_inputs(resolved_inputs: list[dict[str, Any]]) -> dict[str, list[Any]]:
    loaded: dict[str, list[Any]] = {}
    for item in resolved_inputs:
        port_id = str(item.get("target_port_id") or "input")
        loaded.setdefault(port_id, []).append(_read_pointer(item))
    return loaded


def _read_pointer(pointer: dict[str, Any]) -> Any:
    file_path = Path(str(pointer.get("file_path") or "")).expanduser()
    payload_type = str(pointer.get("payload_type") or "text").lower()
    if not file_path.exists():
        return None
    if payload_type == "json":
        return json.loads(file_path.read_text(encoding="utf-8"))
    return file_path.read_text(encoding="utf-8")


def _first_value(inputs: dict[str, list[Any]], *keys: str) -> Any:
    for key in keys:
        values = inputs.get(key) or []
        if values:
            return values[0]
    return None


def _first_text(inputs: dict[str, list[Any]], *keys: str) -> str:
    value = _first_value(inputs, *keys)
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    return json.dumps(value, ensure_ascii=False)


def _summarize_context(value: Any) -> str:
    if value is None:
        return "no upstream context"
    if isinstance(value, str):
        text = value.strip().replace("\n", " ")
        return text[:220] + ("..." if len(text) > 220 else "")
    if isinstance(value, list):
        return f"{len(value)} item(s)"
    if isinstance(value, dict):
        keys = list(value.keys())[:6]
        return f"keys={keys}"
    return str(value)


def _execute_node(definition, node_payload: dict[str, Any], inputs: dict[str, list[Any]]) -> tuple[list[dict[str, Any]], str]:
    template_id = definition.template_id
    config = dict(node_payload.get("config") or {})

    if template_id == "omni_agent":
        prompt = _first_text(inputs, "prompt", "topic", "draft", "query", "payload")
        context = _first_value(inputs, "context", "matches")
        summary = f"Omni-Agent processed prompt length {len(prompt)} with {_summarize_context(context)}."
        response = (
            "Omni-Agent execution complete.\n"
            f"Prompt: {prompt or '[empty prompt]'}\n"
            f"Context Summary: {_summarize_context(context)}\n"
            "Response: This execution lane is wired for backend DAG orchestration and returned a structured local synthesis."
        )
        artifact = {
            "prompt": prompt,
            "context_summary": _summarize_context(context),
            "mode": config.get("mode", "chat"),
            "timestamp": time.time(),
        }
        return [
            {"port_id": "response", "payload_type": "text", "payload": response, "summary": summary},
            {"port_id": "artifact", "payload_type": "json", "payload": artifact, "summary": "Omni-Agent artifact generated."},
        ], summary

    if template_id == "librarian":
        query = _first_text(inputs, "query", "prompt", "topic", "payload")
        like = f"%{query}%"
        rows = umb.execute_read(
            """
            SELECT entity_name, content
            FROM genesis_lore
            WHERE entity_name LIKE ? OR content LIKE ?
            ORDER BY id DESC
            LIMIT 5
            """,
            (like, like),
        )
        context = [
            {
                "entity_name": str(row["entity_name"] or ""),
                "content": str(row["content"] or "")[:1200],
            }
            for row in rows
        ]
        summary = f"Librarian returned {len(context)} context record(s) for '{query or 'empty query'}'."
        return [{"port_id": "context", "payload_type": "json", "payload": context, "summary": summary}], summary

    if template_id == "critic":
        draft = _first_text(inputs, "draft", "response", "prompt")
        sentences = max(1, draft.count(".") + draft.count("!") + draft.count("?")) if draft else 0
        notes = [
            "Lead with the strongest concrete claim sooner.",
            "Tighten sentence rhythm in the middle section.",
            "End with a clearer action or takeaway.",
        ]
        critique = (
            "Critic review complete.\n"
            f"Draft length: {len(draft)} characters across {sentences} sentence estimate(s).\n"
            + "\n".join(f"- {note}" for note in notes)
        )
        summary = "Critic generated heuristic review notes."
        return [{"port_id": "notes", "payload_type": "text", "payload": critique, "summary": summary}], summary

    if template_id == "researcher":
        topic = _first_text(inputs, "topic", "query", "prompt")
        matches = vector_engine.search_lore(topic or "jarvis", k=5)
        findings_lines = [f"- {item.get('summary') or item.get('text') or 'Match'}" for item in matches]
        findings = "Researcher findings:\n" + ("\n".join(findings_lines) if findings_lines else "- No indexed lore matches were found.")
        summary = f"Researcher gathered {len(matches)} local finding(s)."
        return [{"port_id": "findings", "payload_type": "text", "payload": findings, "summary": summary}], summary

    if template_id == "semantic_search":
        query = _first_text(inputs, "query", "prompt", "topic")
        top_k = int(config.get("top_k", 5) or 5)
        matches = vector_engine.search_lore(query or "jarvis", k=top_k)
        summary = f"Semantic search returned {len(matches)} match(es)."
        return [{"port_id": "matches", "payload_type": "json", "payload": matches, "summary": summary}], summary

    if template_id == "shell_tool":
        payload = _first_text(inputs, "payload", "prompt", "query")
        command = config.get("command")
        output_text = f"Shell Tool received payload: {payload or '[empty payload]'}"
        if isinstance(command, list) and command:
            completed = subprocess.run(command, capture_output=True, text=True, timeout=min(int(config.get("timeout_sec", 30) or 30), 30))
            stdout = str(completed.stdout or "").strip()
            stderr = str(completed.stderr or "").strip()
            output_text = stdout or stderr or f"Command exited with code {completed.returncode}."
        summary = "Shell Tool returned a local result."
        return [{"port_id": "result", "payload_type": "text", "payload": output_text, "summary": summary}], summary

    raise ValueError(f"Unsupported node template '{template_id}'.")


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
