from __future__ import annotations

import ctypes
import logging
import os
import threading
import time
import uuid
from dataclasses import dataclass
from typing import Any, Callable, Dict, Optional

logger = logging.getLogger("WDDM_Watchdog")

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


@dataclass(frozen=True)
class WDDMSample:
    local_usage_mb: int
    local_budget_mb: int
    shared_usage_mb: int
    shared_budget_mb: int
    timestamp: float

    def as_dict(self) -> Dict[str, float | int]:
        return {
            "local_usage_mb": self.local_usage_mb,
            "local_budget_mb": self.local_budget_mb,
            "shared_usage_mb": self.shared_usage_mb,
            "shared_budget_mb": self.shared_budget_mb,
            "timestamp": self.timestamp,
        }


def _guid_from_string(value: str) -> GUID:
    parsed = uuid.UUID(value)
    data4 = (ctypes.c_ubyte * 8).from_buffer_copy(parsed.bytes[8:])
    return GUID(parsed.time_low, parsed.time_mid, parsed.time_hi_version, data4)


def _failed(hr: int) -> bool:
    return int(hr) < 0


class WDDMWatchdog(threading.Thread):
    def __init__(
        self,
        on_shared_pressure: Callable[[float, float], Any],
        adapter_luid: Any | None = None,
        poll_interval_s: float = 0.1,
        shared_spike_mb: int = 500,
    ):
        super().__init__(daemon=True, name="WDDM_Watchdog")
        self.on_shared_pressure = on_shared_pressure
        self.adapter_luid = adapter_luid
        self.poll_interval_s = max(0.05, float(poll_interval_s))
        self.shared_spike_mb = max(1, int(shared_spike_mb))

        self._stop_event = threading.Event()
        self._bind_lock = threading.Lock()
        self._pressure_active = False
        self._dxgi = None
        self._create_dxgi_factory1 = None
        self._factory = ctypes.c_void_p()
        self._adapter1 = ctypes.c_void_p()
        self._adapter3 = ctypes.c_void_p()
        self._query_video_memory_info_fn = None
        self._bound = False

    def _get_com_method(self, com_obj: ctypes.c_void_p, index: int, restype, *argtypes):
        vtable_ptr = ctypes.cast(com_obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        method_address = vtable_ptr[index]
        prototype = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)
        return prototype(method_address)

    def _release_com(self, com_obj: Optional[ctypes.c_void_p]) -> None:
        if not com_obj or not getattr(com_obj, "value", None):
            return
        release = self._get_com_method(com_obj, 2, ctypes.c_ulong)
        release(com_obj)

    def _close_dxgi(self) -> None:
        self._query_video_memory_info_fn = None
        self._release_com(self._adapter3)
        self._release_com(self._adapter1)
        self._release_com(self._factory)
        self._adapter3 = ctypes.c_void_p()
        self._adapter1 = ctypes.c_void_p()
        self._factory = ctypes.c_void_p()
        self._bound = False

    def _bind_dxgi(self) -> bool:
        with self._bind_lock:
            if self._bound:
                return True
            if os.name != "nt":
                return False
            try:
                self._dxgi = ctypes.WinDLL("dxgi")
                create_factory = self._dxgi.CreateDXGIFactory1
                create_factory.argtypes = [ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p)]
                create_factory.restype = ctypes.c_long
                self._create_dxgi_factory1 = create_factory

                iid_factory = _guid_from_string(IID_IDXGIFactory1)
                hr = self._create_dxgi_factory1(ctypes.byref(iid_factory), ctypes.byref(self._factory))
                if _failed(hr):
                    raise RuntimeError(f"CreateDXGIFactory1 failed: HRESULT=0x{ctypes.c_ulong(hr).value:08X}")

                enum_adapters1 = self._get_com_method(
                    self._factory,
                    DXGI_FACTORY_ENUM_ADAPTERS1_VTABLE_INDEX,
                    ctypes.c_long,
                    ctypes.c_uint,
                    ctypes.POINTER(ctypes.c_void_p),
                )
                hr = enum_adapters1(self._factory, 0, ctypes.byref(self._adapter1))
                if _failed(hr):
                    raise RuntimeError(f"EnumAdapters1 failed: HRESULT=0x{ctypes.c_ulong(hr).value:08X}")

                query_interface = self._get_com_method(
                    self._adapter1,
                    0,
                    ctypes.c_long,
                    ctypes.POINTER(GUID),
                    ctypes.POINTER(ctypes.c_void_p),
                )
                iid_adapter3 = _guid_from_string(IID_IDXGIAdapter3)
                hr = query_interface(self._adapter1, ctypes.byref(iid_adapter3), ctypes.byref(self._adapter3))
                if _failed(hr):
                    raise RuntimeError(f"QueryInterface(IDXGIAdapter3) failed: HRESULT=0x{ctypes.c_ulong(hr).value:08X}")

                self._query_video_memory_info_fn = self._get_com_method(
                    self._adapter3,
                    IDXGI_ADAPTER3_QUERY_VIDEO_MEMORY_INFO_VTABLE_INDEX,
                    ctypes.c_long,
                    ctypes.c_uint32,
                    ctypes.c_uint32,
                    ctypes.POINTER(DXGI_QUERY_VIDEO_MEMORY_INFO),
                )
                self._bound = True
                return True
            except Exception as exc:
                logger.warning("WDDM Watchdog: DXGI binding unavailable, watchdog disabled: %s", exc)
                self._close_dxgi()
                return False

    def _query_video_memory_info(self, segment_group: int) -> Dict[str, int]:
        if not self._bound and not self._bind_dxgi():
            return {"usage_mb": 0, "budget_mb": 0}

        assert self._query_video_memory_info_fn is not None
        info = DXGI_QUERY_VIDEO_MEMORY_INFO()
        hr = self._query_video_memory_info_fn(self._adapter3, 0, int(segment_group), ctypes.byref(info))
        if _failed(hr):
            raise RuntimeError(f"QueryVideoMemoryInfo failed: HRESULT=0x{ctypes.c_ulong(hr).value:08X}")

        return {
            "usage_mb": int(info.CurrentUsage // MB),
            "budget_mb": int(info.Budget // MB),
        }

    def sample(self) -> Dict[str, float | int]:
        local = self._query_video_memory_info(DXGI_MEMORY_SEGMENT_GROUP_LOCAL)
        shared = self._query_video_memory_info(DXGI_MEMORY_SEGMENT_GROUP_NON_LOCAL)
        return WDDMSample(
            local_usage_mb=int(local.get("usage_mb", 0)),
            local_budget_mb=int(local.get("budget_mb", 0)),
            shared_usage_mb=int(shared.get("usage_mb", 0)),
            shared_budget_mb=int(shared.get("budget_mb", 0)),
            timestamp=time.time(),
        ).as_dict()

    def _detect_pressure(
        self,
        current_sample: Dict[str, float | int],
        previous_sample: Dict[str, float | int] | None,
    ) -> bool:
        current_shared = int(current_sample.get("shared_usage_mb", 0) or 0)
        previous_shared = int(previous_sample.get("shared_usage_mb", 0) or 0) if previous_sample else 0

        if current_shared <= self.shared_spike_mb:
            self._pressure_active = False
            return False

        if not self._pressure_active or previous_shared <= self.shared_spike_mb:
            self._pressure_active = True
            return True

        return False

    def run(self) -> None:
        previous_sample: Dict[str, float | int] | None = None
        while not self._stop_event.is_set():
            try:
                current_sample = self.sample()
                if self._detect_pressure(current_sample, previous_sample):
                    shared_usage_mb = float(current_sample.get("shared_usage_mb", 0) or 0.0)
                    local_usage_mb = float(current_sample.get("local_usage_mb", 0) or 0.0)
                    self.on_shared_pressure(shared_usage_mb, local_usage_mb)
                previous_sample = current_sample
            except Exception as exc:
                logger.debug("WDDM Watchdog sample failure: %s", exc)
            self._stop_event.wait(self.poll_interval_s)
        self._close_dxgi()

    def stop(self) -> None:
        self._stop_event.set()


__all__ = [
    "DXGI_MEMORY_SEGMENT_GROUP_LOCAL",
    "DXGI_MEMORY_SEGMENT_GROUP_NON_LOCAL",
    "DXGI_QUERY_VIDEO_MEMORY_INFO",
    "WDDMSample",
    "WDDMWatchdog",
]
