from __future__ import annotations

import subprocess

from core.jarvis.plugins.base import BaseNodePlugin, PluginExecutionContext, PluginExecutionResult, PluginPortSpec


class ShellToolNodePlugin(BaseNodePlugin):
    template_id = "shell_tool"
    title = "Shell Tool"
    accent = "#9AA5B1"
    default_size = (220.0, 140.0)
    description = "Terminal-adjacent utility node for local tooling."
    sort_order = 60

    executor_kind = "shell"
    device_preference = "cpu"
    timeout_sec = 60

    input_ports = (PluginPortSpec("payload", "Payload", "input", "any", multiple=True),)
    output_ports = (PluginPortSpec("result", "Result", "output", "text", multiple=True),)
    default_config = {"executor": "local_shell"}

    def execute(self, context: PluginExecutionContext) -> PluginExecutionResult:
        payload = context.first_text("payload", "prompt", "query")
        command = context.config.get("command")
        output_text = f"Shell Tool received payload: {payload or '[empty payload]'}"
        if isinstance(command, list) and command:
            completed = subprocess.run(
                command,
                capture_output=True,
                text=True,
                timeout=min(int(context.config.get("timeout_sec", 30) or 30), 30),
            )
            stdout = str(completed.stdout or "").strip()
            stderr = str(completed.stderr or "").strip()
            output_text = stdout or stderr or f"Command exited with code {completed.returncode}."
        summary = "Shell Tool returned a local result."
        outputs = [
            context.write_artifact(
                "result",
                output_text,
                "text",
                summary=summary,
                metadata={"kind": "result"},
            )
        ]
        return PluginExecutionResult(outputs=outputs, summary=summary)


__all__ = ["ShellToolNodePlugin"]
