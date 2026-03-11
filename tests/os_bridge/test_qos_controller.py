from __future__ import annotations

import ctypes
import unittest
from unittest import mock

from core.jarvis.os_bridge.qos_controller import QoSController
from core.jarvis.os_bridge.win32 import kernel32 as kernel32_win32


class FakeKernel32:
    def __init__(self) -> None:
        self.calls: list[tuple[int, int]] = []

    def OpenProcess(self, *_args):
        return object()

    def CloseHandle(self, _handle) -> bool:
        return True

    def SetProcessInformation(self, _handle, info_class, info_ptr, _info_size) -> bool:
        if int(info_class) == kernel32_win32.PROCESS_MEMORY_PRIORITY:
            info = ctypes.cast(info_ptr, ctypes.POINTER(kernel32_win32.MEMORY_PRIORITY_INFORMATION)).contents
            self.calls.append((int(info_class), int(info.MemoryPriority)))
        else:
            info = ctypes.cast(info_ptr, ctypes.POINTER(kernel32_win32.PROCESS_POWER_THROTTLING_STATE)).contents
            self.calls.append((int(info_class), int(info.StateMask)))
        return True


class QoSControllerTests(unittest.TestCase):
    def test_apply_background_policy_uses_memory_priority_and_ecoqos(self) -> None:
        controller = QoSController()
        fake_kernel32 = FakeKernel32()
        controller._kernel32 = fake_kernel32

        with mock.patch("core.jarvis.os_bridge.qos_controller.affinity.pin_process_to_ccd1", return_value=True), mock.patch(
            "core.jarvis.os_bridge.qos_controller.affinity.enforce_background_for_tid",
            return_value=True,
        ):
            decision = controller.apply_background_policy(1234, 5678, "heavy_3d")

        self.assertTrue(decision.ecoqos_enabled)
        self.assertEqual(kernel32_win32.MEMORY_PRIORITY_VERY_LOW, decision.memory_priority)
        self.assertIn((kernel32_win32.PROCESS_MEMORY_PRIORITY, kernel32_win32.MEMORY_PRIORITY_VERY_LOW), fake_kernel32.calls)
        self.assertIn(
            (kernel32_win32.PROCESS_POWER_THROTTLING, kernel32_win32.PROCESS_POWER_THROTTLING_EXECUTION_SPEED),
            fake_kernel32.calls,
        )

    def test_revert_policy_restores_normal_memory_priority(self) -> None:
        controller = QoSController()
        fake_kernel32 = FakeKernel32()
        controller._kernel32 = fake_kernel32

        with mock.patch("core.jarvis.os_bridge.qos_controller.affinity.clear_background_for_tid", return_value=True):
            decision = controller.revert_policy(1234, 5678, "desktop")

        self.assertEqual(kernel32_win32.MEMORY_PRIORITY_NORMAL, decision.memory_priority)
        self.assertIn((kernel32_win32.PROCESS_MEMORY_PRIORITY, kernel32_win32.MEMORY_PRIORITY_NORMAL), fake_kernel32.calls)


if __name__ == "__main__":
    unittest.main()
