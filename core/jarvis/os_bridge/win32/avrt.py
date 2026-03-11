from __future__ import annotations

import ctypes
import os
from ctypes import wintypes


def bind():
    if os.name != "nt":
        return None

    dll = ctypes.WinDLL("avrt", use_last_error=True)
    dll.AvSetMmThreadCharacteristicsW.argtypes = [
        ctypes.c_wchar_p,
        ctypes.POINTER(ctypes.c_ulong),
    ]
    dll.AvSetMmThreadCharacteristicsW.restype = wintypes.HANDLE

    dll.AvRevertMmThreadCharacteristics.argtypes = [wintypes.HANDLE]
    dll.AvRevertMmThreadCharacteristics.restype = wintypes.BOOL
    return dll

