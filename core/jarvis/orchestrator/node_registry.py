from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class NodeExecutionDefinition:
    template_id: str
    title: str
    executor_kind: str
    device_preference: str
    model_key: str = ""
    router_model_id: str = ""
    prefetch_key: str = ""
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
            "timeout_sec": int(self.timeout_sec),
            "artifact_mode": self.artifact_mode,
        }

    def router_manifest(self) -> dict[str, Any] | None:
        if not self.model_key or not self.router_model_id:
            return None
        return {
            "id": self.router_model_id,
            "footprint_mb": 0,
            "lane": "matrix",
            "target": self.device_preference.lower(),
            "label": self.title,
        }


NODE_DEFINITIONS: dict[str, NodeExecutionDefinition] = {
    "omni_agent": NodeExecutionDefinition(
        template_id="omni_agent",
        title="Omni-Agent",
        executor_kind="gpu_model",
        device_preference="gpu",
        model_key="omni_agent/default",
        router_model_id="qwen2.5:7b",
        prefetch_key="omni_agent/default",
        timeout_sec=180,
        input_ports=("prompt", "context"),
        output_ports=("response", "artifact"),
    ),
    "librarian": NodeExecutionDefinition(
        template_id="librarian",
        title="Librarian",
        executor_kind="lore_lookup",
        device_preference="cpu",
        model_key="librarian/default",
        router_model_id="qwen2.5:7b",
        prefetch_key="librarian/default",
        timeout_sec=90,
        input_ports=("query",),
        output_ports=("context",),
    ),
    "critic": NodeExecutionDefinition(
        template_id="critic",
        title="Critic",
        executor_kind="gpu_model",
        device_preference="gpu",
        model_key="critic/default",
        router_model_id="qwen2.5:7b",
        prefetch_key="critic/default",
        timeout_sec=150,
        input_ports=("draft",),
        output_ports=("notes",),
    ),
    "researcher": NodeExecutionDefinition(
        template_id="researcher",
        title="Researcher",
        executor_kind="gpu_model",
        device_preference="gpu",
        model_key="researcher/default",
        router_model_id="qwen2.5:7b",
        prefetch_key="researcher/default",
        timeout_sec=180,
        input_ports=("topic",),
        output_ports=("findings",),
    ),
    "semantic_search": NodeExecutionDefinition(
        template_id="semantic_search",
        title="Semantic Search",
        executor_kind="semantic_search",
        device_preference="cpu",
        model_key="semantic_search/default",
        router_model_id="qwen2.5:7b",
        prefetch_key="semantic_search/default",
        timeout_sec=120,
        input_ports=("query",),
        output_ports=("matches",),
    ),
    "shell_tool": NodeExecutionDefinition(
        template_id="shell_tool",
        title="Shell Tool",
        executor_kind="shell",
        device_preference="cpu",
        timeout_sec=60,
        input_ports=("payload",),
        output_ports=("result",),
    ),
}


def get_node_definition(template_id: str) -> NodeExecutionDefinition:
    try:
        return NODE_DEFINITIONS[str(template_id)]
    except KeyError as exc:
        raise ValueError(f"Unknown node template '{template_id}'.") from exc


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

    for definition in NODE_DEFINITIONS.values():
        manifest = definition.router_manifest()
        if manifest is None:
            continue
        if definition.model_key not in getattr(router, "registry", {}):
            router.registry[definition.model_key] = manifest


__all__ = [
    "NODE_DEFINITIONS",
    "NodeExecutionDefinition",
    "ensure_router_registry",
    "get_node_definition",
    "normalize_node_payload",
]
