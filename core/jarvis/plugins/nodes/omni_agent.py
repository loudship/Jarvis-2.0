from __future__ import annotations

import json
import time

from core.jarvis.glm.inference_router import router
from core.jarvis.orchestrator.node_registry import ensure_router_registry
from core.jarvis.plugins.base import (
    BaseNodePlugin,
    PluginConfigField,
    PluginExecutionContext,
    PluginExecutionResult,
    PluginPortSpec,
)


class OmniAgentNodePlugin(BaseNodePlugin):
    template_id = "omni_agent"
    title = "Omni-Agent"
    accent = "#6EC1FF"
    default_size = (240.0, 150.0)
    description = "Primary orchestration node for text-first planning flows."
    sort_order = 10

    executor_kind = "gpu_model"
    device_preference = "gpu"
    model_key = "elysium_core"
    router_model_id = "Qwen3.5-35B-A3B-MoE"
    prefetch_key = "elysium_core"
    timeout_sec = 180

    input_ports = (
        PluginPortSpec("prompt", "Prompt", "input", "text", required=True),
        PluginPortSpec("context", "Context", "input", "json"),
    )
    output_ports = (
        PluginPortSpec("response", "Response", "output", "text", multiple=True),
        PluginPortSpec("artifact", "Artifact", "output", "json", multiple=True),
    )
    default_config = {"mode": "chat", "temperature": 0.2, "top_k": 40, "context_window": 4096}
    config_fields = (
        PluginConfigField(
            "mode",
            "Mode",
            "select",
            default="chat",
            options=(("chat", "Chat"), ("analysis", "Analysis"), ("draft", "Draft")),
            help_text="Controls the Omni-Agent response posture.",
        ),
        PluginConfigField(
            "temperature",
            "Temperature",
            "float",
            default=0.2,
            minimum=0.0,
            maximum=1.5,
            step=0.05,
            help_text="Higher values increase response variance.",
        ),
        PluginConfigField(
            "top_k",
            "Top-K",
            "int",
            default=40,
            minimum=1,
            maximum=200,
            step=1,
            help_text="Sampling cut-off used by the Omni-Agent lane.",
        ),
        PluginConfigField(
            "context_window",
            "Context Window",
            "int",
            default=4096,
            minimum=1024,
            maximum=32768,
            step=512,
            help_text="True llama-cpp context window (n_ctx) used for this execution.",
        ),
    )

    def should_preload_model(self, context: PluginExecutionContext) -> bool:
        return False

    def execute(self, context: PluginExecutionContext) -> PluginExecutionResult:
        config = self.resolve_config(context.config)
        prompt = context.first_text("prompt", "topic", "draft", "query", "payload")
        upstream_context = context.first_value("context", "matches")
        context_text = self._context_text(upstream_context)
        context_summary = self.summarize_value(upstream_context)
        mode = str(config.get("mode") or "chat")
        temperature = float(config.get("temperature", 0.2) or 0.2)
        top_k = int(config.get("top_k", 40) or 40)
        context_window = int(config.get("context_window", 4096) or 4096)

        ensure_router_registry()
        system_prompt = self._build_system_prompt(mode=mode, context_summary=context_summary)
        user_prompt = self._build_user_prompt(prompt=prompt, context_text=context_text)

        chunks = list(
            router.stream_generate(
                self.model_key,
                user_prompt,
                system_prompt=system_prompt,
                temperature=temperature,
                top_k=top_k,
                context_window=context_window,
                max_tokens=768,
                lane="realtime",
            )
        )
        response = "".join(chunks).strip()
        if not response:
            response = "[no response generated]"
            chunks = [response]

        self.stream_to_umb(
            context,
            "response",
            chunks,
            metadata={
                "template_id": self.template_id,
                "mode": mode,
                "temperature": temperature,
                "top_k": top_k,
                "context_window": context_window,
                "model_key": self.model_key,
            },
        )

        summary = (
            f"Omni-Agent generated {len(response)} chars in {mode} mode "
            f"(temp={temperature:.2f}, top_k={top_k}, n_ctx={context_window}) with {context_summary}."
        )
        artifact = {
            "prompt": prompt,
            "context_summary": context_summary,
            "mode": mode,
            "temperature": temperature,
            "top_k": top_k,
            "context_window": context_window,
            "model_key": self.model_key,
            "response": response,
            "timestamp": time.time(),
        }
        outputs = [
            context.write_artifact(
                "response",
                response,
                "text",
                summary=summary,
                metadata={
                    "kind": "response",
                    "temperature": temperature,
                    "top_k": top_k,
                    "context_window": context_window,
                    "mode": mode,
                    "model_key": self.model_key,
                },
            ),
            context.write_artifact(
                "artifact",
                artifact,
                "json",
                summary="Omni-Agent artifact generated.",
                metadata={
                    "kind": "artifact",
                    "mode": mode,
                    "temperature": temperature,
                    "top_k": top_k,
                    "context_window": context_window,
                },
            ),
        ]
        return PluginExecutionResult(outputs=outputs, summary=summary, metadata={"config": config})

    @staticmethod
    def _context_text(upstream_context) -> str:
        if upstream_context is None:
            return ""
        if isinstance(upstream_context, str):
            return upstream_context.strip()
        if isinstance(upstream_context, (dict, list)):
            return json.dumps(upstream_context, ensure_ascii=False, indent=2)
        return str(upstream_context)

    @staticmethod
    def _build_system_prompt(*, mode: str, context_summary: str) -> str:
        mode_text = {
            "analysis": "Analyze carefully, cite the provided context, and stay precise.",
            "draft": "Draft a polished, useful response grounded in the provided context.",
            "chat": "Answer conversationally while staying grounded in the provided context.",
        }.get(str(mode).strip().lower(), "Answer conversationally while staying grounded in the provided context.")
        return (
            "You are Jarvis, the Matrix Omni-Agent running through the local inference router. "
            "Use the supplied context when present, avoid fabricating system state, and produce a direct answer. "
            "To generate an image, output EXACTLY this JSON and nothing else: {\"action\": \"generate_image\", \"prompt\": \"detailed image description\"}. "
            f"Execution posture: {mode_text} Upstream context summary: {context_summary}."
        )

    @staticmethod
    def _build_user_prompt(*, prompt: str, context_text: str) -> str:
        base_prompt = str(prompt or "").strip() or "[empty prompt]"
        if not context_text:
            return base_prompt
        return f"Context:\n{context_text}\n\nUser Request:\n{base_prompt}"


__all__ = ["OmniAgentNodePlugin"]

