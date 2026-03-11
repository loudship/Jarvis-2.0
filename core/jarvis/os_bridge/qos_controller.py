from __future__ import annotations

import ctypes
import logging
import os
from ctypes import wintypes

from core.jarvis.os_bridge.affinity_manager import affinity
from core.jarvis.os_bridge.contracts import QoSPolicyDecision
from core.jarvis.os_bridge.win32 import kernel32 as kernel32_win32

logger = logging.getLogger("OS_QoS_Controller")


class QoSController:
    def __init__(self) -> None:
        self._kernel32 = kernel32_win32.bind()

    def _open_process(self, pid: int):
        if os.name != "nt" or self._kernel32 is None:
            return None
        return self._kernel32.OpenProcess(
            kernel32_win32.PROCESS_SET_INFORMATION
            | kernel32_win32.PROCESS_QUERY_INFORMATION
            | kernel32_win32.PROCESS_QUERY_LIMITED_INFORMATION,
            False,
            int(pid),
        )

    def _close_process(self, handle) -> None:
        if handle and self._kernel32 is not None:
            self._kernel32.CloseHandle(handle)

    def _set_memory_priority(self, handle, priority: int) -> bool:
        if handle is None or self._kernel32 is None:
            return False
        info = kernel32_win32.MEMORY_PRIORITY_INFORMATION(int(priority))
        return bool(
            self._kernel32.SetProcessInformation(
                handle,
                kernel32_win32.PROCESS_MEMORY_PRIORITY,
                ctypes.byref(info),
                ctypes.sizeof(info),
            )
        )

    def _set_ecoqos(self, handle, enabled: bool) -> bool:
        if handle is None or self._kernel32 is None:
            return False
        state_mask = kernel32_win32.PROCESS_POWER_THROTTLING_EXECUTION_SPEED if enabled else 0
        info = kernel32_win32.PROCESS_POWER_THROTTLING_STATE(
            kernel32_win32.PROCESS_POWER_THROTTLING_CURRENT_VERSION,
            kernel32_win32.PROCESS_POWER_THROTTLING_EXECUTION_SPEED,
            state_mask,
        )
        return bool(
            self._kernel32.SetProcessInformation(
                handle,
                kernel32_win32.PROCESS_POWER_THROTTLING,
                ctypes.byref(info),
                ctypes.sizeof(info),
            )
        )

    def apply_background_policy(self, pid: int, tid: int | None, reason: str) -> QoSPolicyDecision:
        handle = self._open_process(pid)
        try:
            memory_ok = self._set_memory_priority(handle, kernel32_win32.MEMORY_PRIORITY_VERY_LOW)
            eco_ok = self._set_ecoqos(handle, True)
        finally:
            self._close_process(handle)

        lane_ok = affinity.pin_process_to_ccd1(pid=pid)
        if tid is not None:
            lane_ok = affinity.enforce_background_for_tid(int(tid)) or lane_ok
        return QoSPolicyDecision(
            pid=int(pid),
            tid=int(tid) if tid is not None else None,
            role="BEST_EFFORT",
            ecoqos_enabled=bool(eco_ok),
            memory_priority=kernel32_win32.MEMORY_PRIORITY_VERY_LOW if memory_ok else None,
            background_lane=bool(lane_ok),
            reason=str(reason),
        )

    def apply_realtime_policy(self, pid: int, tid: int | None, reason: str) -> QoSPolicyDecision:
        handle = self._open_process(pid)
        try:
            memory_ok = self._set_memory_priority(handle, kernel32_win32.MEMORY_PRIORITY_NORMAL)
            eco_ok = self._set_ecoqos(handle, False)
        finally:
            self._close_process(handle)

        lane_ok = False
        if tid is not None:
            lane_ok = affinity.enforce_realtime_for_tid(int(tid))
        return QoSPolicyDecision(
            pid=int(pid),
            tid=int(tid) if tid is not None else None,
            role="REALTIME",
            ecoqos_enabled=False if eco_ok or os.name == "nt" else False,
            memory_priority=kernel32_win32.MEMORY_PRIORITY_NORMAL if memory_ok else None,
            background_lane=False,
            reason=str(reason),
        )

    def revert_policy(self, pid: int, tid: int | None, reason: str) -> QoSPolicyDecision:
        handle = self._open_process(pid)
        try:
            memory_ok = self._set_memory_priority(handle, kernel32_win32.MEMORY_PRIORITY_NORMAL)
            eco_ok = self._set_ecoqos(handle, False)
        finally:
            self._close_process(handle)

        lane_ok = False
        if tid is not None:
            lane_ok = affinity.clear_background_for_tid(int(tid))
        return QoSPolicyDecision(
            pid=int(pid),
            tid=int(tid) if tid is not None else None,
            role="REVERT",
            ecoqos_enabled=False if eco_ok or os.name == "nt" else False,
            memory_priority=kernel32_win32.MEMORY_PRIORITY_NORMAL if memory_ok else None,
            background_lane=False if lane_ok else False,
            reason=str(reason),
        )
