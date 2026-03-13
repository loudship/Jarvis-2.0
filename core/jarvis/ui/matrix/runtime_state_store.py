from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

DEFAULT_RUNTIME_STATE = Path("C:/Jarvis/run/matrix-runtime.json")


def resolve_runtime_state_path(path: str | Path | None = None) -> Path:
    if path is not None:
        return Path(path).expanduser()
    return Path(os.environ.get("JARVIS_MATRIX_STATE_PATH") or DEFAULT_RUNTIME_STATE).expanduser()


def load_runtime_state(path: str | Path | None = None) -> dict[str, Any]:
    state_path = resolve_runtime_state_path(path)
    if not state_path.exists():
        return {}
    try:
        payload = json.loads(state_path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    return payload if isinstance(payload, dict) else {}


def extract_blueprint_state(path: str | Path | None = None) -> dict[str, Any]:
    payload = load_runtime_state(path)
    blueprints = payload.get("blueprints")
    return dict(blueprints) if isinstance(blueprints, dict) else {}


def _atomic_write(payload: dict[str, Any], path: str | Path | None = None) -> Path:
    state_path = resolve_runtime_state_path(path)
    state_path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = state_path.with_suffix(state_path.suffix + ".tmp")
    temp_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    temp_path.replace(state_path)
    return state_path


def write_runtime_state_snapshot(snapshot: dict[str, Any], path: str | Path | None = None) -> Path:
    payload = dict(snapshot or {})
    blueprints = extract_blueprint_state(path)
    if blueprints:
        payload["blueprints"] = blueprints
    return _atomic_write(payload, path)


def persist_blueprint_state(
    graph_id: str,
    blueprint: dict[str, Any],
    *,
    source_execution_id: str,
    path: str | Path | None = None,
) -> Path:
    payload = load_runtime_state(path)
    blueprints = dict(payload.get("blueprints") or {})
    blueprints[str(graph_id)] = {
        "blueprint": dict(blueprint or {}),
        "source_execution_id": str(source_execution_id or ""),
        "updated_at": time.time(),
    }
    payload["blueprints"] = blueprints
    return _atomic_write(payload, path)


__all__ = [
    "DEFAULT_RUNTIME_STATE",
    "extract_blueprint_state",
    "load_runtime_state",
    "persist_blueprint_state",
    "resolve_runtime_state_path",
    "write_runtime_state_snapshot",
]
