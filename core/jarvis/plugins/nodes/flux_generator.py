from __future__ import annotations

from core.jarvis.glm.inference_router import router
from core.jarvis.plugins.base import (
    BaseNodePlugin,
    PluginConfigField,
    PluginExecutionContext,
    PluginExecutionResult,
    PluginPortSpec,
)


class FluxGeneratorNodePlugin(BaseNodePlugin):
    template_id = "flux_generator"
    title = "FLUX Generator"
    accent = "#FFB347"
    default_size = (250.0, 150.0)
    description = "Generate an image from a prompt through the VRAM-multiplexed FLUX lane."
    sort_order = 30

    executor_kind = "gpu_model"
    device_preference = "gpu"
    model_key = "genesis_vision"
    router_model_id = "FLUX.1-dev"
    prefetch_key = "genesis_vision"
    timeout_sec = 300

    input_ports = (PluginPortSpec("prompt", "Prompt", "input", "text", required=True),)
    output_ports = (PluginPortSpec("image_path", "Image Path", "output", "text"),)
    default_config = {"steps": 20, "guidance_scale": 3.5, "seed": -1}
    config_fields = (
        PluginConfigField(
            "steps",
            "Steps",
            "int",
            default=20,
            minimum=1,
            maximum=100,
            step=1,
            help_text="Number of FLUX inference steps.",
        ),
        PluginConfigField(
            "guidance_scale",
            "Guidance",
            "float",
            default=3.5,
            minimum=0.0,
            maximum=20.0,
            step=0.1,
            help_text="Classifier-free guidance scale.",
        ),
        PluginConfigField(
            "seed",
            "Seed",
            "int",
            default=-1,
            minimum=-1,
            maximum=2147483647,
            step=1,
            help_text="-1 uses a random seed; any non-negative value is deterministic.",
        ),
    )

    def should_preload_model(self, context: PluginExecutionContext) -> bool:
        return False

    def execute(self, context: PluginExecutionContext) -> PluginExecutionResult:
        config = self.resolve_config(context.config)
        prompt = context.first_text("prompt", "input", "payload")
        if not prompt:
            raise ValueError("FluxGeneratorNodePlugin requires a prompt input.")

        image_path = router.generate_image(
            prompt,
            steps=int(config.get("steps", 20) or 20),
            guidance_scale=float(config.get("guidance_scale", 3.5) or 3.5),
            seed=int(config.get("seed", -1) or -1),
            model_key=self.model_key,
        )
        summary = f"FLUX generated an image at {image_path}."
        outputs = [
            context.write_artifact(
                "image_path",
                image_path,
                "text",
                summary=summary,
                metadata={"kind": "image_path", "model_key": self.model_key},
            )
        ]
        return PluginExecutionResult(outputs=outputs, summary=summary, metadata={"config": config})


__all__ = ["FluxGeneratorNodePlugin"]
