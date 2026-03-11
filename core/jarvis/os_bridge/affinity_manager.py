import ctypes
import logging
import os
from ctypes import wintypes
from typing import Optional, Sequence

try:
    import psutil
except ImportError:  # pragma: no cover
    psutil = None  # type: ignore[assignment]

logger = logging.getLogger("OS_Bridge_Affinity")

# Windows Internal Constants for 9950X Optimization
THREAD_MODE_BACKGROUND_BEGIN = 0x00010000
THREAD_MODE_BACKGROUND_END = 0x00020000
THREAD_PRIORITY_HIGHEST = 2
THREAD_SET_INFORMATION = 0x0020
THREAD_QUERY_INFORMATION = 0x0040
THREAD_SET_LIMITED_INFORMATION = 0x0400
PROCESS_SET_INFORMATION = 0x0200
PROCESS_QUERY_INFORMATION = 0x0400
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
PROCESS_SET_QUOTA = 0x0100
PROCESS_TERMINATE = 0x0001
IDLE_PRIORITY_CLASS = 0x00000040
PROCESS_INFORMATION_CLASS_IO_PRIORITY = 33
IO_PRIORITY_HINT_VERY_LOW = 0
TOKEN_ADJUST_PRIVILEGES = 0x0020
TOKEN_QUERY = 0x0008
SE_PRIVILEGE_ENABLED = 0x00000002
ERROR_NOT_ALL_ASSIGNED = 1300
JOB_OBJECT_LIMIT_AFFINITY = 0x00000010
JOB_OBJECT_LIMIT_PRIORITY_CLASS = 0x00000020
JobObjectExtendedLimitInformation = 9


class LUID(ctypes.Structure):
    _fields_ = [("LowPart", wintypes.DWORD), ("HighPart", wintypes.LONG)]


class LUID_AND_ATTRIBUTES(ctypes.Structure):
    _fields_ = [("Luid", LUID), ("Attributes", wintypes.DWORD)]


class TOKEN_PRIVILEGES(ctypes.Structure):
    _fields_ = [("PrivilegeCount", wintypes.DWORD), ("Privileges", LUID_AND_ATTRIBUTES * 1)]


class IO_COUNTERS(ctypes.Structure):
    _fields_ = [
        ("ReadOperationCount", ctypes.c_ulonglong),
        ("WriteOperationCount", ctypes.c_ulonglong),
        ("OtherOperationCount", ctypes.c_ulonglong),
        ("ReadTransferCount", ctypes.c_ulonglong),
        ("WriteTransferCount", ctypes.c_ulonglong),
        ("OtherTransferCount", ctypes.c_ulonglong),
    ]


class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("PerProcessUserTimeLimit", ctypes.c_longlong),
        ("PerJobUserTimeLimit", ctypes.c_longlong),
        ("LimitFlags", wintypes.DWORD),
        ("MinimumWorkingSetSize", ctypes.c_size_t),
        ("MaximumWorkingSetSize", ctypes.c_size_t),
        ("ActiveProcessLimit", wintypes.DWORD),
        ("Affinity", ctypes.c_size_t),
        ("PriorityClass", wintypes.DWORD),
        ("SchedulingClass", wintypes.DWORD),
    ]


class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION),
        ("IoInfo", IO_COUNTERS),
        ("ProcessMemoryLimit", ctypes.c_size_t),
        ("JobMemoryLimit", ctypes.c_size_t),
        ("PeakProcessMemoryUsed", ctypes.c_size_t),
        ("PeakJobMemoryUsed", ctypes.c_size_t),
    ]


class AffinityManager:
    """
    Refined 9950X Dual-CCD Governor.
    Manages Core Pinning + I/O Priority + Memory Priority hints.
    """

    def __init__(self):
        self.kernel32: Optional[ctypes.WinDLL] = None
        self.ntdll: Optional[ctypes.WinDLL] = None
        self.advapi32: Optional[ctypes.WinDLL] = None
        self._debug_privilege_ready = False
        self._job_handles: dict[str, wintypes.HANDLE] = {}

        # Masks for 32 logical processors.
        self.CCD0_MASK = 0x0000FFFF  # Logical 0-15 (Gold Cores)
        self.CCD1_MASK = 0xFFFF0000  # Logical 16-31 (Efficiency Lanes)
        self.CCD0_PHYSICAL_LOGICAL_IDS = tuple(range(0, 16, 2))
        self.CCD0_PHYSICAL_MASK = self._build_mask(self.CCD0_PHYSICAL_LOGICAL_IDS)

        if os.name != "nt":
            logger.warning("Thread affinity manager initialized on non-Windows host.")
            return

        try:
            self.kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            self.ntdll = ctypes.WinDLL("ntdll", use_last_error=True)
            self.advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)

            self.kernel32.GetCurrentProcess.argtypes = []
            self.kernel32.GetCurrentProcess.restype = wintypes.HANDLE

            self.kernel32.GetCurrentThread.argtypes = []
            self.kernel32.GetCurrentThread.restype = wintypes.HANDLE

            self.kernel32.OpenThread.argtypes = [
                wintypes.DWORD,
                wintypes.BOOL,
                wintypes.DWORD,
            ]
            self.kernel32.OpenThread.restype = wintypes.HANDLE

            self.kernel32.OpenProcess.argtypes = [
                wintypes.DWORD,
                wintypes.BOOL,
                wintypes.DWORD,
            ]
            self.kernel32.OpenProcess.restype = wintypes.HANDLE

            self.kernel32.CreateJobObjectW.argtypes = [
                ctypes.c_void_p,
                ctypes.c_wchar_p,
            ]
            self.kernel32.CreateJobObjectW.restype = wintypes.HANDLE

            self.kernel32.SetInformationJobObject.argtypes = [
                wintypes.HANDLE,
                ctypes.c_int,
                ctypes.c_void_p,
                wintypes.DWORD,
            ]
            self.kernel32.SetInformationJobObject.restype = wintypes.BOOL

            self.kernel32.AssignProcessToJobObject.argtypes = [
                wintypes.HANDLE,
                wintypes.HANDLE,
            ]
            self.kernel32.AssignProcessToJobObject.restype = wintypes.BOOL

            self.kernel32.IsProcessInJob.argtypes = [
                wintypes.HANDLE,
                wintypes.HANDLE,
                ctypes.POINTER(wintypes.BOOL),
            ]
            self.kernel32.IsProcessInJob.restype = wintypes.BOOL

            self.kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
            self.kernel32.CloseHandle.restype = wintypes.BOOL

            self.kernel32.SetThreadAffinityMask.argtypes = [
                wintypes.HANDLE,
                ctypes.c_size_t,
            ]
            self.kernel32.SetThreadAffinityMask.restype = ctypes.c_size_t

            self.kernel32.SetThreadPriority.argtypes = [
                wintypes.HANDLE,
                ctypes.c_int,
            ]
            self.kernel32.SetThreadPriority.restype = wintypes.BOOL

            self.kernel32.SetProcessAffinityMask.argtypes = [
                wintypes.HANDLE,
                ctypes.c_size_t,
            ]
            self.kernel32.SetProcessAffinityMask.restype = wintypes.BOOL

            self.kernel32.SetPriorityClass.argtypes = [
                wintypes.HANDLE,
                wintypes.DWORD,
            ]
            self.kernel32.SetPriorityClass.restype = wintypes.BOOL

            self.ntdll.NtSetInformationProcess.argtypes = [
                wintypes.HANDLE,
                ctypes.c_ulong,
                ctypes.c_void_p,
                ctypes.c_ulong,
            ]
            self.ntdll.NtSetInformationProcess.restype = ctypes.c_long

            self.advapi32.OpenProcessToken.argtypes = [
                wintypes.HANDLE,
                wintypes.DWORD,
                ctypes.POINTER(wintypes.HANDLE),
            ]
            self.advapi32.OpenProcessToken.restype = wintypes.BOOL

            self.advapi32.LookupPrivilegeValueW.argtypes = [
                ctypes.c_wchar_p,
                ctypes.c_wchar_p,
                ctypes.POINTER(LUID),
            ]
            self.advapi32.LookupPrivilegeValueW.restype = wintypes.BOOL

            self.advapi32.AdjustTokenPrivileges.argtypes = [
                wintypes.HANDLE,
                wintypes.BOOL,
                ctypes.POINTER(TOKEN_PRIVILEGES),
                wintypes.DWORD,
                ctypes.c_void_p,
                ctypes.c_void_p,
            ]
            self.advapi32.AdjustTokenPrivileges.restype = wintypes.BOOL

        except Exception as exc:
            logger.error("Affinity bridge initialization failed: %s", exc)
            self.kernel32 = None
            self.ntdll = None
            self.advapi32 = None

    @staticmethod
    def _build_mask(logical_processors: Sequence[int]) -> int:
        mask = 0
        for processor in logical_processors:
            proc = int(processor)
            if proc >= 0:
                mask |= 1 << proc
        return mask

    @staticmethod
    def _logical_ids_from_mask(mask: int) -> tuple[int, ...]:
        logical_ids = []
        bit_index = 0
        raw_mask = int(mask)
        while raw_mask > 0:
            if raw_mask & 1:
                logical_ids.append(bit_index)
            raw_mask >>= 1
            bit_index += 1
        return tuple(logical_ids)

    @staticmethod
    def _matches_process_pattern(process: "psutil.Process", pattern: str) -> bool:
        needle = str(pattern or "").strip().lower()
        if not needle:
            return False

        try:
            info = process.info if hasattr(process, "info") else {}
        except Exception:
            info = {}

        candidates = [
            str(info.get("name") or ""),
            str(info.get("exe") or ""),
            " ".join(info.get("cmdline") or []),
        ]
        return any(needle in candidate.lower() for candidate in candidates if candidate)

    def _open_process_handle(self, pid: int, access_mask: Optional[int] = None):
        if self.kernel32 is None:
            return None

        try:
            return self.kernel32.OpenProcess(
                int(
                    access_mask
                    if access_mask is not None
                    else (PROCESS_SET_INFORMATION | PROCESS_QUERY_INFORMATION | PROCESS_QUERY_LIMITED_INFORMATION)
                ),
                False,
                int(pid),
            )
        except Exception:
            return None

    def _collect_process_targets(self, *patterns: str) -> list["psutil.Process"]:
        targets: dict[int, "psutil.Process"] = {}
        for pattern in patterns:
            needle = str(pattern or "").strip().lower()
            if not needle:
                continue
            for process in self._collect_process_family(needle):
                pid = int(getattr(process, "pid", 0) or 0)
                if pid > 0:
                    targets[pid] = process
        return list(targets.values())

    def _enable_privilege(self, privilege_name: str) -> bool:
        if self.kernel32 is None or self.advapi32 is None:
            return False

        token = wintypes.HANDLE()
        access = TOKEN_ADJUST_PRIVILEGES | TOKEN_QUERY
        if not self.advapi32.OpenProcessToken(self.kernel32.GetCurrentProcess(), access, ctypes.byref(token)):
            logger.debug("Privilege enable failed (%s): OpenProcessToken error %s", privilege_name, ctypes.get_last_error())
            return False

        try:
            luid = LUID()
            if not self.advapi32.LookupPrivilegeValueW(None, str(privilege_name), ctypes.byref(luid)):
                logger.debug("Privilege enable failed (%s): LookupPrivilegeValueW error %s", privilege_name, ctypes.get_last_error())
                return False

            token_privileges = TOKEN_PRIVILEGES()
            token_privileges.PrivilegeCount = 1
            token_privileges.Privileges[0].Luid = luid
            token_privileges.Privileges[0].Attributes = SE_PRIVILEGE_ENABLED

            ctypes.set_last_error(0)
            if not self.advapi32.AdjustTokenPrivileges(
                token,
                False,
                ctypes.byref(token_privileges),
                0,
                None,
                None,
            ):
                logger.debug("Privilege enable failed (%s): AdjustTokenPrivileges error %s", privilege_name, ctypes.get_last_error())
                return False

            last_error = int(ctypes.get_last_error())
            if last_error == ERROR_NOT_ALL_ASSIGNED:
                logger.debug("Privilege enable incomplete (%s): privilege not assigned.", privilege_name)
                return False

            return True
        finally:
            try:
                self.kernel32.CloseHandle(token)
            except Exception:
                pass

    def _set_affinity_on_handle(self, thread_handle, mask: int, lane_name: str) -> bool:
        if self.kernel32 is None:
            logger.warning("Thread affinity skipped (%s): kernel32 unavailable.", lane_name)
            return False

        try:
            prev_mask = int(self.kernel32.SetThreadAffinityMask(thread_handle, ctypes.c_size_t(mask)))
            if prev_mask == 0:
                logger.error(
                    "Thread Affinity Fault (%s): Win32 error %s",
                    lane_name,
                    ctypes.get_last_error(),
                )
                return False
            return True
        except Exception as exc:
            logger.error("Thread Affinity Fault (%s): %s", lane_name, exc)
            return False

    def _set_process_affinity_on_handle(self, process_handle, mask: int, lane_name: str) -> bool:
        if self.kernel32 is None:
            return False

        try:
            ok = bool(self.kernel32.SetProcessAffinityMask(process_handle, ctypes.c_size_t(mask)))
            if not ok:
                logger.debug(
                    "Process Affinity Fault (%s): Win32 error %s",
                    lane_name,
                    ctypes.get_last_error(),
                )
            return ok
        except Exception as exc:
            logger.debug("Process Affinity Fault (%s): %s", lane_name, exc)
            return False

    def _set_process_priority_class(self, process_handle, priority_class: int, label: str) -> bool:
        if self.kernel32 is None:
            return False

        try:
            ok = bool(self.kernel32.SetPriorityClass(process_handle, int(priority_class)))
            if not ok:
                logger.debug(
                    "Process Priority Fault (%s): Win32 error %s",
                    label,
                    ctypes.get_last_error(),
                )
            return ok
        except Exception as exc:
            logger.debug("Process Priority Fault (%s): %s", label, exc)
            return False

    def _set_process_io_priority(self, process_handle, priority_hint: int, label: str) -> bool:
        if self.ntdll is None:
            return False

        try:
            value = ctypes.c_ulong(int(priority_hint))
            status = int(
                self.ntdll.NtSetInformationProcess(
                    process_handle,
                    PROCESS_INFORMATION_CLASS_IO_PRIORITY,
                    ctypes.byref(value),
                    ctypes.sizeof(value),
                )
            )
            if status != 0:
                logger.debug("Process IO Priority Fault (%s): NTSTATUS 0x%08X", label, status & 0xFFFFFFFF)
                return False
            return True
        except Exception as exc:
            logger.debug("Process IO Priority Fault (%s): %s", label, exc)
            return False

    def _ensure_job_object(self, job_key: str):
        if self.kernel32 is None:
            return None

        handle = self._job_handles.get(job_key)
        if handle:
            return handle

        handle = self.kernel32.CreateJobObjectW(None, None)
        if not handle:
            logger.debug("Job object create failed (%s): Win32 error %s", job_key, ctypes.get_last_error())
            return None

        limits = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
        limits.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_AFFINITY | JOB_OBJECT_LIMIT_PRIORITY_CLASS
        limits.BasicLimitInformation.Affinity = ctypes.c_size_t(self.CCD1_MASK).value
        limits.BasicLimitInformation.PriorityClass = IDLE_PRIORITY_CLASS

        ok = bool(
            self.kernel32.SetInformationJobObject(
                handle,
                JobObjectExtendedLimitInformation,
                ctypes.byref(limits),
                ctypes.sizeof(limits),
            )
        )
        if not ok:
            logger.debug("Job object configure failed (%s): Win32 error %s", job_key, ctypes.get_last_error())
            try:
                self.kernel32.CloseHandle(handle)
            except Exception:
                pass
            return None

        self._job_handles[job_key] = handle
        return handle

    def _process_in_job(self, process_handle, job_handle) -> Optional[bool]:
        if self.kernel32 is None or not process_handle or not job_handle:
            return None

        in_job = wintypes.BOOL()
        ok = bool(self.kernel32.IsProcessInJob(process_handle, job_handle, ctypes.byref(in_job)))
        if not ok:
            return None
        return bool(in_job.value)

    def _set_thread_affinity(self, mask: int, lane_name: str) -> bool:
        if self.kernel32 is None:
            logger.warning("Thread affinity skipped (%s): kernel32 unavailable.", lane_name)
            return False

        try:
            thread = self.kernel32.GetCurrentThread()
            return self._set_affinity_on_handle(thread, mask, lane_name)
        except Exception as exc:
            logger.error("Thread Affinity Fault (%s): %s", lane_name, exc)
            return False

    def _set_priority_on_handle(
        self,
        thread_handle,
        priority: int,
        label: str,
        ignore_errors: tuple[int, ...] = (),
    ) -> bool:
        if self.kernel32 is None:
            return False

        try:
            ok = bool(self.kernel32.SetThreadPriority(thread_handle, int(priority)))
            if not ok:
                last_error = int(ctypes.get_last_error())
                if last_error in ignore_errors:
                    logger.debug("Thread Priority non-fatal (%s): Win32 error %s", label, last_error)
                    return True
                if last_error == 87:
                    logger.debug("Thread Priority unsupported (%s): Win32 error %s", label, last_error)
                    return False
                logger.error(
                    "Thread Priority Fault (%s): Win32 error %s",
                    label,
                    last_error,
                )
            return ok
        except Exception as exc:
            logger.error("Thread Priority Fault (%s): %s", label, exc)
            return False

    def _set_thread_priority(
        self,
        priority: int,
        label: str,
        ignore_errors: tuple[int, ...] = (),
    ) -> bool:
        if self.kernel32 is None:
            return False

        try:
            thread = self.kernel32.GetCurrentThread()
            return self._set_priority_on_handle(thread, priority, label, ignore_errors=ignore_errors)
        except Exception as exc:
            logger.error("Thread Priority Fault (%s): %s", label, exc)
            return False

    def _collect_process_family(self, pattern: str) -> list["psutil.Process"]:
        if psutil is None:
            return []

        roots: dict[int, "psutil.Process"] = {}
        family: dict[int, "psutil.Process"] = {}

        for process in psutil.process_iter(["pid", "name", "exe", "cmdline"]):
            try:
                if not self._matches_process_pattern(process, pattern):
                    continue
            except Exception:
                continue

            root = process
            try:
                while True:
                    parent = root.parent()
                    if parent is None or not self._matches_process_pattern(parent, pattern):
                        break
                    root = parent
            except Exception:
                pass

            roots[int(root.pid)] = root

        for root in roots.values():
            family[int(root.pid)] = root
            try:
                for child in root.children(recursive=True):
                    family[int(child.pid)] = child
            except Exception:
                continue

        return list(family.values())

    def enforce_thread_realtime(self) -> bool:
        """
        High-Performance Gold Core Lane.
        Routes realtime workloads to physical CCD0 cores only to avoid SMT jitter.
        """
        return self.enforce_physical_gold_lane()

    def enforce_physical_gold_lane(self) -> bool:
        """Pin to CCD0 physical cores only: 0,2,4,6,8,10,12,14."""
        affinity_ok = self._set_thread_affinity(
            self.CCD0_PHYSICAL_MASK,
            "CCD0 Physical Lane (0,2,4,6,8,10,12,14)",
        )

        # If thread was previously demoted to background mode, clear it first.
        self._set_thread_priority(
            THREAD_MODE_BACKGROUND_END,
            "THREAD_MODE_BACKGROUND_END",
            ignore_errors=(401,),
        )
        priority_ok = self._set_thread_priority(THREAD_PRIORITY_HIGHEST, "THREAD_PRIORITY_HIGHEST")

        if affinity_ok and priority_ok:
            logger.info("9950X: Thread promoted to CCD0 physical Real-Time Lane.")
            return True

        return False

    def enforce_thread_background(self) -> bool:
        """Low-Impact Efficiency Lane."""
        affinity_ok = self._set_thread_affinity(self.CCD1_MASK, "CCD1 (Background Lane)")
        priority_ok = self._set_thread_priority(
            THREAD_MODE_BACKGROUND_BEGIN,
            "THREAD_MODE_BACKGROUND_BEGIN",
        )

        if affinity_ok and priority_ok:
            logger.info("9950X: Thread restricted to CCD1 Background Lane.")
            return True

        return False

    def pin_current_thread_to_ccd1_background(self) -> bool:
        """Phase 7 compatibility helper for CCD1-bound background services."""
        return self.enforce_thread_background()

    def pin_process_to_ccd1(self, pid: Optional[int] = None) -> bool:
        """Best-effort process pinning to logical cores 16-31 using psutil with Win32 fallback."""
        target_pid = int(pid if pid is not None else os.getpid())
        lane_name = "CCD1 Process Lane (16-31)"
        logical_ids = list(range(16, 32))

        if psutil is not None:
            try:
                process = psutil.Process(target_pid)
                process.cpu_affinity(logical_ids)
                return self.verify_ccd1_process_affinity(target_pid)
            except Exception as exc:
                logger.debug("psutil process affinity fault (%s): %s", lane_name, exc)

        process_handle = self._open_process_handle(target_pid)
        if process_handle is None:
            logger.warning("Process affinity skipped (%s): handle unavailable.", lane_name)
            return False

        try:
            return self._set_process_affinity_on_handle(process_handle, self.CCD1_MASK, lane_name)
        finally:
            try:
                self.kernel32.CloseHandle(process_handle)
            except Exception:
                pass

    def pin_process_to_mask(self, pid: int, mask: int, lane_name: str) -> bool:
        """Strict Win32 affinity pinning using SetProcessAffinityMask."""
        process_handle = self._open_process_handle(int(pid))
        if process_handle is None:
            logger.warning("Process affinity skipped (%s): handle unavailable.", lane_name)
            return False

        try:
            return self._set_process_affinity_on_handle(process_handle, int(mask), lane_name)
        finally:
            try:
                self.kernel32.CloseHandle(process_handle)
            except Exception:
                pass

    def restrict_worker_pool_process(self, pid: int) -> bool:
        """
        Hard-pin persistent DAG workers to CCD1 using Win32 affinity only.
        CCD0 stays reserved for WDDM, context hooks, and realtime Elysium threads.
        """
        target_pid = int(pid)
        label = f"worker_pool:{target_pid}"
        process_handle = self._open_process_handle(target_pid)
        if process_handle is None:
            logger.warning("Process affinity skipped (%s): handle unavailable.", label)
            return False

        try:
            affinity_ok = self._set_process_affinity_on_handle(process_handle, self.CCD1_MASK, f"{label}:affinity")
            if not affinity_ok:
                return False
            self._set_process_priority_class(process_handle, IDLE_PRIORITY_CLASS, f"{label}:priority")
            self._set_process_io_priority(process_handle, IO_PRIORITY_HINT_VERY_LOW, f"{label}:io")
        finally:
            try:
                self.kernel32.CloseHandle(process_handle)
            except Exception:
                pass

        logger.info("9950X: Worker pool pid=%s hard-locked to CCD1.", target_pid)
        return True

    def pin_process_to_ccd0_realtime(self, pid: Optional[int] = None) -> bool:
        """Reserve CCD0 physical cores for latency-sensitive realtime workloads."""
        target_pid = int(pid if pid is not None else os.getpid())
        return self.pin_process_to_mask(
            target_pid,
            self.CCD0_PHYSICAL_MASK,
            f"CCD0 Realtime Process Lane ({target_pid})",
        )

    def verify_ccd1_process_affinity(self, pid: Optional[int] = None) -> bool:
        """Return True when the process is restricted to logical cores on CCD1 only."""
        if psutil is None:
            return False

        target_pid = int(pid if pid is not None else os.getpid())
        try:
            process = psutil.Process(target_pid)
            current = tuple(sorted(int(core) for core in process.cpu_affinity()))
        except Exception as exc:
            logger.debug("Process affinity verification fault for pid=%s: %s", target_pid, exc)
            return False

        allowed = set(range(16, 32))
        current_set = set(current)
        return bool(current_set) and current_set.issubset(allowed)

    def enforce_process_governor(self, pattern: str) -> bool:
        if self.kernel32 is None or psutil is None:
            logger.warning("Process governor skipped for '%s': unavailable runtime bridge.", pattern)
            return False

        if not self._debug_privilege_ready:
            self._debug_privilege_ready = bool(self._enable_privilege("SeDebugPrivilege"))

        targets = self._collect_process_family(pattern)
        if not targets:
            logger.debug("Process governor '%s': no matching processes found.", pattern)
            return False

        logical_ids = self._logical_ids_from_mask(self.CCD1_MASK)
        governed = 0
        affinity_updates = 0
        priority_updates = 0
        io_updates = 0

        for process in targets:
            pid = int(getattr(process, "pid", 0) or 0)
            if pid <= 0:
                continue

            label = f"governor:{pattern}:{pid}"
            handle = self._open_process_handle(pid)
            if not handle:
                logger.debug("Process governor open failed for pid=%s error=%s", pid, ctypes.get_last_error())

            try:
                governed += 1

                try:
                    process.cpu_affinity(list(logical_ids))
                    affinity_updates += 1
                except Exception as exc:
                    logger.debug("Process governor cpu_affinity fallback skipped for pid=%s: %s", pid, exc)

                try:
                    process.nice(IDLE_PRIORITY_CLASS)
                    priority_updates += 1
                except Exception as exc:
                    logger.debug("Process governor nice fallback skipped for pid=%s: %s", pid, exc)

                try:
                    process.ionice(getattr(psutil, "IOPRIO_VERYLOW", IO_PRIORITY_HINT_VERY_LOW))
                    io_updates += 1
                except Exception as exc:
                    logger.debug("Process governor ionice fallback skipped for pid=%s: %s", pid, exc)

                if handle:
                    if self._set_process_affinity_on_handle(handle, self.CCD1_MASK, label):
                        affinity_updates += 1
                    if self._set_process_priority_class(handle, IDLE_PRIORITY_CLASS, label):
                        priority_updates += 1
                    if self._set_process_io_priority(handle, IO_PRIORITY_HINT_VERY_LOW, label):
                        io_updates += 1
            finally:
                if handle:
                    try:
                        self.kernel32.CloseHandle(handle)
                    except Exception:
                        pass

        if governed:
            log_fn = logger.info if (affinity_updates > 0 or priority_updates > 0 or io_updates > 0) else logger.debug
            log_fn(
                "Process governor '%s': %s process(es), %s affinity locks, %s idle-class demotions, %s very-low IO throttles.",
                pattern,
                governed,
                affinity_updates,
                priority_updates,
                io_updates,
            )
            return affinity_updates > 0 or priority_updates > 0 or io_updates > 0

        logger.debug("Process governor '%s': no governable processes found.", pattern)
        return False

    def HardLockProcessTree(self, pattern: str) -> bool:
        if self.kernel32 is None or psutil is None:
            logger.warning("Process hard-lock skipped for '%s': unavailable runtime bridge.", pattern)
            return False

        if not self._debug_privilege_ready:
            self._debug_privilege_ready = bool(self._enable_privilege("SeDebugPrivilege"))
        self._enable_privilege("SeIncreaseQuotaPrivilege")

        normalized = str(pattern or "").strip().lower()
        if not normalized:
            return False

        job_key = f"swarm_lock:{normalized}"
        job_handle = self._ensure_job_object(job_key)
        if not job_handle:
            return False

        targets = self._collect_process_targets(normalized, "llama")
        if not targets:
            logger.debug("Process hard-lock '%s': no matching processes found.", pattern)
            return False

        access_mask = (
            PROCESS_SET_QUOTA
            | PROCESS_TERMINATE
            | PROCESS_SET_INFORMATION
            | PROCESS_QUERY_INFORMATION
            | PROCESS_QUERY_LIMITED_INFORMATION
        )
        trapped = 0
        already_locked = 0
        scanned = 0

        for process in targets:
            pid = int(getattr(process, "pid", 0) or 0)
            if pid <= 0:
                continue

            handle = self._open_process_handle(pid, access_mask=access_mask)
            if not handle:
                logger.debug("Process hard-lock open failed for pid=%s error=%s", pid, ctypes.get_last_error())
                continue

            try:
                scanned += 1
                in_job = self._process_in_job(handle, job_handle)
                if in_job:
                    already_locked += 1
                    continue

                if bool(self.kernel32.AssignProcessToJobObject(job_handle, handle)):
                    trapped += 1
                else:
                    logger.debug(
                        "Process hard-lock assign failed for pid=%s error=%s",
                        pid,
                        ctypes.get_last_error(),
                    )
            finally:
                try:
                    self.kernel32.CloseHandle(handle)
                except Exception:
                    pass

        if scanned:
            log_fn = logger.info if (trapped > 0 or already_locked > 0) else logger.debug
            log_fn(
                "Process hard-lock '%s': %s process(es) scanned, %s trapped, %s already locked.",
                pattern,
                scanned,
                trapped,
                already_locked,
            )
            return trapped > 0 or already_locked > 0

        logger.debug("Process hard-lock '%s': no assignable processes found.", pattern)
        return False

    def enforce_swarm_affinity(self, pattern: str, mask: int) -> bool:
        if self.kernel32 is None or psutil is None:
            logger.warning("Swarm affinity sweep skipped for '%s': unavailable runtime bridge.", pattern)
            return False

        logical_ids = self._logical_ids_from_mask(mask)
        if not logical_ids:
            logger.warning("Swarm affinity sweep skipped for '%s': empty mask %s.", pattern, mask)
            return False

        matched_processes = 0
        pinned_threads = 0
        promoted_threads = 0

        access_mask = THREAD_SET_INFORMATION | THREAD_QUERY_INFORMATION | THREAD_SET_LIMITED_INFORMATION
        process_iter = psutil.process_iter(["pid", "name", "exe", "cmdline"])

        for process in process_iter:
            try:
                if not self._matches_process_pattern(process, pattern):
                    continue
            except Exception:
                continue

            matched_processes += 1

            try:
                process.cpu_affinity(list(logical_ids))
            except Exception as exc:
                logger.debug("Process affinity sweep skipped for pid=%s: %s", getattr(process, "pid", "?"), exc)

            try:
                threads = list(process.threads())
            except Exception as exc:
                logger.debug("Process thread enumeration failed for pid=%s: %s", getattr(process, "pid", "?"), exc)
                continue

            for thread_info in threads:
                thread_id = int(getattr(thread_info, "id", 0) or 0)
                if thread_id <= 0:
                    continue

                handle = self.kernel32.OpenThread(access_mask, False, thread_id)
                if not handle:
                    logger.debug(
                        "OpenThread failed for pid=%s tid=%s error=%s",
                        getattr(process, "pid", "?"),
                        thread_id,
                        ctypes.get_last_error(),
                    )
                    continue

                try:
                    if self._set_affinity_on_handle(handle, mask, f"swarm:{pattern}:{thread_id}"):
                        pinned_threads += 1
                    if self._set_priority_on_handle(
                        handle,
                        THREAD_MODE_BACKGROUND_BEGIN,
                        f"swarm_bg:{pattern}:{thread_id}",
                        ignore_errors=(401,),
                    ):
                        promoted_threads += 1
                finally:
                    try:
                        self.kernel32.CloseHandle(handle)
                    except Exception:
                        pass

        if matched_processes:
            logger.info(
                "Swarm affinity sweep '%s': %s process(es), %s thread affinity updates, %s background demotions.",
                pattern,
                matched_processes,
                pinned_threads,
                promoted_threads,
            )
            return pinned_threads > 0 or promoted_threads > 0

        logger.debug("Swarm affinity sweep '%s': no matching processes found.", pattern)
        return False

    def enforce_realtime_lane(self) -> bool:
        """Backward-compatible alias for realtime lane calls."""
        return self.enforce_thread_realtime()

    def enforce_background_lane(self) -> bool:
        """Backward-compatible alias for background lane calls."""
        return self.enforce_thread_background()

    def enforce_background_for_tid(self, tid: int) -> bool:
        if self.kernel32 is None:
            return False
        handle = self.kernel32.OpenThread(
            THREAD_SET_INFORMATION | THREAD_QUERY_INFORMATION | THREAD_SET_LIMITED_INFORMATION,
            False,
            int(tid),
        )
        if not handle:
            return False
        try:
            affinity_ok = self._set_affinity_on_handle(handle, self.CCD1_MASK, f"tid_bg:{tid}")
            priority_ok = self._set_priority_on_handle(
                handle,
                THREAD_MODE_BACKGROUND_BEGIN,
                f"tid_bg:{tid}",
                ignore_errors=(401,),
            )
            return affinity_ok and priority_ok
        finally:
            try:
                self.kernel32.CloseHandle(handle)
            except Exception:
                pass

    def clear_background_for_tid(self, tid: int) -> bool:
        if self.kernel32 is None:
            return False
        handle = self.kernel32.OpenThread(
            THREAD_SET_INFORMATION | THREAD_QUERY_INFORMATION | THREAD_SET_LIMITED_INFORMATION,
            False,
            int(tid),
        )
        if not handle:
            return False
        try:
            return self._set_priority_on_handle(
                handle,
                THREAD_MODE_BACKGROUND_END,
                f"tid_clear_bg:{tid}",
                ignore_errors=(401,),
            )
        finally:
            try:
                self.kernel32.CloseHandle(handle)
            except Exception:
                pass

    def enforce_realtime_for_tid(self, tid: int) -> bool:
        if self.kernel32 is None:
            return False
        handle = self.kernel32.OpenThread(
            THREAD_SET_INFORMATION | THREAD_QUERY_INFORMATION | THREAD_SET_LIMITED_INFORMATION,
            False,
            int(tid),
        )
        if not handle:
            return False
        try:
            self._set_priority_on_handle(
                handle,
                THREAD_MODE_BACKGROUND_END,
                f"tid_rt_end:{tid}",
                ignore_errors=(401,),
            )
            affinity_ok = self._set_affinity_on_handle(handle, self.CCD0_PHYSICAL_MASK, f"tid_rt:{tid}")
            priority_ok = self._set_priority_on_handle(handle, THREAD_PRIORITY_HIGHEST, f"tid_rt:{tid}")
            return affinity_ok and priority_ok
        finally:
            try:
                self.kernel32.CloseHandle(handle)
            except Exception:
                pass


affinity = AffinityManager()

__all__ = [
    "AffinityManager",
    "affinity",
    "THREAD_MODE_BACKGROUND_BEGIN",
    "THREAD_MODE_BACKGROUND_END",
    "THREAD_PRIORITY_HIGHEST",
    "IDLE_PRIORITY_CLASS",
]

