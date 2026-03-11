from __future__ import annotations

import ctypes
import os
from ctypes import wintypes

EVENT_SYSTEM_FOREGROUND = 0x0003
WINEVENT_OUTOFCONTEXT = 0x0000
WM_QUIT = 0x0012
PM_REMOVE = 0x0001

HWINEVENTHOOK = wintypes.HANDLE
WinEventProc = ctypes.WINFUNCTYPE(
    None,
    HWINEVENTHOOK,
    wintypes.DWORD,
    wintypes.HWND,
    wintypes.LONG,
    wintypes.LONG,
    wintypes.DWORD,
    wintypes.DWORD,
)


class MSG(ctypes.Structure):
    _fields_ = [
        ("hwnd", wintypes.HWND),
        ("message", wintypes.UINT),
        ("wParam", wintypes.WPARAM),
        ("lParam", wintypes.LPARAM),
        ("time", wintypes.DWORD),
        ("pt_x", ctypes.c_long),
        ("pt_y", ctypes.c_long),
        ("lPrivate", wintypes.DWORD),
    ]


def bind():
    if os.name != "nt":
        return None

    dll = ctypes.WinDLL("user32", use_last_error=True)
    dll.SetWinEventHook.argtypes = [
        wintypes.UINT,
        wintypes.UINT,
        wintypes.HMODULE,
        WinEventProc,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.UINT,
    ]
    dll.SetWinEventHook.restype = HWINEVENTHOOK

    dll.UnhookWinEvent.argtypes = [HWINEVENTHOOK]
    dll.UnhookWinEvent.restype = wintypes.BOOL

    dll.GetMessageW.argtypes = [ctypes.POINTER(MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
    dll.GetMessageW.restype = wintypes.BOOL

    dll.TranslateMessage.argtypes = [ctypes.POINTER(MSG)]
    dll.TranslateMessage.restype = wintypes.BOOL

    dll.DispatchMessageW.argtypes = [ctypes.POINTER(MSG)]
    dll.DispatchMessageW.restype = wintypes.LPARAM

    dll.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    dll.GetWindowThreadProcessId.restype = wintypes.DWORD

    dll.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    dll.GetWindowTextW.restype = ctypes.c_int

    dll.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    dll.GetClassNameW.restype = ctypes.c_int

    dll.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    dll.PostThreadMessageW.restype = wintypes.BOOL
    return dll

