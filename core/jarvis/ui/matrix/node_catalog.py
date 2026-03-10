from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from core.jarvis.ui.matrix.pipeline_blueprint import PortSpec, PortType


@dataclass(frozen=True)
class NodeTemplate:
    template_id: str
    title: str
    accent: str
    default_size: tuple[float, float]
    inputs: tuple[PortSpec, ...] = field(default_factory=tuple)
    outputs: tuple[PortSpec, ...] = field(default_factory=tuple)
    config: dict[str, Any] = field(default_factory=dict)
    runtime: dict[str, Any] = field(default_factory=dict)
    description: str = ""

    def all_ports(self) -> tuple[PortSpec, ...]:
        return self.inputs + self.outputs


NODE_TEMPLATES: tuple[NodeTemplate, ...] = (
    NodeTemplate(
        template_id="omni_agent",
        title="Omni-Agent",
        accent="#6EC1FF",
        default_size=(240.0, 150.0),
        inputs=(
            PortSpec("prompt", "Prompt", "input", PortType.TEXT, required=True),
            PortSpec("context", "Context", "input", PortType.JSON),
        ),
        outputs=(
            PortSpec("response", "Response", "output", PortType.TEXT, multiple=True),
            PortSpec("artifact", "Artifact", "output", PortType.JSON, multiple=True),
        ),
        config={"mode": "chat"},
        runtime={
            "executor_kind": "gpu_model",
            "device_preference": "gpu",
            "model_key": "omni_agent/default",
            "prefetch_key": "omni_agent/default",
            "timeout_sec": 180,
            "artifact_mode": "file_pointer",
        },
        description="Primary orchestration node for text-first planning flows.",
    ),
    NodeTemplate(
        template_id="librarian",
        title="Librarian",
        accent="#84DCC6",
        default_size=(220.0, 140.0),
        inputs=(PortSpec("query", "Query", "input", PortType.TEXT, required=True),),
        outputs=(PortSpec("context", "Context", "output", PortType.JSON, multiple=True),),
        config={"source": "umb"},
        runtime={
            "executor_kind": "lore_lookup",
            "device_preference": "cpu",
            "model_key": "librarian/default",
            "prefetch_key": "librarian/default",
            "timeout_sec": 90,
            "artifact_mode": "file_pointer",
        },
        description="Queries local lore and returns structured context.",
    ),
    NodeTemplate(
        template_id="critic",
        title="Critic",
        accent="#F2994A",
        default_size=(220.0, 140.0),
        inputs=(PortSpec("draft", "Draft", "input", PortType.TEXT, required=True),),
        outputs=(PortSpec("notes", "Notes", "output", PortType.TEXT, multiple=True),),
        config={"tone": "constructive"},
        runtime={
            "executor_kind": "gpu_model",
            "device_preference": "gpu",
            "model_key": "critic/default",
            "prefetch_key": "critic/default",
            "timeout_sec": 150,
            "artifact_mode": "file_pointer",
        },
        description="Reviews a draft and returns feedback.",
    ),
    NodeTemplate(
        template_id="researcher",
        title="Researcher",
        accent="#BB8CEE",
        default_size=(220.0, 140.0),
        inputs=(PortSpec("topic", "Topic", "input", PortType.TEXT, required=True),),
        outputs=(PortSpec("findings", "Findings", "output", PortType.TEXT, multiple=True),),
        config={"scope": "local_only"},
        runtime={
            "executor_kind": "gpu_model",
            "device_preference": "gpu",
            "model_key": "researcher/default",
            "prefetch_key": "researcher/default",
            "timeout_sec": 180,
            "artifact_mode": "file_pointer",
        },
        description="Builds local-only research packets from indexed material.",
    ),
    NodeTemplate(
        template_id="semantic_search",
        title="Semantic Search",
        accent="#4CB6CB",
        default_size=(230.0, 140.0),
        inputs=(PortSpec("query", "Query", "input", PortType.TEXT, required=True),),
        outputs=(PortSpec("matches", "Matches", "output", PortType.JSON, multiple=True),),
        config={"top_k": 5},
        runtime={
            "executor_kind": "semantic_search",
            "device_preference": "cpu",
            "model_key": "semantic_search/default",
            "prefetch_key": "semantic_search/default",
            "timeout_sec": 120,
            "artifact_mode": "file_pointer",
        },
        description="Runs vector search and yields structured matches.",
    ),
    NodeTemplate(
        template_id="shell_tool",
        title="Shell Tool",
        accent="#9AA5B1",
        default_size=(220.0, 140.0),
        inputs=(PortSpec("payload", "Payload", "input", PortType.ANY, multiple=True),),
        outputs=(PortSpec("result", "Result", "output", PortType.TEXT, multiple=True),),
        config={"executor": "local_shell"},
        runtime={
            "executor_kind": "shell",
            "device_preference": "cpu",
            "model_key": "",
            "prefetch_key": "",
            "timeout_sec": 60,
            "artifact_mode": "file_pointer",
        },
        description="Terminal-adjacent utility node for local tooling.",
    ),
)

NODE_TEMPLATE_MAP = {template.template_id: template for template in NODE_TEMPLATES}


def iter_node_templates() -> tuple[NodeTemplate, ...]:
    return NODE_TEMPLATES


def get_node_template(template_id: str) -> NodeTemplate:
    try:
        return NODE_TEMPLATE_MAP[template_id]
    except KeyError as exc:
        raise ValueError(f"Unknown node template '{template_id}'.") from exc


__all__ = ["NodeTemplate", "NODE_TEMPLATES", "get_node_template", "iter_node_templates"]
