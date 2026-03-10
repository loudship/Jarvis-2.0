from __future__ import annotations

import unittest
from unittest import mock

from core.jarvis.plugins.base import BaseNodePlugin, PluginExecutionContext, PluginExecutionResult, PluginPortSpec
from core.jarvis.ui.matrix import node_catalog
from core.jarvis.ui.matrix.pipeline_blueprint import PortType


class DynamicCatalogPlugin(BaseNodePlugin):
    template_id = "dynamic_catalog"
    title = "Dynamic Catalog"
    accent = "#123456"
    default_size = (260.0, 180.0)
    description = "Generated entirely from plugin metadata."
    executor_kind = "gpu_model"
    device_preference = "gpu"
    model_key = "dynamic/default"
    prefetch_key = "dynamic/default"
    timeout_sec = 45
    input_ports = (PluginPortSpec("prompt", "Prompt", "input", "text", required=True),)
    output_ports = (PluginPortSpec("result", "Result", "output", "json", multiple=True),)
    default_config = {"mode": "test"}

    def execute(self, context: PluginExecutionContext) -> PluginExecutionResult:
        return PluginExecutionResult(summary="unused")


class NodeCatalogDynamicTests(unittest.TestCase):
    def test_node_catalog_uses_dynamic_plugin_registry(self) -> None:
        with mock.patch.object(node_catalog, "iter_node_plugins", return_value=(DynamicCatalogPlugin(),)):
            templates = node_catalog.iter_node_templates(force_reload=True)
            template = templates[0]

        self.assertEqual(1, len(templates))
        self.assertEqual("dynamic_catalog", template.template_id)
        self.assertEqual("Dynamic Catalog", template.title)
        self.assertEqual("#123456", template.accent)
        self.assertEqual((260.0, 180.0), template.default_size)
        self.assertEqual(PortType.TEXT, template.inputs[0].port_type)
        self.assertEqual(PortType.JSON, template.outputs[0].port_type)
        self.assertEqual({"mode": "test"}, template.config)
        self.assertEqual("dynamic/default", template.runtime["model_key"])
        self.assertEqual("Generated entirely from plugin metadata.", node_catalog.get_node_template("dynamic_catalog").description)


if __name__ == "__main__":
    unittest.main()
