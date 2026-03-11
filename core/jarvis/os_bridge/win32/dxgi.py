from __future__ import annotations

import ctypes
import os
import uuid

MB = 1024 * 1024
IID_IDXGIFactory1 = "770aae78-f26f-4dba-a829-253c83d1b387"
IID_IDXGIAdapter3 = "645967A4-1392-4310-A798-8053CE3E93FD"
DXGI_FACTORY_ENUM_ADAPTERS1_VTABLE_INDEX = 12
IDXGI_ADAPTER3_QUERY_VIDEO_MEMORY_INFO_VTABLE_INDEX = 14
DXGI_MEMORY_SEGMENT_GROUP_LOCAL = 0
DXGI_MEMORY_SEGMENT_GROUP_NON_LOCAL = 1


class GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", ctypes.c_uint32),
        ("Data2", ctypes.c_uint16),
        ("Data3", ctypes.c_uint16),
        ("Data4", ctypes.c_ubyte * 8),
    ]


class DXGI_QUERY_VIDEO_MEMORY_INFO(ctypes.Structure):
    _fields_ = [
        ("Budget", ctypes.c_uint64),
        ("CurrentUsage", ctypes.c_uint64),
        ("AvailableForReservation", ctypes.c_uint64),
        ("CurrentReservation", ctypes.c_uint64),
    ]


def guid_from_string(value: str) -> GUID:
    parsed = uuid.UUID(value)
    data4 = (ctypes.c_ubyte * 8).from_buffer_copy(parsed.bytes[8:])
    return GUID(parsed.time_low, parsed.time_mid, parsed.time_hi_version, data4)


def failed(hr: int) -> bool:
    return int(hr) < 0


def bind():
    if os.name != "nt":
        return None
    return ctypes.WinDLL("dxgi")

