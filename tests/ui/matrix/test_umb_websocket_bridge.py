from __future__ import annotations

import asyncio
import json
import socket
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from websockets.asyncio.client import connect

from core.jarvis.ui.matrix.umb_websocket_bridge import BridgeConfig, MatrixUmbWebSocketBridge
from core.jarvis.umb.umb_daemon import UMB_Daemon


def _allocate_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class MatrixUmbWebSocketBridgeTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self._tmp_dir = tempfile.TemporaryDirectory()
        self.daemon = UMB_Daemon(str(Path(self._tmp_dir.name) / "bridge.db"))
        self.port = _allocate_port()
        self.bridge = MatrixUmbWebSocketBridge(
            umb_instance=self.daemon,
            config=BridgeConfig(host="127.0.0.1", port=self.port, journal_history_limit=32),
        )

    def tearDown(self) -> None:
        self.bridge.stop()
        self.daemon.shutdown()
        self._tmp_dir.cleanup()

    async def test_bridge_bootstrap_and_live_journal_push(self) -> None:
        blueprint = {
            "execution_id": "exec-bridge-1",
            "graph_id": "graph-bridge-1",
            "ui_session_id": "ui-bridge-1",
            "heartbeat_key": "hb-bridge-1",
            "topological_order": ["draft_node"],
            "nodes": [
                {
                    "id": "draft_node",
                    "template_id": "writer.primary",
                    "title": "Draft Paragraph",
                    "position": {"x": 180, "y": 120},
                    "ports": [
                        {"id": "prompt", "name": "Prompt", "direction": "input", "port_type": "text"},
                        {"id": "draft", "name": "Draft", "direction": "output", "port_type": "text"},
                    ],
                }
            ],
            "edges": [],
        }
        self.daemon.create_pipeline_execution(
            "exec-bridge-1",
            "graph-bridge-1",
            "ui-bridge-1",
            "hb-bridge-1",
            "queued",
            blueprint,
        )
        self.daemon.upsert_pipeline_node_run(
            "exec-bridge-1",
            "draft_node",
            "writer.primary",
            0,
            "queued",
            summary="Queued for authoring.",
        )
        self.daemon.append_pipeline_result(
            "exec-bridge-1",
            "ui-bridge-1",
            "draft_node",
            "draft",
            "text",
            "",
            summary="Opening sentence prepared.",
            metadata={"tokens": 128},
        )
        self.daemon.log_event("AGENT_STATE_CHANGE", {"mood": "focused", "valence": "steady"})
        self.daemon.flush_async_writes()

        self.bridge.start()

        async with connect(self.bridge.bridge_url()) as websocket:
            hello = json.loads(await asyncio.wait_for(websocket.recv(), timeout=2.0))
            bootstrap = json.loads(await asyncio.wait_for(websocket.recv(), timeout=2.0))

            self.assertEqual("bridge.hello", hello["type"])
            self.assertEqual("bridge.bootstrap", bootstrap["type"])
            self.assertEqual("exec-bridge-1", bootstrap["payload"]["pipeline_executions"][0]["execution_id"])
            self.assertEqual("draft_node", bootstrap["payload"]["pipeline_node_runs"][0]["node_id"])
            self.assertEqual("AGENT_STATE_CHANGE", bootstrap["payload"]["system_events"][-1]["event_type"])
            self.assertTrue(bootstrap["payload"]["journal_events"])
            self.assertIn(
                "system_diagnostic",
                {target["rule_id"] for target in bootstrap["payload"].get("available_rule_targets", [])},
            )

            self.daemon.append_journal_event(
                stream="pipeline",
                event_type="pipeline.execution.updated",
                aggregate_id="exec-bridge-1",
                payload={"execution_id": "exec-bridge-1", "status": "running", "current_node_id": "draft_node"},
            )

            pushed = json.loads(await asyncio.wait_for(websocket.recv(), timeout=2.0))
            self.assertEqual("journal.event", pushed["type"])
            self.assertEqual("pipeline.execution.updated", pushed["payload"]["event_type"])
            self.assertEqual("running", pushed["payload"]["payload"]["status"])

    async def test_bridge_routes_frontend_commands_and_acks(self) -> None:
        self.bridge.start()

        with mock.patch("core.jarvis.ui.matrix.umb_websocket_bridge.command_orchestrator.start") as start, mock.patch(
            "core.jarvis.ui.matrix.umb_websocket_bridge.command_orchestrator._dispatch",
            return_value=(True, "Manual trigger requested for lore_consistency_check."),
        ) as dispatch:
            async with connect(self.bridge.bridge_url()) as websocket:
                await asyncio.wait_for(websocket.recv(), timeout=2.0)
                await asyncio.wait_for(websocket.recv(), timeout=2.0)
                await websocket.send(
                    json.dumps(
                        {
                            "type": "bridge.command",
                            "payload": {
                                "command_id": "cmd-manual-1",
                                "action": "MANUAL_TRIGGER",
                                "rule_id": "lore_consistency_check",
                                "trigger_payload": {"exe_name": "obsidian.exe"},
                                "source": "matrix_frontend",
                            },
                        }
                    )
                )

                ack = json.loads(await asyncio.wait_for(websocket.recv(), timeout=2.0))

        self.assertEqual("bridge.command.ack", ack["type"])
        self.assertTrue(bool(ack["payload"]["accepted"]))
        self.assertEqual("cmd-manual-1", ack["payload"]["command_id"])
        start.assert_called_once()
        dispatch.assert_called_once_with(
            "/rule_trigger",
            {
                "rule_id": "lore_consistency_check",
                "trigger_payload": {"exe_name": "obsidian.exe"},
                "source": "matrix_frontend",
            },
        )


if __name__ == "__main__":
    unittest.main()
