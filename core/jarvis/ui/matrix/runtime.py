from __future__ import annotations

import json
import logging
import os
import signal
import threading
import time
from dataclasses import dataclass, field
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import urlparse

from core.jarvis.orchestration.anticipatory_engine import get_shared_anticipatory_engine
from core.jarvis.orchestration.worker_pool import get_shared_worker_pool
from core.jarvis.orchestrator.command_orchestrator import command_orchestrator
from core.jarvis.ui.matrix.umb_websocket_bridge import BridgeConfig, MatrixUmbWebSocketBridge
from core.jarvis.umb.umb_daemon import ensure_lore_services_started, umb

logger = logging.getLogger("Jarvis_MatrixRuntime")

DEFAULT_FRONTEND_DIST = Path(__file__).resolve().parent / "frontend" / "dist"
DEFAULT_RUNTIME_STATE = Path("C:/Jarvis/run/matrix-runtime.json")
DEFAULT_WORKSPACE_ROOT = "C:/Jarvis"


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None:
        return int(default)
    try:
        return int(raw)
    except Exception:
        return int(default)


@dataclass(frozen=True)
class MatrixRuntimeConfig:
    workspace_root: str = DEFAULT_WORKSPACE_ROOT
    frontend_dist: str = str(DEFAULT_FRONTEND_DIST)
    http_host: str = "127.0.0.1"
    http_port: int = 8000
    ws_host: str = "127.0.0.1"
    ws_port: int = 8765
    state_path: str = str(DEFAULT_RUNTIME_STATE)
    state_poll_interval_s: float = 1.0


def load_runtime_config() -> MatrixRuntimeConfig:
    return MatrixRuntimeConfig(
        workspace_root=str(os.environ.get("JARVIS_WORKSPACE_ROOT") or DEFAULT_WORKSPACE_ROOT),
        frontend_dist=str(os.environ.get("JARVIS_MATRIX_FRONTEND_DIST") or DEFAULT_FRONTEND_DIST),
        http_host=str(os.environ.get("JARVIS_MATRIX_HTTP_HOST") or "127.0.0.1"),
        http_port=_env_int("JARVIS_MATRIX_HTTP_PORT", 8000),
        ws_host=str(os.environ.get("JARVIS_MATRIX_WS_HOST") or "127.0.0.1"),
        ws_port=_env_int("JARVIS_MATRIX_WS_PORT", 8765),
        state_path=str(os.environ.get("JARVIS_MATRIX_STATE_PATH") or DEFAULT_RUNTIME_STATE),
        state_poll_interval_s=max(0.25, float(os.environ.get("JARVIS_MATRIX_STATE_POLL_S") or 1.0)),
    )


def _make_handler(runtime: "MatrixRuntime"):
    class MatrixRuntimeHandler(SimpleHTTPRequestHandler):
        def __init__(self, *args, **kwargs) -> None:
            super().__init__(*args, directory=runtime.frontend_dist.as_posix(), **kwargs)

        def log_message(self, format: str, *args) -> None:  # pragma: no cover
            logger.debug("Matrix HTTP: " + format, *args)

        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            if parsed.path == "/__health__":
                self._write_json(runtime.status_snapshot())
                return
            if self._should_serve_index(parsed.path):
                original_path = self.path
                self.path = "/index.html"
                try:
                    super().do_GET()
                finally:
                    self.path = original_path
                return
            super().do_GET()

        def do_POST(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            if parsed.path != "/__shutdown__":
                self.send_error(HTTPStatus.NOT_FOUND, "Unknown control route.")
                return
            self._write_json({"accepted": True, "timestamp": time.time()})
            threading.Thread(target=runtime.request_shutdown, daemon=True, name="MatrixRuntime_Shutdown").start()

        def _write_json(self, payload: dict[str, Any], status: HTTPStatus = HTTPStatus.OK) -> None:
            encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
            self.send_response(int(status))
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(encoded)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(encoded)

        def _should_serve_index(self, route_path: str) -> bool:
            if route_path in {"", "/"}:
                return False
            relative = route_path.lstrip("/")
            target = runtime.frontend_dist / relative
            if target.exists():
                return False
            return "." not in PurePosixPath(route_path).name

    return MatrixRuntimeHandler


class MatrixRuntime:
    def __init__(
        self,
        config: MatrixRuntimeConfig | None = None,
        *,
        bridge: MatrixUmbWebSocketBridge | None = None,
        engine: Any | None = None,
        worker_pool: Any | None = None,
        command_plane: Any = command_orchestrator,
        lore_startup: Any = ensure_lore_services_started,
        lore_shutdown: Any = getattr(umb, "shutdown_lore_services", None),
    ) -> None:
        self.config = config or load_runtime_config()
        self.frontend_dist = Path(self.config.frontend_dist).expanduser().resolve()
        self.state_path = Path(self.config.state_path).expanduser()
        self.worker_pool = worker_pool or get_shared_worker_pool()
        self.engine = engine or get_shared_anticipatory_engine(workspace_root=self.config.workspace_root, auto_start=False)
        self.command_plane = command_plane
        self.lore_startup = lore_startup
        self.lore_shutdown = lore_shutdown
        self.bridge = bridge or MatrixUmbWebSocketBridge(
            config=BridgeConfig(host=self.config.ws_host, port=int(self.config.ws_port))
        )
        self._lock = threading.RLock()
        self._running = False
        self._stop_requested = threading.Event()
        self._http_server: ThreadingHTTPServer | None = None
        self._http_thread: threading.Thread | None = None
        self._state_thread: threading.Thread | None = None
        self._command_started_here = False
        self._lore_started_here = False

    def start(self) -> None:
        with self._lock:
            if self._running:
                return
            if not self.frontend_dist.exists():
                raise FileNotFoundError(f"Matrix frontend dist not found: {self.frontend_dist}")
            self._stop_requested.clear()
            self._command_started_here = False
            self._lore_started_here = False

        command_was_active = bool(getattr(self.command_plane, "_active", False))
        try:
            self.lore_startup(workspace_root=self.config.workspace_root)
            self._lore_started_here = True
            if not command_was_active:
                self.command_plane.start()
                self._command_started_here = True
            self.engine.start()
            self.bridge.start()
            self._start_http_server()
            self._start_state_writer()
        except Exception:
            self.stop()
            raise

        with self._lock:
            self._running = True
        self._write_state_snapshot()
        logger.info(
            "Matrix runtime online at %s (ws=%s, workspace=%s)",
            self.http_url(),
            self.ws_url(),
            self.config.workspace_root,
        )

    def request_shutdown(self) -> None:
        self._stop_requested.set()

    def wait(self) -> None:
        self._stop_requested.wait()

    def stop(self) -> None:
        with self._lock:
            http_server = self._http_server
            http_thread = self._http_thread
            state_thread = self._state_thread
            self._http_server = None
            self._http_thread = None
            self._state_thread = None
            self._running = False
            self._stop_requested.set()

        if http_server is not None:
            try:
                http_server.shutdown()
            except Exception:
                logger.debug("Matrix runtime HTTP shutdown fault.", exc_info=True)
            try:
                http_server.server_close()
            except Exception:
                logger.debug("Matrix runtime HTTP close fault.", exc_info=True)
        for thread in (http_thread, state_thread):
            if thread is not None and thread.is_alive():
                thread.join(timeout=5.0)

        try:
            self.bridge.stop()
        except Exception:
            logger.debug("Matrix runtime bridge shutdown fault.", exc_info=True)
        try:
            self.engine.stop()
        except Exception:
            logger.debug("Matrix runtime anticipatory shutdown fault.", exc_info=True)
        try:
            self.worker_pool.stop(timeout_s=5.0)
        except Exception:
            logger.debug("Matrix runtime worker pool shutdown fault.", exc_info=True)
        if self._command_started_here and bool(getattr(self.command_plane, "_active", False)):
            try:
                self.command_plane.stop()
            except Exception:
                logger.debug("Matrix runtime command plane shutdown fault.", exc_info=True)
        if self._lore_started_here and callable(self.lore_shutdown):
            try:
                self.lore_shutdown()
            except Exception:
                logger.debug("Matrix runtime lore shutdown fault.", exc_info=True)
        self._remove_state_snapshot()
        self._command_started_here = False
        self._lore_started_here = False

    def http_url(self) -> str:
        port = int(self.config.http_port)
        with self._lock:
            if self._http_server is not None:
                port = int(self._http_server.server_address[1])
        return f"http://{self.config.http_host}:{port}"

    def ws_url(self) -> str:
        bridge_url = getattr(self.bridge, "bridge_url", None)
        if callable(bridge_url):
            return str(bridge_url())
        config = getattr(self.bridge, "config", None)
        if config is not None and hasattr(config, "ws_url"):
            return str(config.ws_url)
        return f"ws://{self.config.ws_host}:{self.config.ws_port}"

    def status_snapshot(self) -> dict[str, Any]:
        describe_workers = getattr(self.worker_pool, "describe_workers", None)
        workers = list(describe_workers()) if callable(describe_workers) else []
        return {
            "status": "online" if self._running and not self._stop_requested.is_set() else "stopping",
            "runtime_pid": int(os.getpid()),
            "http_url": self.http_url(),
            "ws_url": self.ws_url(),
            "workspace_root": str(self.config.workspace_root),
            "frontend_dist": self.frontend_dist.as_posix(),
            "command_orchestrator_active": bool(getattr(self.command_plane, "_active", False)),
            "anticipatory_engine_active": bool(getattr(self.engine, "_active", False)),
            "worker_pool_started": bool(getattr(self.worker_pool, "_started", False)),
            "worker_pool": {"workers": workers},
            "timestamp": time.time(),
        }

    def _start_http_server(self) -> None:
        handler = _make_handler(self)
        server = ThreadingHTTPServer((self.config.http_host, int(self.config.http_port)), handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True, name="MatrixRuntime_HTTP")
        thread.start()
        with self._lock:
            self._http_server = server
            self._http_thread = thread

    def _start_state_writer(self) -> None:
        thread = threading.Thread(target=self._state_writer_loop, daemon=True, name="MatrixRuntime_State")
        thread.start()
        with self._lock:
            self._state_thread = thread

    def _state_writer_loop(self) -> None:
        while not self._stop_requested.wait(max(0.25, float(self.config.state_poll_interval_s))):
            self._write_state_snapshot()

    def _write_state_snapshot(self) -> None:
        payload = self.status_snapshot()
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        temp_path = self.state_path.with_suffix(self.state_path.suffix + ".tmp")
        temp_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
        temp_path.replace(self.state_path)

    def _remove_state_snapshot(self) -> None:
        try:
            if self.state_path.exists():
                self.state_path.unlink()
        except Exception:
            logger.debug("Matrix runtime state cleanup fault.", exc_info=True)


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    runtime = MatrixRuntime()

    def _handle_signal(signum, _frame) -> None:
        logger.info("Matrix runtime received signal %s, shutting down.", signum)
        runtime.request_shutdown()

    for name in ("SIGINT", "SIGTERM", "SIGBREAK"):
        current = getattr(signal, name, None)
        if current is not None:
            signal.signal(current, _handle_signal)

    runtime.start()
    try:
        runtime.wait()
    finally:
        runtime.stop()
    return 0


__all__ = ["MatrixRuntime", "MatrixRuntimeConfig", "load_runtime_config", "main"]


if __name__ == "__main__":
    raise SystemExit(main())
