import logging
import os
from typing import Optional

from core.jarvis.os_bridge.qos_controller import QoSController
from core.jarvis.os_bridge.win32 import avrt as avrt_win32
from core.jarvis.os_bridge.win32.kernel32 import (
    PROCESS_POWER_THROTTLING_CURRENT_VERSION,
    PROCESS_POWER_THROTTLING_EXECUTION_SPEED,
    PROCESS_POWER_THROTTLING_STATE as PROCESS_POWER_THROTTLING_STATE_STRUCT,
)

logger = logging.getLogger("OS_Bridge_Scheduler")

PowerThrottlingState = PROCESS_POWER_THROTTLING_STATE_STRUCT
_qos_controller = QoSController()


def _is_windows() -> bool:
    return os.name == "nt"


def enable_efficiency_mode() -> bool:
    """
    Applies EcoQoS and IDLE_PRIORITY_CLASS to the calling thread.
    Use this in Librarian/Forge to prevent Ryzen thermal spikes.
    """
    if not _is_windows():
        logger.warning("EcoQoS skipped: non-Windows host.")
        return False

    try:
        decision = _qos_controller.apply_background_policy(os.getpid(), None, "enable_efficiency_mode")
        return bool(decision.ecoqos_enabled or decision.background_lane)
    except Exception as exc:
        logger.error("Scheduler Fault: %s", exc)
        return False


def set_mmcss_priority(profile: str = "Pro Audio") -> Optional[int]:
    """
    Registers thread with Multimedia Class Scheduler (Pro Audio).
    Mandatory for Elysium (Real-Time Audio) to prevent stutter.
    """
    if not _is_windows():
        logger.warning("MMCSS skipped: non-Windows host.")
        return None

    try:
        dll = avrt_win32.bind()
        if dll is None:
            return None
        import ctypes

        task_index = ctypes.c_ulong(0)
        handle = dll.AvSetMmThreadCharacteristicsW(profile, ctypes.byref(task_index))
        if handle:
            logger.info("MMCSS: Pro Audio Priority Granted.")
            return int(handle)

        if profile != "Audio":
            fallback = dll.AvSetMmThreadCharacteristicsW("Audio", ctypes.byref(task_index))
            if fallback:
                logger.info("MMCSS: Audio Priority Granted (fallback).")
                return int(fallback)

        return None

    except Exception as exc:
        logger.error("MMCSS Registration Fault: %s", exc)
        return None


def set_pro_audio_priority(profile: str = "Pro Audio") -> Optional[int]:
    """Backward-compatible alias used by earlier modules."""
    return set_mmcss_priority(profile)


def revert_mmcss(handle: int) -> bool:
    """Reverts a previously registered MMCSS thread handle."""
    if not _is_windows() or not handle:
        return False

    try:
        dll = avrt_win32.bind()
        if dll is None:
            return False
        import ctypes
        from ctypes import wintypes

        return bool(dll.AvRevertMmThreadCharacteristics(wintypes.HANDLE(handle)))
    except Exception:
        return False


__all__ = [
    "PROCESS_POWER_THROTTLING_STATE_STRUCT",
    "PowerThrottlingState",
    "enable_efficiency_mode",
    "set_mmcss_priority",
    "set_pro_audio_priority",
    "revert_mmcss",
    "PROCESS_POWER_THROTTLING_CURRENT_VERSION",
    "PROCESS_POWER_THROTTLING_EXECUTION_SPEED",
]
