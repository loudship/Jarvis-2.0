from __future__ import annotations

import ctypes
import logging
import os
import threading
import time
from pathlib import Path
from typing import Any, Callable, Optional

from core.jarvis.os_bridge.affinity_manager import affinity

try:
    from watchdog.events import FileSystemEvent, FileSystemEventHandler
    from watchdog.observers import Observer
except Exception:
    FileSystemEvent = Any  # type: ignore

    class FileSystemEventHandler:  # type: ignore[override]
        pass

    class Observer:  # type: ignore[override]
        def __init__(self) -> None:
            self._alive = False

        def schedule(self, *_args, **_kwargs) -> None:
            return None

        def start(self) -> None:
            self._alive = True

        def stop(self) -> None:
            self._alive = False

        def join(self, timeout: float | None = None) -> None:
            return None

        def is_alive(self) -> bool:
            return self._alive


logger = logging.getLogger("Lore_Watcher")

GENERIC_WRITE = 0x40000000
FILE_SHARE_READ = 0x00000001
OPEN_EXISTING = 3
FILE_ATTRIBUTE_NORMAL = 0x00000080
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value


class LoreWatcher(FileSystemEventHandler):
    def __init__(
        self,
        workspace_root: str | Path,
        text_callback: Any,
        image_callback: Optional[Callable[[str], Any]] = None,
        *,
        poll_interval: float = 0.1,
        copy_timeout: float = 30.0,
        dedupe_window: float = 1.0,
    ) -> None:
        super().__init__()
        self.workspace_root = Path(workspace_root)
        self.text_callback = text_callback
        self.image_callback = image_callback
        self.poll_interval = float(poll_interval)
        self.copy_timeout = float(copy_timeout)
        self.dedupe_window = float(dedupe_window)

        self._active = False
        self._service_thread: Optional[threading.Thread] = None
        self._observer: Optional[Observer] = None
        self._recent_signatures: dict[str, tuple[tuple[int, int], float]] = {}

    def start(self) -> None:
        if self._active:
            return
        self._active = True
        self.workspace_root.mkdir(parents=True, exist_ok=True)
        self._service_thread = threading.Thread(
            target=self._run,
            daemon=True,
            name="Lore_Watcher_CCD1",
        )
        self._service_thread.start()

    def stop(self) -> None:
        self._active = False
        observer = self._observer
        if observer is not None:
            try:
                observer.stop()
            except Exception:
                pass
            try:
                observer.join(timeout=2.0)
            except Exception:
                pass
        if self._service_thread and self._service_thread.is_alive():
            self._service_thread.join(timeout=2.0)

    def is_alive(self) -> bool:
        return bool(self._service_thread and self._service_thread.is_alive())

    def on_created(self, event: FileSystemEvent) -> None:
        affinity.pin_current_thread_to_ccd1_background()
        if getattr(event, "is_directory", False):
            return
        self._handle_path(str(getattr(event, "src_path", "")), is_delete=False)

    def on_modified(self, event: FileSystemEvent) -> None:
        affinity.pin_current_thread_to_ccd1_background()
        if getattr(event, "is_directory", False):
            return
        self._handle_path(str(getattr(event, "src_path", "")), is_delete=False)

    def on_deleted(self, event: FileSystemEvent) -> None:
        affinity.pin_current_thread_to_ccd1_background()
        if getattr(event, "is_directory", False):
            return
        self._handle_path(str(getattr(event, "src_path", "")), is_delete=True)

    def _run(self) -> None:
        affinity.pin_current_thread_to_ccd1_background()
        observer = Observer()
        observer.schedule(self, path=str(self.workspace_root), recursive=False)
        observer.start()
        self._observer = observer
        logger.info("LoreWatcher online for %s", self.workspace_root)

        try:
            while self._active:
                time.sleep(0.25)
        finally:
            try:
                observer.stop()
            except Exception:
                pass
            try:
                observer.join(timeout=2.0)
            except Exception:
                pass

    def _handle_path(self, path: str, *, is_delete: bool) -> None:
        source_path = str(path or "").strip()
        if not source_path:
            return

        if is_delete:
            self._recent_signatures.pop(source_path, None)
            if self._is_supported_text_file(source_path):
                self._dispatch_delete(source_path)
            return

        if self._is_supported_text_file(source_path):
            if not self._wait_for_copy(source_path):
                return
            if self._is_duplicate(source_path):
                return
            self._dispatch_text(source_path)
            return

        if self._is_supported_image_file(source_path):
            if not self._wait_for_copy(source_path):
                return
            self._dispatch_image(source_path)

    def _wait_for_copy(self, path: str) -> bool:
        deadline = time.time() + self.copy_timeout
        last_signature: Optional[tuple[int, int]] = None
        stable_cycles = 0

        while time.time() < deadline:
            try:
                stat = os.stat(path)
            except FileNotFoundError:
                time.sleep(self.poll_interval)
                continue
            except OSError:
                time.sleep(self.poll_interval)
                continue

            signature = (int(getattr(stat, "st_size", 0)), int(getattr(stat, "st_mtime_ns", 0)))
            if signature == last_signature:
                stable_cycles += 1
            else:
                stable_cycles = 0
                last_signature = signature

            if stable_cycles >= 2 and self._can_open_for_write(path):
                return True

            time.sleep(self.poll_interval)

        return False

    def _is_supported_text_file(self, path: str) -> bool:
        return str(path or "").lower().endswith((".pdf", ".md"))

    def _is_supported_image_file(self, path: str) -> bool:
        return str(path or "").lower().endswith((".jpg", ".jpeg", ".png", ".webp"))

    def _is_duplicate(self, path: str) -> bool:
        try:
            stat = os.stat(path)
        except OSError:
            return False

        signature = (int(getattr(stat, "st_size", 0)), int(getattr(stat, "st_mtime_ns", 0)))
        now = time.time()
        previous = self._recent_signatures.get(path)
        self._recent_signatures[path] = (signature, now)
        return bool(previous and previous[0] == signature and (now - previous[1]) <= self.dedupe_window)

    def _dispatch_text(self, path: str) -> None:
        callback = self.text_callback
        if callable(callback):
            callback(path)
            return
        if hasattr(callback, "process_text_file"):
            callback.process_text_file(path)

    def _dispatch_delete(self, path: str) -> None:
        callback = self.text_callback
        if hasattr(callback, "delete_source"):
            callback.delete_source(path)

    def _dispatch_image(self, path: str) -> None:
        if callable(self.image_callback):
            self.image_callback(path)

    @staticmethod
    def _can_open_for_write(path: str) -> bool:
        if os.name != "nt":
            try:
                with open(path, "ab"):
                    return True
            except OSError:
                return False

        kernel32 = ctypes.windll.kernel32
        handle = kernel32.CreateFileW(
            str(path),
            GENERIC_WRITE,
            FILE_SHARE_READ,
            None,
            OPEN_EXISTING,
            FILE_ATTRIBUTE_NORMAL,
            None,
        )
        if handle == INVALID_HANDLE_VALUE:
            return False
        kernel32.CloseHandle(handle)
        return True


__all__ = ["LoreWatcher"]
