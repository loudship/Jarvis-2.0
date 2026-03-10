import ctypes
import logging
import os
from ctypes import wintypes
from typing import Optional

logger = logging.getLogger("OS_Bridge_Scheduler")

# Windows API Constants
PROCESS_POWER_THROTTLING_CURRENT_VERSION = 1
PROCESS_POWER_THROTTLING_EXECUTION_SPEED = 0x1
PROCESS_POWER_THROTTLING_STATE = 0x1F
IDLE_PRIORITY_CLASS = 0x00000040


class PROCESS_POWER_THROTTLING_STATE_STRUCT(ctypes.Structure):
    _fields_ = [
        ("Version", wintypes.ULONG),
        ("ControlMask", wintypes.ULONG),
        ("StateMask", wintypes.ULONG),
    ]


# Backward-compatible alias for existing imports.
PowerThrottlingState = PROCESS_POWER_THROTTLING_STATE_STRUCT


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
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.GetCurrentProcess()

        kernel32.SetPriorityClass.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        kernel32.SetPriorityClass.restype = wintypes.BOOL
        kernel32.SetProcessInformation.argtypes = [
            wintypes.HANDLE,
            wintypes.DWORD,
            wintypes.LPVOID,
            wintypes.DWORD,
        ]
        kernel32.SetProcessInformation.restype = wintypes.BOOL

        # 1. Set Priority to IDLE (Low impact)
        priority_ok = bool(kernel32.SetPriorityClass(handle, IDLE_PRIORITY_CLASS))

        # 2. Apply Power Throttling (EcoQoS)
        state = PROCESS_POWER_THROTTLING_STATE_STRUCT(
            PROCESS_POWER_THROTTLING_CURRENT_VERSION,
            PROCESS_POWER_THROTTLING_EXECUTION_SPEED,
            PROCESS_POWER_THROTTLING_EXECUTION_SPEED,
        )

        res = bool(
            kernel32.SetProcessInformation(
                handle,
                PROCESS_POWER_THROTTLING_STATE,
                ctypes.byref(state),
                ctypes.sizeof(state),
            )
        )

        if res and priority_ok:
            logger.info("EcoQoS: Efficiency Mode Engaged.")
            return True

        logger.warning("EcoQoS Failed: %s", ctypes.GetLastError())
        return False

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
        task_index = ctypes.c_ulong(0)
        avrt = ctypes.windll.avrt
        avrt.AvSetMmThreadCharacteristicsW.argtypes = [
            ctypes.c_wchar_p,
            ctypes.POINTER(ctypes.c_ulong),
        ]
        avrt.AvSetMmThreadCharacteristicsW.restype = wintypes.HANDLE

        handle = avrt.AvSetMmThreadCharacteristicsW(profile, ctypes.byref(task_index))
        if handle:
            logger.info("MMCSS: Pro Audio Priority Granted.")
            return int(handle)

        if profile != "Audio":
            fallback = avrt.AvSetMmThreadCharacteristicsW("Audio", ctypes.byref(task_index))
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
        avrt = ctypes.windll.avrt
        avrt.AvRevertMmThreadCharacteristics.argtypes = [wintypes.HANDLE]
        avrt.AvRevertMmThreadCharacteristics.restype = wintypes.BOOL
        return bool(avrt.AvRevertMmThreadCharacteristics(wintypes.HANDLE(handle)))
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
    "PROCESS_POWER_THROTTLING_STATE",
]
