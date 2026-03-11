from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from core.jarvis.orchestrator.temp_cache import TempCache
from core.jarvis.plugins.base import PluginExecutionContext
from core.jarvis.plugins.nodes import librarian as librarian_module
from core.jarvis.plugins.nodes.librarian import LibrarianNodePlugin
from core.jarvis.plugins.nodes.omni_agent import OmniAgentNodePlugin


class NodeEvolutionPluginTests(unittest.TestCase):
    def _context(self, tmp_path: Path, *, node_id: str, template_id: str, config: dict, resolved_inputs: list[dict]) -> PluginExecutionContext:
        return PluginExecutionContext.from_resolved_inputs(
            execution_id="exec-test",
            ui_session_id="ui-test",
            node_payload={"id": node_id, "template_id": template_id, "config": dict(config)},
            cache=TempCache(tmp_path / "cache"),
            resolved_inputs=resolved_inputs,
        )

    def test_omni_agent_uses_resolved_runtime_config_for_router_generation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir)
            prompt_path = tmp_path / "prompt.txt"
            prompt_path.write_text("Draft a local execution plan.", encoding="utf-8")
            context_path = tmp_path / "context.json"
            context_path.write_text(json.dumps({"facts": ["A", "B"]}), encoding="utf-8")

            plugin = OmniAgentNodePlugin()
            context = self._context(
                tmp_path,
                node_id="omni-node",
                template_id="omni_agent",
                config={"temperature": 9.0, "top_k": 999, "context_window": 99999, "mode": "analysis"},
                resolved_inputs=[
                    {"target_port_id": "prompt", "output_port_id": "payload", "payload_type": "text", "file_path": str(prompt_path), "metadata": {}},
                    {"target_port_id": "context", "output_port_id": "context", "payload_type": "json", "file_path": str(context_path), "metadata": {}},
                ],
            )

            with mock.patch("core.jarvis.plugins.nodes.omni_agent.ensure_router_registry", return_value=None), mock.patch(
                "core.jarvis.plugins.nodes.omni_agent.router.stream_generate", return_value=iter(["Hello", " world"])
            ) as stream_generate, mock.patch("core.jarvis.plugins.base.umb.append_pipeline_result") as append_pipeline_result:
                result = plugin.execute(context)

            self.assertEqual("Omni-Agent generated 11 chars in analysis mode (temp=1.50, top_k=200, n_ctx=32768) with keys=['facts'].", result.summary)
            args, kwargs = stream_generate.call_args
            self.assertEqual("elysium_core", args[0])
            self.assertIn("Context:", args[1])
            self.assertIn("Execution posture: Analyze carefully", kwargs["system_prompt"])
            self.assertEqual(1.5, kwargs["temperature"])
            self.assertEqual(200, kwargs["top_k"])
            self.assertEqual(32768, kwargs["context_window"])
            self.assertEqual(768, kwargs["max_tokens"])
            self.assertEqual(2, append_pipeline_result.call_count)

            response_path = tmp_path / "cache" / "exec-test" / "omni-node" / "response.txt"
            artifact_path = tmp_path / "cache" / "exec-test" / "omni-node" / "artifact.json"
            self.assertEqual("Hello world", response_path.read_text(encoding="utf-8"))
            artifact = json.loads(artifact_path.read_text(encoding="utf-8"))
            self.assertEqual(1.5, artifact["temperature"])
            self.assertEqual(200, artifact["top_k"])
            self.assertEqual(32768, artifact["context_window"])

    def test_librarian_uses_semantic_vector_engine_only_and_filters_threshold(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir)
            query_path = tmp_path / "query.txt"
            query_path.write_text("Sovereign wall", encoding="utf-8")
            plugin = LibrarianNodePlugin()
            context = self._context(
                tmp_path,
                node_id="librarian-node",
                template_id="librarian",
                config={"top_k": 6, "similarity_threshold": 0.55},
                resolved_inputs=[
                    {"target_port_id": "query", "output_port_id": "payload", "payload_type": "text", "file_path": str(query_path), "metadata": {}},
                ],
            )
            vector_engine = SimpleNamespace(
                search_lore=mock.Mock(
                    return_value=[
                        {"entity_name": "CCD1", "content": "Background lane.", "score": 0.82, "metadata": {"source": "lore"}},
                        {"entity_name": "Discard", "content": "Too weak.", "score": 0.22, "metadata": {}},
                    ]
                )
            )

            with mock.patch.object(librarian_module.umb, "ensure_lore_services_started", return_value=None) as ensure_started, mock.patch.object(
                librarian_module.umb, "vector_engine", vector_engine, create=True
            ), mock.patch.object(
                librarian_module.umb, "execute_read", side_effect=AssertionError("SQL fallback should not run")
            ):
                result = plugin.execute(context)

            ensure_started.assert_called_once_with()
            vector_engine.search_lore.assert_called_once_with("Sovereign wall", k=6)
            payload_path = tmp_path / "cache" / "exec-test" / "librarian-node" / "context.json"
            payload = json.loads(payload_path.read_text(encoding="utf-8"))
            self.assertEqual(1, len(payload))
            self.assertEqual("CCD1", payload[0]["entity_name"])
            self.assertEqual("semantic", result.outputs[0]["metadata"]["retrieval_backend"])

    def test_librarian_raises_when_vector_engine_is_unavailable(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir)
            query_path = tmp_path / "query.txt"
            query_path.write_text("Sovereign wall", encoding="utf-8")
            plugin = LibrarianNodePlugin()
            context = self._context(
                tmp_path,
                node_id="librarian-node",
                template_id="librarian",
                config={},
                resolved_inputs=[
                    {"target_port_id": "query", "output_port_id": "payload", "payload_type": "text", "file_path": str(query_path), "metadata": {}},
                ],
            )

            with mock.patch.object(librarian_module.umb, "ensure_lore_services_started", return_value=None), mock.patch.object(
                librarian_module.umb, "vector_engine", None, create=True
            ):
                with self.assertRaisesRegex(RuntimeError, "vector engine is not online"):
                    plugin.execute(context)


if __name__ == "__main__":
    unittest.main()

