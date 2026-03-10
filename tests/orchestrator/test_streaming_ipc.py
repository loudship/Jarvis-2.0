from __future__ import annotations

import json
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from core.jarvis.orchestrator.dag_runner import DagRunner
from core.jarvis.orchestrator.node_registry import NodeExecutionDefinition
from core.jarvis.orchestrator.temp_cache import TempCache
from core.jarvis.plugins.base import BaseNodePlugin, PluginExecutionContext, PluginExecutionResult, PluginPortSpec
from core.jarvis.umb.umb_daemon import UMB_Daemon


class StreamingPlugin(BaseNodePlugin):
    template_id = "streaming"
    title = "Streaming"
    output_ports = (PluginPortSpec("response", "Response", "output", "text"),)

    def execute(self, context: PluginExecutionContext) -> PluginExecutionResult:
        return PluginExecutionResult(summary="unused")


class DummyLease:
    def acquire(self, execution_id: str, node_id: str, model_key: str, timeout: float = 0.0) -> bool:
        return True

    def hard_purge(self, model_key: str, reason: str = "") -> None:
        return None

    def release(self, execution_id: str, node_id: str) -> None:
        return None


class DummyPrefetcher:
    def request_prefetch(self, *args, **kwargs) -> None:
        return None


class StreamingIPCTests(unittest.TestCase):
    def test_stream_to_umb_writes_ordered_stream_rows(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir)
            daemon = UMB_Daemon(db_path=str(tmp_path / "stream.db"))
            try:
                with mock.patch("core.jarvis.plugins.base.umb", daemon):
                    plugin = StreamingPlugin()
                    context = PluginExecutionContext.from_resolved_inputs(
                        execution_id="exec-stream",
                        ui_session_id="ui-stream",
                        node_payload={"id": "node-stream", "template_id": plugin.template_id, "config": {}},
                        cache=TempCache(tmp_path / "cache"),
                        resolved_inputs=[],
                    )

                    count = plugin.stream_to_umb(context, "response", ["Hel", "lo"], metadata={"template_id": plugin.template_id})
                    daemon.write_queue.join()
                    rows = daemon.execute_read(
                        "SELECT ui_session_id, file_path, summary, metadata_json FROM pipeline_results ORDER BY id ASC"
                    )

                self.assertEqual(2, count)
                self.assertEqual(["Hel", "lo"], [str(row["summary"]) for row in rows])
                self.assertTrue(all(str(row["ui_session_id"]) == "ui-stream" for row in rows))
                self.assertTrue(all(str(row["file_path"] or "") == "" for row in rows))
                metadata = [json.loads(str(row["metadata_json"])) for row in rows]
                self.assertEqual(
                    [
                        {"template_id": "streaming", "event": "stream_chunk", "output_port_id": "response", "sequence": 1},
                        {"template_id": "streaming", "event": "stream_chunk", "output_port_id": "response", "sequence": 2},
                    ],
                    metadata,
                )
            finally:
                daemon.shutdown()

    def test_dag_runner_tags_final_artifacts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir)
            daemon = UMB_Daemon(db_path=str(tmp_path / "runner.db"))
            try:
                with mock.patch("core.jarvis.orchestrator.dag_runner.umb", daemon), mock.patch(
                    "core.jarvis.orchestrator.dag_runner.get_node_definition",
                    side_effect=lambda template_id: NodeExecutionDefinition(
                        template_id="custom",
                        title="Custom",
                        executor_kind="cpu",
                        device_preference="cpu",
                        timeout_sec=30,
                        output_ports=("result",),
                    ),
                ):
                    runner = DagRunner(DummyLease(), DummyPrefetcher(), cache_root=str(tmp_path / "cache"))

                    def fake_spawn(self, **kwargs):
                        return {
                            "success": True,
                            "summary": "done",
                            "finished_at": 123.0,
                            "outputs": [
                                {
                                    "output_port_id": "result",
                                    "payload_type": "text",
                                    "file_path": str(tmp_path / "cache" / "artifact.txt"),
                                    "summary": "artifact ready",
                                    "metadata": {"kind": "result"},
                                    "timestamp": 123.0,
                                }
                            ],
                        }

                    runner._spawn_node_process = types.MethodType(fake_spawn, runner)
                    result = runner.run(
                        {
                            "execution_id": "exec-runner",
                            "ui_session_id": "ui-runner",
                            "heartbeat_key": "heartbeat",
                            "topological_order": ["node-1"],
                            "nodes": [{"id": "node-1", "template_id": "custom", "title": "Custom Node", "config": {}}],
                            "edges": [],
                        }
                    )
                    daemon.write_queue.join()
                    rows = daemon.execute_read(
                        "SELECT summary, metadata_json FROM pipeline_results WHERE execution_id = ? ORDER BY id ASC",
                        ("exec-runner",),
                    )

                self.assertEqual({"ok": True, "execution_id": "exec-runner"}, result)
                self.assertEqual(1, len(rows))
                self.assertEqual("artifact ready", str(rows[0]["summary"]))
                self.assertEqual({"kind": "result", "event": "final_artifact"}, json.loads(str(rows[0]["metadata_json"])))
            finally:
                daemon.shutdown()


if __name__ == "__main__":
    unittest.main()
