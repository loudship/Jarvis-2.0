from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from core.jarvis.orchestrator.temp_cache import TempCache
from core.jarvis.plugins.base import PluginExecutionContext
from core.jarvis.plugins.nodes.flux_generator import FluxGeneratorNodePlugin
from core.jarvis.plugins.nodes.vision_analyzer import VisionAnalyzerNodePlugin
from core.jarvis.ui.matrix import node_catalog


class VisionAndFluxPluginTests(unittest.TestCase):
    def test_node_catalog_exposes_flux_and_vision_templates(self) -> None:
        templates = {template.template_id: template for template in node_catalog.iter_node_templates(force_reload=True)}

        self.assertIn("flux_generator", templates)
        self.assertIn("vision_analyzer", templates)
        self.assertEqual(["steps", "guidance_scale", "seed"], [field.field_id for field in templates["flux_generator"].config_schema])
        self.assertEqual(["prompt"], [port.port_id for port in templates["flux_generator"].inputs])
        self.assertEqual(["image_path"], [port.port_id for port in templates["flux_generator"].outputs])
        self.assertEqual(["image_path", "prompt"], [port.port_id for port in templates["vision_analyzer"].inputs])
        self.assertEqual(["analysis"], [port.port_id for port in templates["vision_analyzer"].outputs])

    def test_flux_generator_executes_through_router_without_preload(self) -> None:
        plugin = FluxGeneratorNodePlugin()
        self.assertFalse(plugin.should_preload_model(None))

        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir)
            cache = TempCache(tmp_path / "cache")
            prompt_manifest = cache.write_artifact("exec-1", "input", "prompt", "draw a nebula", "text", summary="prompt")
            context = PluginExecutionContext.from_resolved_inputs(
                execution_id="exec-1",
                ui_session_id="ui-1",
                node_payload={"id": "flux-node", "template_id": "flux_generator", "config": {"steps": 30, "guidance_scale": 4.0, "seed": 99}},
                cache=cache,
                resolved_inputs=[{**prompt_manifest, "target_port_id": "prompt"}],
            )
            output_path = "C:/Jarvis/workspace/output/test_flux.png"

            with mock.patch("core.jarvis.plugins.nodes.flux_generator.router.generate_image", return_value=output_path) as generate_image:
                result = plugin.execute(context)
                manifest = result.outputs[0]
                payload_text = Path(manifest["file_path"]).read_text(encoding="utf-8")

        self.assertEqual(1, len(result.outputs))
        generate_image.assert_called_once_with(
            "draw a nebula",
            steps=30,
            guidance_scale=4.0,
            seed=99,
            model_key="genesis_vision",
        )
        self.assertEqual("text", manifest["payload_type"])
        self.assertEqual(output_path, payload_text)

    def test_vision_analyzer_executes_through_router_without_preload(self) -> None:
        plugin = VisionAnalyzerNodePlugin()
        self.assertFalse(plugin.should_preload_model(None))

        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir)
            cache = TempCache(tmp_path / "cache")
            image_manifest = cache.write_artifact("exec-2", "input", "image_path", "C:/Jarvis/workspace/output/source.png", "text", summary="image")
            prompt_manifest = cache.write_artifact("exec-2", "input", "prompt", "Describe the palette", "text", summary="prompt")
            context = PluginExecutionContext.from_resolved_inputs(
                execution_id="exec-2",
                ui_session_id="ui-2",
                node_payload={"id": "vision-node", "template_id": "vision_analyzer", "config": {}},
                cache=cache,
                resolved_inputs=[
                    {**image_manifest, "target_port_id": "image_path"},
                    {**prompt_manifest, "target_port_id": "prompt"},
                ],
            )

            with mock.patch("core.jarvis.plugins.nodes.vision_analyzer.router.analyze_image", return_value="warm amber lighting") as analyze_image:
                result = plugin.execute(context)
                manifest = result.outputs[0]
                payload_text = Path(manifest["file_path"]).read_text(encoding="utf-8")

        self.assertEqual(1, len(result.outputs))
        analyze_image.assert_called_once_with(
            "C:/Jarvis/workspace/output/source.png",
            "Describe the palette",
            model_key="vision_vlm",
        )
        self.assertEqual("warm amber lighting", payload_text)


if __name__ == "__main__":
    unittest.main()

