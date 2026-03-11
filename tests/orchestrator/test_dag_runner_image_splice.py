from __future__ import annotations

import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import core.jarvis.orchestrator.dag_runner as dag_runner_module
from core.jarvis.orchestrator.dag_runner import DagRunner
from core.jarvis.orchestrator.temp_cache import TempCache


class FakeLease:
    def __init__(self):
        self.acquire_calls: list[tuple[str, str, str, float]] = []
        self.release_calls: list[tuple[str, str]] = []
        self.hard_purge_calls: list[tuple[str, str]] = []

    def acquire(self, execution_id, node_id, model_key, timeout=30.0):
        self.acquire_calls.append((str(execution_id), str(node_id), str(model_key), float(timeout)))
        return True

    def hard_purge(self, model_key, reason=""):
        self.hard_purge_calls.append((str(model_key), str(reason)))
        return None

    def release(self, execution_id, node_id):
        self.release_calls.append((str(execution_id), str(node_id)))
        return None


class FakePrefetcher:
    def __init__(self):
        self.requests = []

    def request_prefetch(self, *args, **kwargs):
        self.requests.append((args, kwargs))


class FakeDefinition:
    def __init__(self, *, template_id: str, device_preference: str, timeout_sec: int, model_key: str):
        self.template_id = str(template_id)
        self.device_preference = str(device_preference)
        self.timeout_sec = int(timeout_sec)
        self.model_key = str(model_key)
        self.prefetch_key = str(model_key)
        self.prefetch_paths = ()

    def runtime_manifest(self) -> dict[str, object]:
        return {
            "executor_kind": "gpu_model" if self.device_preference == "gpu" else "cpu",
            "device_preference": self.device_preference,
            "model_key": self.model_key,
            "prefetch_key": self.prefetch_key,
            "timeout_sec": self.timeout_sec,
            "artifact_mode": "file_pointer",
        }


class DagRunnerImageSpliceTests(unittest.TestCase):
    def _blueprint(self) -> dict:
        return {
            "execution_id": "exec-vision-001",
            "ui_session_id": "ui-vision-001",
            "nodes": [
                {
                    "id": "omni_agent_001",
                    "template_id": "omni_agent",
                    "title": "Omni-Agent",
                    "config": {},
                }
            ],
            "edges": [],
            "topological_order": ["omni_agent_001"],
        }

    def test_exact_generate_image_json_splices_transient_flux_result_into_markdown(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir)
            cache = TempCache(tmp_path / "cache")
            response_manifest = cache.write_artifact(
                "exec-vision-001",
                "omni_agent_001",
                "response",
                '{"action": "generate_image", "prompt": "cinematic skyline at dusk"}',
                "text",
                summary="json response",
            )
            artifact_manifest = cache.write_artifact(
                "exec-vision-001",
                "omni_agent_001",
                "artifact",
                {"kind": "artifact"},
                "json",
                summary="artifact",
            )
            generated_image = tmp_path / "generated.png"
            generated_image.write_bytes(b"png")
            image_path_manifest = cache.write_artifact(
                "exec-vision-001",
                "omni_agent_001_flux_abcd1234",
                "image_path",
                generated_image.resolve().as_posix(),
                "text",
                summary="image path",
            )

            runner = DagRunner(FakeLease(), FakePrefetcher(), cache_root=str(cache.root))
            fake_umb = mock.Mock()
            definitions = {
                "omni_agent": FakeDefinition(template_id="omni_agent", device_preference="gpu", timeout_sec=30, model_key="elysium_core"),
                "flux_generator": FakeDefinition(template_id="flux_generator", device_preference="gpu", timeout_sec=120, model_key="genesis_vision"),
            }
            spawn_results = [
                {
                    "success": True,
                    "summary": "Omni completed.",
                    "outputs": [response_manifest, artifact_manifest],
                    "finished_at": time.time(),
                },
                {
                    "success": True,
                    "summary": "Flux completed.",
                    "outputs": [image_path_manifest],
                    "finished_at": time.time(),
                },
            ]

            with mock.patch.object(dag_runner_module, "umb", fake_umb), mock.patch.object(
                dag_runner_module,
                "get_node_definition",
                side_effect=lambda template_id: definitions[str(template_id)],
            ), mock.patch.object(DagRunner, "_spawn_node_process", side_effect=spawn_results) as spawn_process:
                result = runner.run(self._blueprint())

            self.assertTrue(result["ok"])
            self.assertEqual(2, spawn_process.call_count)
            self.assertEqual(2, len(runner.lease.acquire_calls))
            self.assertEqual("genesis_vision", runner.lease.acquire_calls[1][2])

            response_events = [
                call
                for call in fake_umb.append_pipeline_result.call_args_list
                if len(call.args) >= 5 and call.args[3] == "response"
            ]
            self.assertEqual(1, len(response_events))
            file_path = response_events[0].args[5]
            metadata = response_events[0].kwargs["metadata"]
            payload_text = Path(file_path).read_text(encoding="utf-8")
            self.assertEqual("markdown", metadata["render_as"])
            self.assertEqual("omni_agent_001.response", metadata["replace_stream_key"])
            self.assertIn("![Generated Image](file:///", payload_text)

    def test_non_exact_json_does_not_trigger_flux_splice(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir)
            cache = TempCache(tmp_path / "cache")
            response_manifest = cache.write_artifact(
                "exec-vision-001",
                "omni_agent_001",
                "response",
                'Sure, here it is: {"action": "generate_image", "prompt": "cinematic skyline at dusk"}',
                "text",
                summary="not strict json",
            )
            runner = DagRunner(FakeLease(), FakePrefetcher(), cache_root=str(cache.root))
            fake_umb = mock.Mock()
            definitions = {
                "omni_agent": FakeDefinition(template_id="omni_agent", device_preference="gpu", timeout_sec=30, model_key="elysium_core"),
                "flux_generator": FakeDefinition(template_id="flux_generator", device_preference="gpu", timeout_sec=120, model_key="genesis_vision"),
            }
            spawn_results = [
                {
                    "success": True,
                    "summary": "Omni completed.",
                    "outputs": [response_manifest],
                    "finished_at": time.time(),
                }
            ]

            with mock.patch.object(dag_runner_module, "umb", fake_umb), mock.patch.object(
                dag_runner_module,
                "get_node_definition",
                side_effect=lambda template_id: definitions[str(template_id)],
            ), mock.patch.object(DagRunner, "_spawn_node_process", side_effect=spawn_results) as spawn_process:
                result = runner.run(self._blueprint())

            self.assertTrue(result["ok"])
            self.assertEqual(1, spawn_process.call_count)
            response_events = [
                call
                for call in fake_umb.append_pipeline_result.call_args_list
                if len(call.args) >= 5 and call.args[3] == "response"
            ]
            self.assertEqual(1, len(response_events))
            metadata = response_events[0].kwargs["metadata"]
            self.assertNotIn("render_as", metadata)


if __name__ == "__main__":
    unittest.main()


