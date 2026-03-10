from __future__ import annotations

import time

from core.jarvis.plugins.base import BaseNodePlugin, PluginExecutionContext, PluginExecutionResult, PluginPortSpec


class OmniAgentNodePlugin(BaseNodePlugin):
    template_id = "omni_agent"
    title = "Omni-Agent"
    accent = "#6EC1FF"
    default_size = (240.0, 150.0)
    description = "Primary orchestration node for text-first planning flows."
    sort_order = 10

    executor_kind = "gpu_model"
    device_preference = "gpu"
    model_key = "omni_agent/default"
    router_model_id = "qwen2.5:7b"
    prefetch_key = "omni_agent/default"
    timeout_sec = 180

    input_ports = (
        PluginPortSpec("prompt", "Prompt", "input", "text", required=True),
        PluginPortSpec("context", "Context", "input", "json"),
    )
    output_ports = (
        PluginPortSpec("response", "Response", "output", "text", multiple=True),
        PluginPortSpec("artifact", "Artifact", "output", "json", multiple=True),
    )
    default_config = {"mode": "chat"}

    def execute(self, context: PluginExecutionContext) -> PluginExecutionResult:
        prompt = context.first_text("prompt", "topic", "draft", "query", "payload")
        upstream_context = context.first_value("context", "matches")
        context_summary = self.summarize_value(upstream_context)
        summary = f"Omni-Agent processed prompt length {len(prompt)} with {context_summary}."
        response = (
            "Omni-Agent execution complete.\n"
            f"Prompt: {prompt or '[empty prompt]'}\n"
            f"Context Summary: {context_summary}\n"
            "Response: This execution lane is wired for backend DAG orchestration and returned a structured local synthesis."
        )

        chunks = [chunk for chunk in response.splitlines(keepends=True) if chunk]
        self.stream_to_umb(context, "response", chunks, metadata={"template_id": self.template_id})

        artifact = {
            "prompt": prompt,
            "context_summary": context_summary,
            "mode": context.config.get("mode", "chat"),
            "timestamp": time.time(),
        }
        outputs = [
            context.write_artifact(
                "response",
                response,
                "text",
                summary=summary,
                metadata={"kind": "response"},
            ),
            context.write_artifact(
                "artifact",
                artifact,
                "json",
                summary="Omni-Agent artifact generated.",
                metadata={"kind": "artifact"},
            ),
        ]
        return PluginExecutionResult(outputs=outputs, summary=summary)


__all__ = ["OmniAgentNodePlugin"]
