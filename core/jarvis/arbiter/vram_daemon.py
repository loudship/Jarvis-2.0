import ctypes
import logging
import threading
import time
import uuid
from enum import IntEnum
from typing import Optional, Tuple

from core.jarvis.umb.umb_daemon import umb

logger = logging.getLogger("VRAM_Arbiter")


class VRAMRisk(IntEnum):
    NORMAL = 0      # < 8GB: All lanes active.
    CONSTRAINED = 1 # 8-10GB: Pause Librarian/Forge synthesis.
    CRITICAL = 2    # 10-11.488GB: Evict Diffusion/VLM lanes.
    OOM_DANGER = 3  # >=11.488GB: Emergency flush / Yield all to OS.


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


IID_IDXGIFactory1 = "770aae78-f26f-4dba-a829-253c83d1b387"
IID_IDXGIAdapter3 = "645967A4-1392-4310-A798-8053CE3E93FD"
DXGI_FACTORY_ENUM_ADAPTERS1_VTABLE_INDEX = 12
IDXGI_ADAPTER3_QUERY_VIDEO_MEMORY_INFO_VTABLE_INDEX = 14
DXGI_MEMORY_SEGMENT_GROUP_LOCAL = 0


def _guid_from_string(value: str) -> GUID:
    parsed = uuid.UUID(value)
    data4 = (ctypes.c_ubyte * 8).from_buffer_copy(parsed.bytes[8:])
    return GUID(parsed.time_low, parsed.time_mid, parsed.time_hi_version, data4)


def _failed(hr: int) -> bool:
    return int(hr) < 0


class VRAMArbiter:
    """
    V4 Hardware Law: Prevents WDDM paging thrash by monitoring
    the RTX 5070 budget in real-time.
    """

    def __init__(self, poll_rate_ms: int = 500):
        self.poll_rate = max(100, int(poll_rate_ms)) / 1000.0
        self.current_risk: Optional[VRAMRisk] = None
        self.current_usage_mb: int = 0
        self.current_budget_mb: int = 0

        self._active = False
        self._thread: Optional[threading.Thread] = None
        self._lock = threading.Lock()

        self._fallback_usage_mb = 2450
        self._dxgi = None
        self._create_dxgi_factory1 = None
        self._have_dxgi = self._bind_dxgi()

    def _bind_dxgi(self) -> bool:
        """Binds CreateDXGIFactory1 for direct DXGI telemetry via ctypes."""
        try:
            self._dxgi = ctypes.WinDLL("dxgi")
            create_factory = self._dxgi.CreateDXGIFactory1
            create_factory.argtypes = [ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p)]
            create_factory.restype = ctypes.c_long
            self._create_dxgi_factory1 = create_factory
            return True
        except Exception as exc:
            logger.warning("DXGI binding unavailable. Falling back to simulated telemetry: %s", exc)
            self._dxgi = None
            self._create_dxgi_factory1 = None
            return False

    def start(self):
        if self._active:
            return

        self._active = True
        self._thread = threading.Thread(
            target=self._monitor_loop,
            daemon=True,
            name="Arbiter_Monitor",
        )
        self._thread.start()
        logger.info("VRAM Arbiter online. 12GB Physical Envelope mapped.")

    def stop(self):
        self._active = False
        if self._thread:
            self._thread.join(timeout=2.0)
        logger.info("VRAM Arbiter suspended.")

    def _get_com_method(self, com_obj: ctypes.c_void_p, index: int, restype, *argtypes):
        vtable_ptr = ctypes.cast(com_obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        method_address = vtable_ptr[index]
        prototype = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)
        return prototype(method_address)

    def _release_com(self, com_obj: Optional[ctypes.c_void_p]):
        if not com_obj:
            return
        if not getattr(com_obj, "value", None):
            return
        release = self._get_com_method(com_obj, 2, ctypes.c_ulong)
        release(com_obj)

    def _query_dxgi_video_memory_info(self) -> Tuple[int, int]:
        if not self._create_dxgi_factory1:
            raise RuntimeError("CreateDXGIFactory1 is not bound")

        factory = ctypes.c_void_p()
        adapter1 = ctypes.c_void_p()
        adapter3 = ctypes.c_void_p()

        iid_factory = _guid_from_string(IID_IDXGIFactory1)
        iid_adapter3 = _guid_from_string(IID_IDXGIAdapter3)

        try:
            hr = self._create_dxgi_factory1(ctypes.byref(iid_factory), ctypes.byref(factory))
            if _failed(hr):
                raise RuntimeError(f"CreateDXGIFactory1 failed: HRESULT=0x{ctypes.c_ulong(hr).value:08X}")

            enum_adapters1 = self._get_com_method(
                factory,
                DXGI_FACTORY_ENUM_ADAPTERS1_VTABLE_INDEX,
                ctypes.c_long,
                ctypes.c_uint,
                ctypes.POINTER(ctypes.c_void_p),
            )
            hr = enum_adapters1(factory, 0, ctypes.byref(adapter1))
            if _failed(hr):
                raise RuntimeError(f"EnumAdapters1 failed: HRESULT=0x{ctypes.c_ulong(hr).value:08X}")

            query_interface = self._get_com_method(
                adapter1,
                0,
                ctypes.c_long,
                ctypes.POINTER(GUID),
                ctypes.POINTER(ctypes.c_void_p),
            )
            hr = query_interface(adapter1, ctypes.byref(iid_adapter3), ctypes.byref(adapter3))
            if _failed(hr):
                raise RuntimeError(f"QueryInterface(IDXGIAdapter3) failed: HRESULT=0x{ctypes.c_ulong(hr).value:08X}")

            query_video_memory_info = self._get_com_method(
                adapter3,
                IDXGI_ADAPTER3_QUERY_VIDEO_MEMORY_INFO_VTABLE_INDEX,
                ctypes.c_long,
                ctypes.c_uint32,
                ctypes.c_uint32,
                ctypes.POINTER(DXGI_QUERY_VIDEO_MEMORY_INFO),
            )

            info = DXGI_QUERY_VIDEO_MEMORY_INFO()
            hr = query_video_memory_info(
                adapter3,
                0,
                DXGI_MEMORY_SEGMENT_GROUP_LOCAL,
                ctypes.byref(info),
            )
            if _failed(hr):
                raise RuntimeError(f"QueryVideoMemoryInfo failed: HRESULT=0x{ctypes.c_ulong(hr).value:08X}")

            usage_mb = int(info.CurrentUsage // (1024 * 1024))
            budget_mb = int(info.Budget // (1024 * 1024))
            return usage_mb, budget_mb

        finally:
            self._release_com(adapter3)
            self._release_com(adapter1)
            self._release_com(factory)

    def _get_dxgi_usage(self) -> Tuple[int, int]:
        """Queries DXGI for current process-group VRAM usage in MB."""
        if self._have_dxgi:
            try:
                return self._query_dxgi_video_memory_info()
            except Exception as exc:
                logger.debug("DXGI query failed; using fallback telemetry: %s", exc)

        return self._fallback_usage_mb, 12288

    def _monitor_loop(self):
        while self._active:
            usage_mb, budget_mb = self._get_dxgi_usage()
            new_risk = self._calculate_risk(usage_mb)

            with self._lock:
                old_risk = self.current_risk
                self.current_usage_mb = usage_mb
                self.current_budget_mb = budget_mb

            if old_risk is None or new_risk != old_risk:
                self._broadcast_risk_shift(new_risk, usage_mb, budget_mb)
                with self._lock:
                    self.current_risk = new_risk

            time.sleep(self.poll_rate)

    def _calculate_risk(self, usage_mb: int) -> VRAMRisk:
        if usage_mb < 8000:
            return VRAMRisk.NORMAL
        if usage_mb < 10000:
            return VRAMRisk.CONSTRAINED
        if usage_mb < 11488:
            return VRAMRisk.CRITICAL
        return VRAMRisk.OOM_DANGER

    def _broadcast_risk_shift(self, risk: VRAMRisk, usage_mb: int, budget_mb: int):
        logger.warning("VRAM RISK SHIFT: %s (%sMB / %sMB)", risk.name, usage_mb, budget_mb)

        umb.log_event(
            "VRAM_ARBITER_ALERT",
            {
                "risk": int(risk.value),
                "risk_name": risk.name,
                "usage_mb": int(usage_mb),
                "budget_mb": int(budget_mb),
                "thresholds_mb": {
                    "constrained": 8000,
                    "critical": 10000,
                    "oom_danger": 11488,
                },
                "timestamp": time.time(),
            },
        )


arbiter = VRAMArbiter()


__all__ = ["VRAMRisk", "VRAMArbiter", "arbiter", "DXGI_QUERY_VIDEO_MEMORY_INFO"]
