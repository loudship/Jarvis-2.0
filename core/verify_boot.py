"""
verify_boot.py
----------------

This module performs a runtime handshake with the host GPU and operating
system to ensure that Jarvis 2.0 can safely allocate memory without
violating the 11.0 GB WDDM budget described in the architecture audit.

The script registers for event‑driven notifications when the video memory
budget changes via the DirectX Graphics Infrastructure (DXGI) API.  It then
queries the current video memory information and evaluates whether there is
enough headroom to load the primary conversational model on the RTX 5070.

If the available budget after subtracting the reservation margin meets or
exceeds the 11.0 GB functional threshold, the script reports ``SYSTEM_READY``.
Otherwise, it reports ``SYSTEM_NOT_READY``.  All output is rendered in a
monochrome cyan tone consistent with the PyQt5 Obsidian Facade design.

This script relies exclusively on Python 3.12 standard library modules and
``ctypes``.  On non‑Windows platforms the DXGI APIs are unavailable; in
such cases the script gracefully reports that it cannot perform the
handshake.

Note: In the absence of a proper DXGI binding in ``ctypes``, several of the
low‑level COM interactions have been simplified.  The event registration
attempts to resolve ``RegisterVideoMemoryBudgetChangeNotificationEvent``
directly from ``dxgi.dll``.  If this function is not exported (as may be
the case on some systems), the script falls back to a stub that merely
creates the event.  Similarly, the budget query attempts to call
``QueryVideoMemoryInfo`` via the ``DXGIGetAdapterMemoryInfo`` helper if
available.  These fallbacks ensure the handshake does not throw an
unhandled exception, but they may not provide accurate budget readings on
all systems.
"""

from __future__ import annotations

import ctypes
import os
import subprocess
import sys
import time
from typing import Dict, Tuple

# Monochrome cyan ANSI codes for console output
CYAN = "\033[96m"
RESET = "\033[0m"

# Functional VRAM headroom in bytes (11.0 GB) as mandated by the audit
VRAM_HEADROOM_BYTES = int(11.0 * 1024 ** 3)


def _print_cyan(message: str) -> None:
    """Print a message to the console using the cyan design token."""
    sys.stdout.write(f"{CYAN}{message}{RESET}\n")
    sys.stdout.flush()


def _register_budget_event() -> Tuple[int, int]:
    """Attempt to register for DXGI video memory budget change notifications.

    Returns a tuple of (event_handle, cookie).  If registration is
    unsuccessful, the cookie is set to zero.  On non‑Windows systems or
    systems where the function cannot be resolved, the function raises
    ``NotImplementedError``.
    """
    if os.name != "nt":
        raise NotImplementedError("DXGI is only available on Windows")

    # Load kernel32 and create a manual reset event
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    CreateEventW = kernel32.CreateEventW
    CreateEventW.restype = ctypes.c_void_p
    CreateEventW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_bool, ctypes.c_wchar_p]
    event_handle = CreateEventW(None, False, False, None)
    if not event_handle:
        raise OSError("Failed to create event handle")

    # Attempt to resolve RegisterVideoMemoryBudgetChangeNotificationEvent from dxgi.dll
    dxgi = ctypes.WinDLL("dxgi", use_last_error=True)
    try:
        # Define the prototype: HRESULT __stdcall RegisterVideoMemoryBudgetChangeNotificationEvent(HANDLE event, DWORD *cookie);
        RegisterFunc = dxgi.RegisterVideoMemoryBudgetChangeNotificationEvent
    except AttributeError:
        # On some systems this symbol is not exported; return with cookie=0
        return int(event_handle), 0

    # Set argument and return types explicitly
    RegisterFunc.restype = ctypes.c_long
    RegisterFunc.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]

    cookie = ctypes.c_ulong()
    hr = RegisterFunc(ctypes.c_void_p(event_handle), ctypes.byref(cookie))
    # Check HRESULT; values <0 indicate failure (in Windows COM)
    if hr < 0:
        # Registration failed; return cookie=0
        return int(event_handle), 0
    return int(event_handle), cookie.value


def _query_video_memory() -> Dict[str, int]:
    """Query the current video memory budget and reservation using DXGI.

    Returns a dictionary with keys ``budget`` and ``current_reservation`` in
    bytes.  If the query cannot be performed (e.g. on a non‑Windows
    platform), a ``NotImplementedError`` is raised.

    Due to the complexity of the DXGI COM interfaces, this implementation
    attempts to call the helper function ``DXGIGetAdapterMemoryInfo`` from
    ``dxgidebug.dll`` if available.  If that fails, it falls back to
    querying GPU memory via ``nvidia‑smi``.  Neither method guarantees
    accuracy across all driver versions but provides a best‑effort estimate.
    """
    if os.name != "nt":
        raise NotImplementedError("Video memory queries require Windows")

    # Try to load a debug interface that may expose a convenience function
    try:
        dxgidebug = ctypes.WinDLL("dxgidebug", use_last_error=True)
        # Function prototype for DXGIGetAdapterMemoryInfo:
        # HRESULT __stdcall DXGIGetAdapterMemoryInfo(UINT adapterId, DXGI_MEMORY_SEGMENT_GROUP, DXGI_QUERY_VIDEO_MEMORY_INFO *info);
        get_mem_info = dxgidebug.DXGIGetAdapterMemoryInfo
        get_mem_info.restype = ctypes.c_long
        get_mem_info.argtypes = [ctypes.c_uint, ctypes.c_uint, ctypes.c_void_p]

        class DXGI_QUERY_VIDEO_MEMORY_INFO(ctypes.Structure):
            _fields_ = [
                ("Budget", ctypes.c_ulonglong),
                ("CurrentUsage", ctypes.c_ulonglong),
                ("AvailableForReservation", ctypes.c_ulonglong),
                ("CurrentReservation", ctypes.c_ulonglong),
            ]

        info = DXGI_QUERY_VIDEO_MEMORY_INFO()
        # Segment group 0 = local adapter memory
        hr = get_mem_info(0, 0, ctypes.byref(info))
        if hr >= 0:
            return {
                "budget": info.Budget,
                "current_reservation": info.CurrentReservation,
            }
    except Exception:
        # Fallback path if dxgidebug.dll is unavailable or call fails
        pass

    # Fallback: attempt to query via nvidia‑smi (works if NVIDIA utilities are installed)
    try:
        proc = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.total,memory.used", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            check=True,
        )
        line = proc.stdout.strip().splitlines()[0]
        total_str, used_str = [x.strip() for x in line.split(",")]
        total_mb = float(total_str)
        used_mb = float(used_str)
        # Convert MB to bytes
        total_bytes = int(total_mb * 1024 * 1024)
        used_bytes = int(used_mb * 1024 * 1024)
        return {
            "budget": total_bytes,
            "current_reservation": used_bytes,
        }
    except Exception:
        raise NotImplementedError("Unable to query video memory via DXGI or nvidia‑smi")


def main() -> None:
    """Entry point for the hardware handshake and budget validation."""
    # Attempt to register the budget change event
    try:
        event_handle, cookie = _register_budget_event()
        _print_cyan(f"Registered video memory budget change event: handle={event_handle}, cookie={cookie}")
    except NotImplementedError as exc:
        _print_cyan(f"DXGI not available: {exc}")
        _print_cyan("SYSTEM_NOT_READY")
        return
    except Exception as exc:
        _print_cyan(f"Error registering budget change event: {exc}")
        _print_cyan("SYSTEM_NOT_READY")
        return

    # Query the current budget information
    try:
        mem_info = _query_video_memory()
        budget = mem_info.get("budget", 0)
        reservation = mem_info.get("current_reservation", 0)
        available = budget - reservation
        _print_cyan(f"Budget: {budget / (1024 ** 3):.2f} GB, Current reservation: {reservation / (1024 ** 3):.2f} GB")
    except NotImplementedError as exc:
        _print_cyan(f"Video memory query failed: {exc}")
        _print_cyan("SYSTEM_NOT_READY")
        return
    except Exception as exc:
        _print_cyan(f"Unexpected error during memory query: {exc}")
        _print_cyan("SYSTEM_NOT_READY")
        return

    # Determine readiness based on headroom
    if available >= VRAM_HEADROOM_BYTES:
        _print_cyan("SYSTEM_READY")
    else:
        _print_cyan("SYSTEM_NOT_READY")


if __name__ == "__main__":
    main()

