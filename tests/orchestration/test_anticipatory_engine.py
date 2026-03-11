from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from core.jarvis.orchestration.anticipatory_engine import AnticipatoryEngine
from core.jarvis.os_bridge.contracts import ForegroundAppContext
from core.jarvis.umb.umb_daemon import UMB_Daemon


class FakeContextSource:
    def __init__(self) -> None:
        self._handlers = []

    def subscribe(self, handler) -> None:
        self._handlers.append(handler)

    def emit(self, context: ForegroundAppContext) -> None:
        for handler in list(self._handlers):
            handler(context)


class FakeWorkerPool:
    def __init__(self, result_payload: dict[str, object]) -> None:
        self.result_payload = dict(result_payload)
        self.calls: list[dict[str, object]] = []

    def execute_node(self, **kwargs):
        self.calls.append(dict(kwargs))
        return dict(self.result_payload)


class FakeGlm:
    def __init__(self) -> None:
        self.calls: list[dict[str, object]] = []

    def handle_emergency_evict(self, *, reason: str, sample=None) -> None:
        self.calls.append({"reason": reason, "sample": sample})


class AnticipatoryEngineTests(unittest.TestCase):
    def test_high_focus_context_triggers_background_refresh_and_indexes_manifest(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir)
            workspace_root = tmp_path / "workspace"
            workspace_root.mkdir()
            manifest_path = tmp_path / "manifest.json"
            manifest_path.write_text(
                json.dumps(
                    {
                        "workspace_root": workspace_root.resolve().as_posix(),
                        "changed_files": [str((workspace_root / "notes.md").resolve().as_posix())],
                        "deleted_files": [str((workspace_root / "old.txt").resolve().as_posix())],
                        "scanned_files": 2,
                    }
                ),
                encoding="utf-8",
            )
            temp_umb = UMB_Daemon(str(tmp_path / "anticipatory.db"))
            context_source = FakeContextSource()
            worker_pool = FakeWorkerPool(
                {
                    "outputs": [
                        {
                            "output_port_id": "manifest",
                            "payload_type": "json",
                            "file_path": str(manifest_path),
                        }
                    ]
                }
            )
            indexed_manifests: list[dict[str, object]] = []

            def index_manifest(manifest: dict[str, object]):
                indexed_manifests.append(dict(manifest))
                return {"changed_files": 1, "deleted_files": 1, "indexed_files": 1, "removed_files": 1}

            with mock.patch("core.jarvis.orchestration.anticipatory_engine.umb", temp_umb):
                engine = AnticipatoryEngine(
                    context_source=context_source,
                    worker_pool=worker_pool,
                    workspace_root=str(workspace_root),
                    cache_root=str(tmp_path / "cache"),
                    index_manifest_callback=index_manifest,
                )
                try:
                    engine.start()
                    context_source.emit(
                        ForegroundAppContext(
                            hwnd=101,
                            pid=4242,
                            exe_path="C:/Tools/Code/code.exe",
                            exe_name="code.exe",
                            window_title="Jarvis Workspace",
                            profile="developer",
                            heavy_3d=False,
                        )
                    )
                    engine._queue.join()
                    temp_umb.flush_async_writes()
                    journal = temp_umb.read_journal()
                finally:
                    engine.stop()
                    temp_umb.shutdown()

        self.assertEqual(1, len(worker_pool.calls))
        self.assertEqual("librarian_context_refresh", worker_pool.calls[0]["node_payload"]["template_id"])
        self.assertEqual(1, len(indexed_manifests))
        self.assertEqual(
            [str((workspace_root / "notes.md").resolve().as_posix())],
            indexed_manifests[0]["changed_files"],
        )
        event_types = [entry["event_type"] for entry in journal]
        self.assertIn("orchestration.context_refresh.queued", event_types)
        self.assertIn("orchestration.context_refresh.completed", event_types)

    def test_repeat_focus_context_is_debounced(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir)
            workspace_root = tmp_path / "workspace"
            workspace_root.mkdir()
            manifest_path = tmp_path / "manifest.json"
            manifest_path.write_text(
                json.dumps(
                    {
                        "workspace_root": workspace_root.resolve().as_posix(),
                        "changed_files": [],
                        "deleted_files": [],
                        "scanned_files": 0,
                    }
                ),
                encoding="utf-8",
            )
            temp_umb = UMB_Daemon(str(tmp_path / "anticipatory_debounce.db"))
            context_source = FakeContextSource()
            worker_pool = FakeWorkerPool(
                {
                    "outputs": [
                        {
                            "output_port_id": "manifest",
                            "payload_type": "json",
                            "file_path": str(manifest_path),
                        }
                    ]
                }
            )
            now = [1000.0]

            with mock.patch("core.jarvis.orchestration.anticipatory_engine.umb", temp_umb):
                engine = AnticipatoryEngine(
                    context_source=context_source,
                    worker_pool=worker_pool,
                    workspace_root=str(workspace_root),
                    cache_root=str(tmp_path / "cache"),
                    debounce_s=20.0,
                    index_manifest_callback=lambda manifest: {"changed_files": 0, "deleted_files": 0},
                    time_fn=lambda: now[0],
                )
                try:
                    engine.start()
                    context = ForegroundAppContext(
                        hwnd=101,
                        pid=4242,
                        exe_path="C:/Tools/Code/code.exe",
                        exe_name="code.exe",
                        window_title="Jarvis Workspace",
                        profile="developer",
                        heavy_3d=False,
                    )
                    context_source.emit(context)
                    engine._queue.join()
                    now[0] = 1005.0
                    context_source.emit(context)
                    temp_umb.flush_async_writes()
                    journal = temp_umb.read_journal()
                finally:
                    engine.stop()
                    temp_umb.shutdown()

        self.assertEqual(1, len(worker_pool.calls))
        skipped_events = [entry for entry in journal if entry["event_type"] == "orchestration.context_refresh.skipped"]
        self.assertEqual(1, len(skipped_events))
        self.assertEqual("debounced", skipped_events[0]["payload"]["reason"])

    def test_writing_lore_context_emits_critic_pipeline_payload(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir)
            notes_path = tmp_path / "notes.txt"
            notes_path.write_text("Contradiction: chapter 4 references a dawn that chapter 2 forbids.", encoding="utf-8")
            temp_umb = UMB_Daemon(str(tmp_path / "anticipatory_lore.db"))
            context_source = FakeContextSource()
            worker_pool = FakeWorkerPool(
                {
                    "success": True,
                    "summary": "Lore consistency scan completed.",
                    "outputs": [
                        {
                            "output_port_id": "notes",
                            "payload_type": "text",
                            "file_path": str(notes_path),
                            "summary": "Lore contradiction notes.",
                        }
                    ],
                }
            )

            with mock.patch("core.jarvis.orchestration.anticipatory_engine.umb", temp_umb):
                engine = AnticipatoryEngine(
                    context_source=context_source,
                    worker_pool=worker_pool,
                    workspace_root=str(tmp_path / "workspace"),
                    cache_root=str(tmp_path / "cache"),
                )
                try:
                    engine.start()
                    context_source.emit(
                        ForegroundAppContext(
                            hwnd=202,
                            pid=5150,
                            exe_path="C:/Users/Writer/AppData/Local/Obsidian/obsidian.exe",
                            exe_name="obsidian.exe",
                            window_title="Synthetic Sunrise Draft",
                            profile="writer",
                            heavy_3d=False,
                        )
                    )
                    engine._queue.join()
                    temp_umb.flush_async_writes()
                    rows = temp_umb.execute_read("SELECT execution_id, status, source FROM pipeline_executions")
                    journal = temp_umb.read_journal()
                    prompt_text = Path(worker_pool.calls[0]["resolved_inputs"][0]["file_path"]).read_text(encoding="utf-8")
                finally:
                    engine.stop()
                    temp_umb.shutdown()

        self.assertEqual(1, len(worker_pool.calls))
        self.assertEqual("critic", worker_pool.calls[0]["node_payload"]["template_id"])
        self.assertEqual("completed", rows[0]["status"])
        self.assertEqual("anticipatory_engine", rows[0]["source"])
        self.assertIn("Synthetic Sunrise", prompt_text)
        self.assertIn("obsidian.exe", prompt_text)
        self.assertIn("orchestration.lore_consistency.completed", [entry["event_type"] for entry in journal])

    def test_idle_trigger_prewarms_flux_weights(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir)
            temp_umb = UMB_Daemon(str(tmp_path / "anticipatory_idle.db"))
            calls: list[tuple[str, dict[str, object]]] = []

            def gpu_prewarm(model_key: str, action):
                calls.append((model_key, dict(action)))
                return {"type": "gpu_model_prewarm", "model_key": model_key, "loaded": True}

            with mock.patch("core.jarvis.orchestration.anticipatory_engine.umb", temp_umb):
                engine = AnticipatoryEngine(
                    worker_pool=FakeWorkerPool({}),
                    workspace_root=str(tmp_path / "workspace"),
                    cache_root=str(tmp_path / "cache"),
                    gpu_prewarm_callback=gpu_prewarm,
                )
                try:
                    engine.start()
                    engine.handle_idle_state(301.0, cpu_utilization=0.11)
                    engine._queue.join()
                finally:
                    engine.stop()
                    temp_umb.shutdown()

        self.assertEqual([("genesis_vision", {"type": "gpu_model_prewarm", "action_id": "prewarm_flux_gpu", "model_key": "genesis_vision", "priority": "besteffort"})], calls)

    def test_watchdog_trigger_executes_emergency_evict_at_two_gb(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir)
            temp_umb = UMB_Daemon(str(tmp_path / "anticipatory_watchdog.db"))
            calls: list[tuple[str, int]] = []

            def evict(reason: str, sample, non_jarvis_vram_mb: int):
                calls.append((reason, non_jarvis_vram_mb))
                return {"type": "glm_evict_all", "reason": reason, "target": "HOST_RAM"}

            with mock.patch("core.jarvis.orchestration.anticipatory_engine.umb", temp_umb):
                engine = AnticipatoryEngine(
                    worker_pool=FakeWorkerPool({}),
                    workspace_root=str(tmp_path / "workspace"),
                    cache_root=str(tmp_path / "cache"),
                    evict_callback=evict,
                )
                try:
                    engine.start()
                    matched = engine.handle_watchdog_pressure(
                        non_jarvis_vram_mb=2048,
                        reason="non_jarvis_vram_gt_2gb",
                        sample={"local_usage_mb": 12200},
                    )
                finally:
                    engine.stop()
                    temp_umb.shutdown()

        self.assertTrue(matched)
        self.assertEqual([("non_jarvis_vram_gt_2gb", 2048)], calls)


if __name__ == "__main__":
    unittest.main()
