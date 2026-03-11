from __future__ import annotations

import ctypes
import logging
import os
import threading
import time
from ctypes import wintypes

from core.jarvis.os_bridge.contracts import ForegroundAppContext
from core.jarvis.os_bridge.foreground_classifier import ForegroundClassifier
from core.jarvis.os_bridge.win32 import kernel32 as kernel32_win32
from core.jarvis.os_bridge.win32 import user32 as user32_win32

logger = logging.getLogger("OS_ContextHook")


class GlobalContextHook:
    def __init__(self, classifier: ForegroundClassifier | None = None) -> None:
        self._classifier = classifier or ForegroundClassifier()
        self._callbacks: list = []
        self._lock = threading.RLock()
        self._thread: threading.Thread | None = None
        self._thread_id: int | None = None
        self._hook_handle = None
        self._stop_event = threading.Event()
        self._user32 = user32_win32.bind()
        self._kernel32 = kernel32_win32.bind()
        self._win_event_proc = None

    def subscribe(self, handler) -> None:
        with self._lock:
            self._callbacks.append(handler)

    def start(self) -> None:
        if os.name != "nt":
            logger.info("GlobalContextHook disabled on non-Windows host.")
            return
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop_event.clear()
            self._thread = threading.Thread(target=self._hook_thread_main, daemon=True, name="Jarvis_Context_Hook")
            self._thread.start()

    def stop(self, timeout_s: float = 2.0) -> None:
        self._stop_event.set()
        thread = None
        with self._lock:
            thread = self._thread
        if self._user32 is not None and self._thread_id is not None:
            try:
                self._user32.PostThreadMessageW(self._thread_id, user32_win32.WM_QUIT, 0, 0)
            except Exception:
                logger.debug("Context hook quit post failed.", exc_info=True)
        if thread is not None:
            thread.join(timeout=max(0.1, float(timeout_s)))

    def _hook_thread_main(self) -> None:
        if self._user32 is None or self._kernel32 is None:
            return

        self._thread_id = int(self._kernel32.GetCurrentThreadId())
        self._win_event_proc = user32_win32.WinEventProc(self._handle_win_event)
        self._hook_handle = self._user32.SetWinEventHook(
            user32_win32.EVENT_SYSTEM_FOREGROUND,
            user32_win32.EVENT_SYSTEM_FOREGROUND,
            0,
            self._win_event_proc,
            0,
            0,
            user32_win32.WINEVENT_OUTOFCONTEXT,
        )
        if not self._hook_handle:
            logger.warning("GlobalContextHook failed to install WinEvent hook.")
            return

        message = user32_win32.MSG()
        try:
            while not self._stop_event.is_set():
                result = int(self._user32.GetMessageW(ctypes.byref(message), 0, 0, 0))
                if result <= 0:
                    break
                self._user32.TranslateMessage(ctypes.byref(message))
                self._user32.DispatchMessageW(ctypes.byref(message))
        finally:
            try:
                self._user32.UnhookWinEvent(self._hook_handle)
            except Exception:
                logger.debug("GlobalContextHook unhook failed.", exc_info=True)
            self._hook_handle = None
            self._thread_id = None

    def _handle_win_event(
        self,
        _hook_handle,
        event,
        hwnd,
        _id_object,
        _id_child,
        _event_thread,
        _event_time,
    ) -> None:
        if int(event) != user32_win32.EVENT_SYSTEM_FOREGROUND or not hwnd:
            return
        context = self._capture_context(int(hwnd))
        if context is None:
            return
        classified = self._classifier.classify(context)
        with self._lock:
            callbacks = list(self._callbacks)
        for callback in callbacks:
            try:
                callback(classified)
            except Exception:
                logger.debug("Context hook callback fault.", exc_info=True)

    def _capture_context(self, hwnd: int) -> ForegroundAppContext | None:
        if self._user32 is None or self._kernel32 is None:
            return None

        pid = wintypes.DWORD(0)
        self._user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(pid))
        process_id = int(pid.value)
        if process_id <= 0:
            return None

        handle = self._kernel32.OpenProcess(
            kernel32_win32.PROCESS_QUERY_INFORMATION | kernel32_win32.PROCESS_QUERY_LIMITED_INFORMATION,
            False,
            process_id,
        )
        exe_path = ""
        if handle:
            try:
                buffer_size = wintypes.DWORD(32768)
                buffer = ctypes.create_unicode_buffer(buffer_size.value)
                if self._kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(buffer_size)):
                    exe_path = buffer.value
            finally:
                self._kernel32.CloseHandle(handle)

        title_buffer = ctypes.create_unicode_buffer(1024)
        self._user32.GetWindowTextW(wintypes.HWND(hwnd), title_buffer, len(title_buffer))
        window_title = title_buffer.value
        exe_name = os.path.basename(exe_path) if exe_path else ""
        return ForegroundAppContext(
            hwnd=int(hwnd),
            pid=process_id,
            exe_path=exe_path,
            exe_name=exe_name,
            window_title=window_title,
            profile="desktop",
            heavy_3d=False,
            detected_at=time.time(),
        )

