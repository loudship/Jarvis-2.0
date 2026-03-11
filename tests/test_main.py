from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import main as jarvis_main
from core.jarvis.umb.umb_daemon import UMB_Daemon


class FakeLifecycleComponent:
    def __init__(self, name: str, calls: list[str]) -> None:
        self.name = str(name)
        self.calls = calls
        self.started = False

    def start(self) -> None:
        self.calls.append(f"start:{self.name}")
        self.started = True

    def stop(self) -> None:
        self.calls.append(f"stop:{self.name}")
        self.started = False


class FakeWatchdog(FakeLifecycleComponent):
    def is_alive(self) -> bool:
        return bool(self.started)


class FakeFrontendProcess:
    def __init__(self, calls: list[str]) -> None:
        self.calls = calls

    def terminate(self) -> None:
        self.calls.append("terminate:frontend")


class SystemInitializerTests(unittest.TestCase):
    def test_boot_sequence_starts_components_in_priority_order_and_journals_manifest(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir)
            temp_umb = UMB_Daemon(str(tmp_path / "boot.db"))
            calls: list[str] = []
            watchdog = FakeWatchdog("watchdog", calls)
            worker_pool = FakeLifecycleComponent("worker_pool", calls)
            symbiosis = FakeLifecycleComponent("symbiosis", calls)
            symbiosis.hook = object()
            anticipatory = FakeLifecycleComponent("anticipatory", calls)
            bridge = FakeLifecycleComponent("bridge", calls)

            def launch_frontend(_frontend_root: Path, _port: int):
                calls.append("launch:frontend")
                return FakeFrontendProcess(calls)

            real_import_module = jarvis_main.import_module

            def fake_import_module(name: str):
                if name == "core.jarvis.glm.inference_router":
                    return SimpleNamespace(router=SimpleNamespace())
                return real_import_module(name)

            initializer = jarvis_main.SystemInitializer(
                workspace_root=str(tmp_path / "workspace"),
                frontend_root=str(tmp_path / "frontend"),
                umb_instance=temp_umb,
                affinity_manager=object(),
                glm_manager=object(),
                watchdog_instance=watchdog,
                symbiosis_service=symbiosis,
                worker_pool=worker_pool,
                anticipatory_engine=anticipatory,
                bridge_instance=bridge,
                frontend_launcher=launch_frontend,
            )

            with mock.patch("main.import_module", side_effect=fake_import_module):
                try:
                    initializer.boot()
                    journal = [entry for entry in temp_umb.read_journal() if entry["event_type"] == "system.boot.sequence"]
                finally:
                    initializer.shutdown()
                    temp_umb.shutdown()

        self.assertEqual(
            [
                "start:watchdog",
                "start:worker_pool",
                "start:symbiosis",
                "start:anticipatory",
                "start:bridge",
                "launch:frontend",
            ],
            calls[:6],
        )
        self.assertEqual(
            [
                ("journal_daemon", "starting"),
                ("journal_daemon", "completed"),
                ("affinity_glm", "starting"),
                ("affinity_glm", "completed"),
                ("warm_worker_pool", "starting"),
                ("warm_worker_pool", "completed"),
                ("os_symbiosis", "starting"),
                ("os_symbiosis", "completed"),
                ("anticipatory_engine", "starting"),
                ("anticipatory_engine", "completed"),
                ("presentation_layer", "starting"),
                ("presentation_layer", "completed"),
            ],
            [(entry["payload"]["step_id"], entry["payload"]["state"]) for entry in journal],
        )
        self.assertEqual("completed", journal[-1]["payload"]["nodes"][-1]["status"])


if __name__ == "__main__":
    unittest.main()
