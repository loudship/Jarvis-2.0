from __future__ import annotations

from core.jarvis.glm.inference_router import router
from core.jarvis.plugins.base import (
    BaseNodePlugin,
    PluginExecutionContext,
    PluginExecutionResult,
    PluginPortSpec,
)


class VisionAnalyzerNodePlugin(BaseNodePlugin):
    template_id = "vision_analyzer"
    title = "Vision Analyzer"
    accent = "#7ED6A7"
    default_size = (250.0, 150.0)
    description = "Analyze an image through the local LLaVA vision lane."
    sort_order = 31

    executor_kind = "gpu_model"
    device_preference = "gpu"
    model_key = "vision_vlm"
    router_model_id = "llava-v1.5-7b"
    prefetch_key = "vision_vlm"
    timeout_sec = 180

    input_ports = (
        PluginPortSpec("image_path", "Image Path", "input", "text", required=True),
        PluginPortSpec("prompt", "Prompt", "input", "text", required=True),
    )
    output_ports = (PluginPortSpec("analysis", "Analysis", "output", "text"),)

    def should_preload_model(self, context: PluginExecutionContext) -> bool:
        return False

    def execute(self, context: PluginExecutionContext) -> PluginExecutionResult:
        image_path = context.first_text("image_path", "image", "input")
        prompt = context.first_text("prompt", "query", "payload")
        if not image_path:
            raise ValueError("VisionAnalyzerNodePlugin requires an image_path input.")
        if not prompt:
            raise ValueError("VisionAnalyzerNodePlugin requires a prompt input.")

        analysis = router.analyze_image(image_path, prompt, model_key=self.model_key)
        summary = f"Vision analysis completed for {image_path}."
        outputs = [
            context.write_artifact(
                "analysis",
                analysis,
                "text",
                summary=summary,
                metadata={"kind": "analysis", "model_key": self.model_key},
            )
        ]
        return PluginExecutionResult(outputs=outputs, summary=summary)


__all__ = ["VisionAnalyzerNodePlugin"]
