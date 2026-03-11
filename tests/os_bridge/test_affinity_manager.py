from __future__ import annotations

import unittest
from unittest import mock

from core.jarvis.os_bridge.affinity_manager import AffinityManager


class FakeProcess:
    def __init__(self) -> None:
        self._affinity = list(range(32))

    def cpu_affinity(self, values=None):
        if values is None:
            return list(self._affinity)
        self._affinity = list(values)
        return list(self._affinity)


class AffinityManagerTests(unittest.TestCase):
    def test_pin_process_to_ccd1_uses_psutil_affinity_when_available(self) -> None:
        manager = AffinityManager()
        process = FakeProcess()
        fake_psutil = mock.Mock()
        fake_psutil.Process.return_value = process

        with mock.patch("core.jarvis.os_bridge.affinity_manager.psutil", fake_psutil):
            self.assertTrue(manager.pin_process_to_ccd1(pid=1234))
            self.assertEqual(list(range(16, 32)), process.cpu_affinity())
            self.assertTrue(manager.verify_ccd1_process_affinity(pid=1234))

    def test_pin_current_thread_to_ccd1_background_delegates_to_background_lane(self) -> None:
        manager = AffinityManager()
        with mock.patch.object(manager, "enforce_thread_background", return_value=True) as background:
            self.assertTrue(manager.pin_current_thread_to_ccd1_background())
        background.assert_called_once_with()

    def test_restrict_worker_pool_process_uses_win32_affinity_mask(self) -> None:
        manager = AffinityManager()
        handle = object()
        manager.kernel32 = mock.Mock()

        with mock.patch.object(manager, "_open_process_handle", return_value=handle), mock.patch.object(
            manager,
            "_set_process_affinity_on_handle",
            return_value=True,
        ) as set_affinity, mock.patch.object(
            manager,
            "_set_process_priority_class",
            return_value=True,
        ), mock.patch.object(
            manager,
            "_set_process_io_priority",
            return_value=True,
        ):
            self.assertTrue(manager.restrict_worker_pool_process(4321))

        set_affinity.assert_called_once_with(handle, manager.CCD1_MASK, "worker_pool:4321:affinity")
        manager.kernel32.CloseHandle.assert_called_once_with(handle)


if __name__ == "__main__":
    unittest.main()
