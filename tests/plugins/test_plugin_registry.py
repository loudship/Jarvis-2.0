from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from core.jarvis.plugins.registry import clear_plugin_registry_cache, get_plugin_errors, load_node_plugins


class PluginRegistryTests(unittest.TestCase):
    def test_load_node_plugins_discovers_valid_modules_and_rejects_duplicates(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir)
            valid_plugin = tmp_path / "alpha.py"
            valid_plugin.write_text(
                "\n".join(
                    [
                        "from core.jarvis.plugins.base import BaseNodePlugin, PluginExecutionContext, PluginExecutionResult, PluginPortSpec",
                        "",
                        "class AlphaPlugin(BaseNodePlugin):",
                        "    template_id = 'alpha'",
                        "    title = 'Alpha'",
                        "    input_ports = (PluginPortSpec('prompt', 'Prompt', 'input', 'text'),)",
                        "    output_ports = (PluginPortSpec('result', 'Result', 'output', 'text'),)",
                        "",
                        "    def execute(self, context: PluginExecutionContext) -> PluginExecutionResult:",
                        "        return PluginExecutionResult(summary='ok')",
                    ]
                ),
                encoding="utf-8",
            )
            duplicate_plugin = tmp_path / "duplicate.py"
            duplicate_plugin.write_text(
                valid_plugin.read_text(encoding="utf-8").replace("AlphaPlugin", "DuplicatePlugin"),
                encoding="utf-8",
            )
            broken_plugin = tmp_path / "broken.py"
            broken_plugin.write_text("raise RuntimeError('boom')\n", encoding="utf-8")

            clear_plugin_registry_cache(plugin_root=tmp_path)
            with self.assertLogs("Node_Plugin_Registry", level="ERROR") as log_context:
                plugins = load_node_plugins(force_reload=True, plugin_root=tmp_path)

            self.assertEqual(["alpha"], list(plugins))
            errors = get_plugin_errors(plugin_root=tmp_path)
            self.assertEqual(2, len(errors))
            self.assertTrue(any("Duplicate node plugin template_id 'alpha'" in message for message in errors))
            self.assertTrue(any("Failed to load node plugin module" in message for message in errors))
            self.assertTrue(any("Duplicate node plugin template_id 'alpha'" in message for message in log_context.output))
            self.assertTrue(any("Failed to load node plugin module" in message for message in log_context.output))


if __name__ == "__main__":
    unittest.main()
