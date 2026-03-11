from __future__ import annotations

import json
import queue
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from core.jarvis.orchestrator.node_worker import run_node_process
from core.jarvis.orchestrator.temp_cache import TempCache
from core.jarvis.plugins.base import BaseNodePlugin, PluginExecutionContext, PluginExecutionResult, PluginPortSpec


class PointerEchoPlugin(BaseNodePlugin):
    template_id = "custom_pointer"
    title = "Custom Pointer"
    input_ports = (PluginPortSpec("payload", "Payload", "input", "text"),)
    output_ports = (PluginPortSpec("result", "Result", "output", "json"),)

    def execute(self, context: PluginExecutionContext) -> PluginExecutionResult:
        pointer = context.first_pointer("payload")
        payload = {
            "lazy_before_read": bool(pointer is not None and not pointer._loaded),
            "payload": context.first_text("payload"),
        }
        outputs = [context.write_artifact("result", payload, "json", summary="Custom plugin complete.")]
        return PluginExecutionResult(outputs=outputs, summary="Custom plugin complete.")


class NoPreloadPlugin(BaseNodePlugin):
    template_id = "no_preload"
    title = "No Preload"
    model_key = "elysium_core"
    input_ports = (PluginPortSpec("prompt", "Prompt", "input", "text"),)
    output_ports = (PluginPortSpec("result", "Result", "output", "text"),)

    def should_preload_model(self, context: PluginExecutionContext) -> bool:
        return False

    def execute(self, context: PluginExecutionContext) -> PluginExecutionResult:
        outputs = [context.write_artifact("result", "ok", "text", summary="No preload path.")]
        return PluginExecutionResult(outputs=outputs, summary="No preload path.")


class BinaryPointerReaderPlugin(BaseNodePlugin):
    template_id = "binary_reader"
    title = "Binary Reader"
    input_ports = (
        PluginPortSpec("json_in", "JSON In", "input", "json"),
        PluginPortSpec("bin_in", "Binary In", "input", "any"),
    )
    output_ports = (PluginPortSpec("result", "Result", "output", "json"),)

    def execute(self, context: PluginExecutionContext) -> PluginExecutionResult:
        json_pointer = context.first_pointer("json_in")
        bin_pointer = context.first_pointer("bin_in")
        payload = {
            "json_lazy_before_read": bool(json_pointer is not None and not json_pointer._loaded),
            "binary_lazy_before_read": bool(bin_pointer is not None and not bin_pointer._loaded),
            "json_value": json_pointer.read_json() if json_pointer is not None else None,
            "binary_value": bin_pointer.read_bytes().decode("utf-8") if bin_pointer is not None else "",
        }
        outputs = [context.write_artifact("result", payload, "json", summary="Pointer contract verified.")]
        return PluginExecutionResult(outputs=outputs, summary="Pointer contract verified.")


class NodeWorkerPluginTests(unittest.TestCase):
    def test_run_node_process_executes_dynamic_plugin(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir)
            input_path = tmp_path / "payload.txt"
            input_path.write_text("hello from pointer", encoding="utf-8")
            result_queue: queue.Queue = queue.Queue()

            with mock.patch("core.jarvis.orchestrator.node_worker.get_node_plugin", return_value=PointerEchoPlugin()), mock.patch(
                "core.jarvis.orchestrator.node_worker._maybe_load_model", return_value=False
            ), mock.patch("core.jarvis.orchestrator.node_worker._cleanup_model", return_value=None):
                run_node_process(
                    result_queue,
                    execution_id="exec-1",
                    ui_session_id="ui-1",
                    node_payload={"id": "node-1", "template_id": "custom_pointer", "config": {}},
                    resolved_inputs=[
                        {
                            "target_port_id": "payload",
                            "output_port_id": "response",
                            "payload_type": "text",
                            "file_path": str(input_path),
                            "metadata": {},
                        }
                    ],
                    cache_root=str(tmp_path / "cache"),
                )

            result = result_queue.get_nowait()
            self.assertTrue(result["success"])
            self.assertEqual("Custom plugin complete.", result["summary"])
            self.assertEqual("custom_pointer", result["metadata"]["template_id"])

            manifest = result["outputs"][0]
            payload = json.loads((tmp_path / "cache" / "exec-1" / "node-1" / "result.json").read_text(encoding="utf-8"))
            self.assertEqual("json", manifest["payload_type"])
            self.assertEqual({"lazy_before_read": True, "payload": "hello from pointer"}, payload)

    def test_node_worker_skips_eager_preload_for_plugins_that_opt_out(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir)
            result_queue: queue.Queue = queue.Queue()
            maybe_load = mock.Mock(return_value=True)

            with mock.patch("core.jarvis.orchestrator.node_worker.get_node_plugin", return_value=NoPreloadPlugin()), mock.patch(
                "core.jarvis.orchestrator.node_worker._maybe_load_model", maybe_load
            ), mock.patch("core.jarvis.orchestrator.node_worker._cleanup_model", return_value=None):
                run_node_process(
                    result_queue,
                    execution_id="exec-3",
                    ui_session_id="ui-3",
                    node_payload={"id": "node-3", "template_id": "no_preload", "config": {}},
                    resolved_inputs=[],
                    cache_root=str(tmp_path / "cache"),
                )

            result = result_queue.get_nowait()
            self.assertTrue(result["success"])
            maybe_load.assert_not_called()
            self.assertFalse(result["metadata"]["model_loaded"])

    def test_pointer_contract_stays_file_backed_until_read(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir)
            cache = TempCache(tmp_path / "cache")
            writer_context = PluginExecutionContext.from_resolved_inputs(
                execution_id="exec-2",
                ui_session_id="ui-2",
                node_payload={"id": "writer", "template_id": "writer", "config": {}},
                cache=cache,
                resolved_inputs=[],
            )
            json_manifest = writer_context.write_artifact("json_out", {"name": "jarvis"}, "json", summary="json ready")
            bin_manifest = writer_context.write_artifact("bin_out", b"vision-bytes", "binary", summary="bin ready")

            reader_context = PluginExecutionContext.from_resolved_inputs(
                execution_id="exec-2",
                ui_session_id="ui-2",
                node_payload={"id": "reader", "template_id": "binary_reader", "config": {}},
                cache=cache,
                resolved_inputs=[
                    {**json_manifest, "target_port_id": "json_in"},
                    {**bin_manifest, "target_port_id": "bin_in"},
                ],
            )

            plugin = BinaryPointerReaderPlugin()
            result = plugin.execute(reader_context)
            manifest = result.outputs[0]
            payload = json.loads((tmp_path / "cache" / "exec-2" / "reader" / "result.json").read_text(encoding="utf-8"))

            self.assertEqual("json", manifest["payload_type"])
            self.assertEqual(
                {
                    "json_lazy_before_read": True,
                    "binary_lazy_before_read": True,
                    "json_value": {"name": "jarvis"},
                    "binary_value": "vision-bytes",
                },
                payload,
            )


if __name__ == "__main__":
    unittest.main()
