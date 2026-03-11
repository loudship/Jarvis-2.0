from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from core.jarvis.glm.contracts import LeasePriority
from core.jarvis.os_bridge.context_hook import GlobalContextHook
from core.jarvis.os_bridge.contracts import ForegroundAppContext
from core.jarvis.os_bridge.symbiosis_service import OSSymbiosisService
from core.jarvis.os_bridge.workload_registry import WorkloadRegistry
from core.jarvis.umb.umb_daemon import UMB_Daemon


class FakeHook:
    def __init__(self) -> None:
        self.handler = None

    def subscribe(self, handler) -> None:
        self.handler = handler

    def start(self) -> None:
        return None

    def stop(self, timeout_s: float = 2.0) -> None:
        return None

    def emit(self, context: ForegroundAppContext) -> None:
        assert self.handler is not None
        self.handler(context)


class FakeQoSController:
    def __init__(self) -> None:
        self.background_calls: list[tuple[int, int | None, str]] = []
        self.revert_calls: list[tuple[int, int | None, str]] = []

    def apply_background_policy(self, pid: int, tid: int | None, reason: str):
        from core.jarvis.os_bridge.contracts import QoSPolicyDecision

        self.background_calls.append((pid, tid, reason))
        return QoSPolicyDecision(pid=pid, tid=tid, role="BEST_EFFORT", ecoqos_enabled=True, memory_priority=1, background_lane=True, reason=reason)

    def revert_policy(self, pid: int, tid: int | None, reason: str):
        from core.jarvis.os_bridge.contracts import QoSPolicyDecision

        self.revert_calls.append((pid, tid, reason))
        return QoSPolicyDecision(pid=pid, tid=tid, role="REVERT", ecoqos_enabled=False, memory_priority=5, background_lane=False, reason=reason)


class SymbiosisPhase1Tests(unittest.TestCase):
    def test_global_context_hook_classifies_foreground_event(self) -> None:
        hook = GlobalContextHook()
        received: list[ForegroundAppContext] = []
        hook.subscribe(received.append)

        with mock.patch.object(
            hook,
            "_capture_context",
            return_value=ForegroundAppContext(
                hwnd=101,
                pid=202,
                exe_path=r"C:\Apps\Blender\blender.exe",
                exe_name="blender.exe",
                window_title="Blender",
                profile="desktop",
                heavy_3d=False,
            ),
        ):
            hook._handle_win_event(None, 0x0003, 101, 0, 0, 0, 0)

        self.assertEqual(1, len(received))
        self.assertTrue(received[0].heavy_3d)
        self.assertEqual("dcc_3d", received[0].profile)

    def test_heavy_3d_foreground_demotes_best_effort_and_reverts_on_exit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            temp_umb = UMB_Daemon(str(Path(tmp_dir) / "symbiosis.db"))
            fake_hook = FakeHook()
            fake_qos = FakeQoSController()
            service = OSSymbiosisService(
                hook=fake_hook,
                qos_controller=fake_qos,
                workload_registry=WorkloadRegistry(),
            )
            service.register_worker("elysium", 1, 11, "audio", LeasePriority.REALTIME)
            service.register_worker("flux", 2, 22, "vision", LeasePriority.BEST_EFFORT)

            heavy_context = ForegroundAppContext(
                hwnd=1,
                pid=999,
                exe_path=r"C:\Apps\Blender\blender.exe",
                exe_name="blender.exe",
                window_title="Blender",
                profile="dcc_3d",
                heavy_3d=True,
            )
            calm_context = ForegroundAppContext(
                hwnd=2,
                pid=555,
                exe_path=r"C:\Windows\explorer.exe",
                exe_name="explorer.exe",
                window_title="Explorer",
                profile="desktop",
                heavy_3d=False,
            )

            with mock.patch("core.jarvis.os_bridge.symbiosis_service.umb", temp_umb):
                fake_hook.emit(heavy_context)
                fake_hook.emit(calm_context)
                journal = temp_umb.read_journal()

            temp_umb.shutdown()

        self.assertEqual([(2, 22, "foreground_heavy_3d:blender.exe")], fake_qos.background_calls)
        self.assertEqual([(2, 22, "foreground_relaxed:explorer.exe")], fake_qos.revert_calls)
        event_types = [entry["event_type"] for entry in journal]
        self.assertIn("os.qos.applied", event_types)
        self.assertIn("os.qos.reverted", event_types)


if __name__ == "__main__":
    unittest.main()
