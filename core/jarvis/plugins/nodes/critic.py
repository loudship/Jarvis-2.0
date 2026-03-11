from __future__ import annotations

from core.jarvis.plugins.base import BaseNodePlugin, PluginExecutionContext, PluginExecutionResult, PluginPortSpec


class CriticNodePlugin(BaseNodePlugin):
    template_id = "critic"
    title = "Critic"
    accent = "#F2994A"
    default_size = (220.0, 140.0)
    description = "Reviews a draft and returns feedback."
    sort_order = 30

    executor_kind = "gpu_model"
    device_preference = "gpu"
    model_key = "critic/default"
    router_model_id = "qwen2.5:7b"
    prefetch_key = "critic/default"
    footprint_mb = 512
    timeout_sec = 150

    input_ports = (PluginPortSpec("draft", "Draft", "input", "text", required=True),)
    output_ports = (PluginPortSpec("notes", "Notes", "output", "text", multiple=True),)
    default_config = {"tone": "constructive"}

    def execute(self, context: PluginExecutionContext) -> PluginExecutionResult:
        draft = context.first_text("draft", "response", "prompt")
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
        outputs = [
            context.write_artifact(
                "notes",
                critique,
                "text",
                summary=summary,
                metadata={"kind": "notes"},
            )
        ]
        return PluginExecutionResult(outputs=outputs, summary=summary)


__all__ = ["CriticNodePlugin"]
