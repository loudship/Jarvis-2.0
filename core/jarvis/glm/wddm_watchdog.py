from __future__ import annotations

import ctypes
import logging
import os
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Dict, Optional

from core.jarvis.glm.contracts import BudgetSnapshot
from core.jarvis.os_bridge.win32 import dxgi

logger = logging.getLogger("WDDM_Watchdog")

MB = 1024 * 1024

class WDDMWatchdog(threading.Thread):
    def __init__(
        self,
        on_shared_pressure: Callable[[float, float], Any],
        on_sample: Callable[[BudgetSnapshot], Any] | None = None,
        on_emergency_evict: Callable[[str, BudgetSnapshot], Any] | None = None,
        jarvis_usage_provider: Callable[[], int] | None = None,
        adapter_luid: Any | None = None,
        poll_interval_s: float = 0.1,
        shared_spike_mb: int = 500,
        local_spike_mb: int = 768,
    ):
        super().__init__(daemon=True, name="WDDM_Watchdog")
        self.on_shared_pressure = on_shared_pressure
        self.on_sample = on_sample
        self.on_emergency_evict = on_emergency_evict
        self.jarvis_usage_provider = jarvis_usage_provider
        self.adapter_luid = adapter_luid
        self.poll_interval_s = max(0.05, float(poll_interval_s))
        self.shared_spike_mb = max(1, int(shared_spike_mb))
        self.local_spike_mb = max(64, int(local_spike_mb))

        self._stop_event = threading.Event()
        self._bind_lock = threading.Lock()
        self._pressure_active = False
        self._external_pressure_active = False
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
                self._dxgi = dxgi.bind()
                if self._dxgi is None:
                    return False
                create_factory = self._dxgi.CreateDXGIFactory1
                create_factory.argtypes = [ctypes.POINTER(dxgi.GUID), ctypes.POINTER(ctypes.c_void_p)]
                create_factory.restype = ctypes.c_long
                self._create_dxgi_factory1 = create_factory

                iid_factory = dxgi.guid_from_string(dxgi.IID_IDXGIFactory1)
                hr = self._create_dxgi_factory1(ctypes.byref(iid_factory), ctypes.byref(self._factory))
                if dxgi.failed(hr):
                    raise RuntimeError(f"CreateDXGIFactory1 failed: HRESULT=0x{ctypes.c_ulong(hr).value:08X}")

                enum_adapters1 = self._get_com_method(
                    self._factory,
                    dxgi.DXGI_FACTORY_ENUM_ADAPTERS1_VTABLE_INDEX,
                    ctypes.c_long,
                    ctypes.c_uint,
                    ctypes.POINTER(ctypes.c_void_p),
                )
                hr = enum_adapters1(self._factory, 0, ctypes.byref(self._adapter1))
                if dxgi.failed(hr):
                    raise RuntimeError(f"EnumAdapters1 failed: HRESULT=0x{ctypes.c_ulong(hr).value:08X}")

                query_interface = self._get_com_method(
                    self._adapter1,
                    0,
                    ctypes.c_long,
                    ctypes.POINTER(dxgi.GUID),
                    ctypes.POINTER(ctypes.c_void_p),
                )
                iid_adapter3 = dxgi.guid_from_string(dxgi.IID_IDXGIAdapter3)
                hr = query_interface(self._adapter1, ctypes.byref(iid_adapter3), ctypes.byref(self._adapter3))
                if dxgi.failed(hr):
                    raise RuntimeError(f"QueryInterface(IDXGIAdapter3) failed: HRESULT=0x{ctypes.c_ulong(hr).value:08X}")

                self._query_video_memory_info_fn = self._get_com_method(
                    self._adapter3,
                    dxgi.IDXGI_ADAPTER3_QUERY_VIDEO_MEMORY_INFO_VTABLE_INDEX,
                    ctypes.c_long,
                    ctypes.c_uint32,
                    ctypes.c_uint32,
                    ctypes.POINTER(dxgi.DXGI_QUERY_VIDEO_MEMORY_INFO),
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
        info = dxgi.DXGI_QUERY_VIDEO_MEMORY_INFO()
        hr = self._query_video_memory_info_fn(self._adapter3, 0, int(segment_group), ctypes.byref(info))
        if dxgi.failed(hr):
            raise RuntimeError(f"QueryVideoMemoryInfo failed: HRESULT=0x{ctypes.c_ulong(hr).value:08X}")

        return {
            "usage_mb": int(info.CurrentUsage // MB),
            "budget_mb": int(info.Budget // MB),
        }

    def sample(self) -> Dict[str, float | int]:
        return self.sample_budget().as_dict()

    def sample_budget(self) -> BudgetSnapshot:
        local = self._query_video_memory_info(dxgi.DXGI_MEMORY_SEGMENT_GROUP_LOCAL)
        shared = self._query_video_memory_info(dxgi.DXGI_MEMORY_SEGMENT_GROUP_NON_LOCAL)
        return BudgetSnapshot(
            local_usage_mb=int(local.get("usage_mb", 0)),
            local_budget_mb=int(local.get("budget_mb", 0)),
            shared_usage_mb=int(shared.get("usage_mb", 0)),
            shared_budget_mb=int(shared.get("budget_mb", 0)),
            sampled_at=time.time(),
        )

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

    def _detect_external_pressure(
        self,
        current_sample: Dict[str, float | int],
        previous_sample: Dict[str, float | int] | None,
    ) -> bool:
        current_local = int(current_sample.get("local_usage_mb", 0) or 0)
        previous_local = int(previous_sample.get("local_usage_mb", 0) or 0) if previous_sample else 0
        local_delta = max(0, current_local - previous_local)

        try:
            jarvis_usage_mb = int(self.jarvis_usage_provider() or 0) if callable(self.jarvis_usage_provider) else 0
        except Exception:
            jarvis_usage_mb = 0

        external_overage = max(0, current_local - jarvis_usage_mb)
        if local_delta < self.local_spike_mb or external_overage < self.local_spike_mb:
            self._external_pressure_active = False
            return False

        if not self._external_pressure_active:
            self._external_pressure_active = True
            return True
        return False

    def run(self) -> None:
        previous_sample: Dict[str, float | int] | None = None
        while not self._stop_event.is_set():
            try:
                current_sample = self.sample()
                if callable(self.on_sample):
                    self.on_sample(
                        BudgetSnapshot(
                            local_usage_mb=int(current_sample.get("local_usage_mb", 0) or 0),
                            local_budget_mb=int(current_sample.get("local_budget_mb", 0) or 0),
                            shared_usage_mb=int(current_sample.get("shared_usage_mb", 0) or 0),
                            shared_budget_mb=int(current_sample.get("shared_budget_mb", 0) or 0),
                            sampled_at=float(current_sample.get("timestamp", time.time()) or time.time()),
                        )
                    )
                if self._detect_pressure(current_sample, previous_sample):
                    shared_usage_mb = float(current_sample.get("shared_usage_mb", 0) or 0.0)
                    local_usage_mb = float(current_sample.get("local_usage_mb", 0) or 0.0)
                    self.on_shared_pressure(shared_usage_mb, local_usage_mb)
                if self._detect_external_pressure(current_sample, previous_sample) and callable(self.on_emergency_evict):
                    self.on_emergency_evict(
                        "non_jarvis_vram_spike",
                        BudgetSnapshot(
                            local_usage_mb=int(current_sample.get("local_usage_mb", 0) or 0),
                            local_budget_mb=int(current_sample.get("local_budget_mb", 0) or 0),
                            shared_usage_mb=int(current_sample.get("shared_usage_mb", 0) or 0),
                            shared_budget_mb=int(current_sample.get("shared_budget_mb", 0) or 0),
                            sampled_at=float(current_sample.get("timestamp", time.time()) or time.time()),
                        ),
                    )
                previous_sample = current_sample
            except Exception as exc:
                logger.debug("WDDM Watchdog sample failure: %s", exc)
            self._stop_event.wait(self.poll_interval_s)
        self._close_dxgi()

    def stop(self) -> None:
        self._stop_event.set()


__all__ = [
    "BudgetSnapshot",
    "dxgi",
    "WDDMWatchdog",
]
