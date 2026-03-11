from __future__ import annotations

from core.jarvis.plugins.base import BaseNodePlugin, PluginExecutionContext, PluginExecutionResult, PluginPortSpec
from core.jarvis.umb.vector_engine import vector_engine


class ResearcherNodePlugin(BaseNodePlugin):
    template_id = "researcher"
    title = "Researcher"
    accent = "#BB8CEE"
    default_size = (220.0, 140.0)
    description = "Builds local-only research packets from indexed material."
    sort_order = 40

    executor_kind = "gpu_model"
    device_preference = "gpu"
    model_key = "researcher/default"
    router_model_id = "qwen2.5:7b"
    prefetch_key = "researcher/default"
    footprint_mb = 512
    timeout_sec = 180

    input_ports = (PluginPortSpec("topic", "Topic", "input", "text", required=True),)
    output_ports = (PluginPortSpec("findings", "Findings", "output", "text", multiple=True),)
    default_config = {"scope": "local_only"}

    def execute(self, context: PluginExecutionContext) -> PluginExecutionResult:
        topic = context.first_text("topic", "query", "prompt")
        matches = vector_engine.search_lore(topic or "jarvis", k=5)
        findings_lines = [f"- {item.get('summary') or item.get('text') or 'Match'}" for item in matches]
        findings = "Researcher findings:\n" + ("\n".join(findings_lines) if findings_lines else "- No indexed lore matches were found.")
        summary = f"Researcher gathered {len(matches)} local finding(s)."
        outputs = [
            context.write_artifact(
                "findings",
                findings,
                "text",
                summary=summary,
                metadata={"kind": "findings"},
            )
        ]
        return PluginExecutionResult(outputs=outputs, summary=summary)


__all__ = ["ResearcherNodePlugin"]
