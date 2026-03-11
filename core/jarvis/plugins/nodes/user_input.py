from __future__ import annotations

from core.jarvis.plugins.base import (
    BaseNodePlugin,
    PluginConfigField,
    PluginExecutionContext,
    PluginExecutionResult,
    PluginPortSpec,
)


class UserInputNodePlugin(BaseNodePlugin):
    template_id = "user_input"
    title = "User Input"
    accent = "#8FA3BF"
    default_size = (220.0, 120.0)
    description = "Captures typed UI prompts and hands them to downstream nodes as file-backed text artifacts."
    sort_order = 5

    executor_kind = "cpu"
    device_preference = "cpu"
    timeout_sec = 30

    input_ports = ()
    output_ports = (PluginPortSpec("prompt", "Prompt", "output", "text", multiple=True),)
    default_config = {"prompt": "", "source": "matrix_chat"}
    config_fields = (
        PluginConfigField(
            "prompt",
            "Prompt",
            "text",
            default="",
            placeholder="Type the outbound user prompt...",
            help_text="Text payload handed to downstream nodes.",
        ),
        PluginConfigField(
            "source",
            "Source",
            "select",
            default="matrix_chat",
            options=(("matrix_chat", "Matrix Chat"), ("omni_agent_chat_dock", "Omni-Agent Dock"), ("node_canvas", "Node Canvas")),
            help_text="UI surface that captured the prompt.",
        ),
    )

    def execute(self, context: PluginExecutionContext) -> PluginExecutionResult:
        prompt = str(context.config.get("prompt") or "").strip()
        source = str(context.config.get("source") or "matrix_chat")
        summary = f"User input captured {len(prompt)} character(s) from {source}."
        outputs = [
            context.write_artifact(
                "prompt",
                prompt,
                "text",
                summary=summary,
                metadata={"kind": "user_input", "source": source},
            )
        ]
        return PluginExecutionResult(outputs=outputs, summary=summary)


__all__ = ["UserInputNodePlugin"]
