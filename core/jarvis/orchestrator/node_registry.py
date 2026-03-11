from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from core.jarvis.plugins.registry import get_node_plugin, iter_node_plugins


@dataclass(frozen=True)
class NodeExecutionDefinition:
    template_id: str
    title: str
    executor_kind: str
    device_preference: str
    model_key: str = ""
    router_model_id: str = ""
    prefetch_key: str = ""
    footprint_mb: int = 0
    timeout_sec: int = 120
    artifact_mode: str = "file_pointer"
    input_ports: tuple[str, ...] = field(default_factory=tuple)
    output_ports: tuple[str, ...] = field(default_factory=tuple)
    prefetch_paths: tuple[str, ...] = field(default_factory=tuple)

    def runtime_manifest(self) -> dict[str, Any]:
        return {
            "executor_kind": self.executor_kind,
            "device_preference": self.device_preference,
            "model_key": self.model_key,
            "prefetch_key": self.prefetch_key,
            "footprint_mb": int(self.footprint_mb),
            "timeout_sec": int(self.timeout_sec),
            "artifact_mode": self.artifact_mode,
        }

    def router_manifest(self) -> dict[str, Any] | None:
        if not self.model_key or not self.router_model_id:
            return None
        target = self.device_preference.lower()
        footprint_mb = int(self.footprint_mb or 0)
        if target == "gpu":
            footprint_mb = max(512, footprint_mb)
        return {
            "id": self.router_model_id,
            "footprint_mb": footprint_mb,
            "lane": "matrix",
            "target": target,
            "label": self.title,
        }



def _definition_from_plugin(plugin) -> NodeExecutionDefinition:
    return NodeExecutionDefinition(
        template_id=str(plugin.template_id),
        title=str(plugin.title),
        executor_kind=str(plugin.executor_kind or "cpu"),
        device_preference=str(plugin.device_preference or "cpu"),
        model_key=str(plugin.model_key or ""),
        router_model_id=str(plugin.router_model_id or ""),
        prefetch_key=str(plugin.prefetch_key or ""),
        footprint_mb=int(getattr(plugin, "footprint_mb", 0) or 0),
        timeout_sec=int(plugin.timeout_sec),
        artifact_mode=str(plugin.artifact_mode or "file_pointer"),
        input_ports=tuple(port.port_id for port in plugin.input_ports),
        output_ports=tuple(port.port_id for port in plugin.output_ports),
        prefetch_paths=tuple(getattr(plugin, "prefetch_paths", ()) or ()),
    )



def iter_node_definitions(*, force_reload: bool = False) -> tuple[NodeExecutionDefinition, ...]:
    return tuple(_definition_from_plugin(plugin) for plugin in iter_node_plugins(force_reload=force_reload))



def get_node_definition(template_id: str) -> NodeExecutionDefinition:
    return _definition_from_plugin(get_node_plugin(template_id))



def normalize_node_payload(node_payload: dict[str, Any]) -> dict[str, Any]:
    node_id = str(node_payload.get("id") or "").strip()
    template_id = str(node_payload.get("template_id") or "").strip()
    if not node_id or not template_id:
        raise ValueError("Each blueprint node requires id and template_id.")

    definition = get_node_definition(template_id)
    return {
        "id": node_id,
        "template_id": template_id,
        "title": str(node_payload.get("title") or definition.title),
        "position": dict(node_payload.get("position") or {}),
        "size": dict(node_payload.get("size") or {}),
        "ports": list(node_payload.get("ports") or []),
        "config": dict(node_payload.get("config") or {}),
        "runtime": definition.runtime_manifest(),
    }



def ensure_router_registry() -> None:
    try:
        from core.jarvis.glm.inference_router import router
    except Exception:
        return

    for definition in iter_node_definitions():
        manifest = definition.router_manifest()
        if manifest is None:
            continue
        if definition.model_key not in getattr(router, "registry", {}):
            router.registry[definition.model_key] = manifest


__all__ = [
    "NodeExecutionDefinition",
    "ensure_router_registry",
    "get_node_definition",
    "iter_node_definitions",
    "normalize_node_payload",
]
