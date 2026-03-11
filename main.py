from __future__ import annotations

import logging
import shutil
import subprocess
import time
from importlib import import_module
from pathlib import Path
from typing import Any, Callable

logger = logging.getLogger("Jarvis_SystemInitializer")

BOOT_AGGREGATE_ID = "system_initializer"
BOOT_NODES = (
    "journal_daemon",
    "affinity_glm",
    "warm_worker_pool",
    "os_symbiosis",
    "anticipatory_engine",
    "presentation_layer",
)
BOOT_EDGES = (
    ("journal_daemon", "affinity_glm"),
    ("affinity_glm", "warm_worker_pool"),
    ("warm_worker_pool", "os_symbiosis"),
    ("os_symbiosis", "anticipatory_engine"),
    ("anticipatory_engine", "presentation_layer"),
)


class SystemInitializer:
    def __init__(
        self,
        *,
        workspace_root: str = "C:/Jarvis/workspace",
        frontend_root: str = "C:/Jarvis/core/jarvis/ui/matrix/frontend",
        bridge_port: int = 8765,
        frontend_port: int = 4173,
        umb_instance: Any | None = None,
        affinity_manager: Any | None = None,
        glm_manager: Any | None = None,
        watchdog_instance: Any | None = None,
        symbiosis_service: Any | None = None,
        worker_pool: Any | None = None,
        anticipatory_engine: Any | None = None,
        bridge_instance: Any | None = None,
        frontend_launcher: Callable[[Path, int], Any] | None = None,
    ) -> None:
        self.workspace_root = str(workspace_root)
        self.frontend_root = Path(frontend_root)
        self.bridge_port = int(bridge_port)
        self.frontend_port = int(frontend_port)
        self.umb = umb_instance
        self.affinity = affinity_manager
        self.glm = glm_manager
        self.watchdog = watchdog_instance
        self.symbiosis_service = symbiosis_service
        self.worker_pool = worker_pool
        self.anticipatory_engine = anticipatory_engine
        self.bridge = bridge_instance
        self.frontend_process = None
        self._frontend_launcher = frontend_launcher or self._launch_local_vite_frontend
        self._boot_status = {node_id: "pending" for node_id in BOOT_NODES}

    def boot(self) -> "SystemInitializer":
        self._mark_boot_state("journal_daemon", "starting")
        self._bootstrap_umb()
        self._mark_boot_state("journal_daemon", "completed")

        self._mark_boot_state("affinity_glm", "starting")
        self._bootstrap_core_runtime()
        self._mark_boot_state("affinity_glm", "completed")

        self._mark_boot_state("warm_worker_pool", "starting")
        self._bootstrap_worker_pool()
        self._mark_boot_state("warm_worker_pool", "completed")

        self._mark_boot_state("os_symbiosis", "starting")
        self._bootstrap_symbiosis()
        self._mark_boot_state("os_symbiosis", "completed")

        self._mark_boot_state("anticipatory_engine", "starting")
        self._bootstrap_anticipatory_engine()
        self._mark_boot_state("anticipatory_engine", "completed")

        self._mark_boot_state("presentation_layer", "starting")
        self._bootstrap_presentation_layer()
        if self._boot_status.get("presentation_layer") == "starting":
            self._mark_boot_state("presentation_layer", "completed")
        return self

    def shutdown(self) -> None:
        for attribute_name in ("anticipatory_engine", "symbiosis_service", "bridge", "watchdog"):
            component = getattr(self, attribute_name, None)
            stop_fn = getattr(component, "stop", None)
            if callable(stop_fn):
                try:
                    stop_fn()
                except Exception:
                    logger.debug("Shutdown fault for %s.", attribute_name, exc_info=True)

        pool = self.worker_pool
        stop_pool = getattr(pool, "stop", None)
        if callable(stop_pool):
            try:
                stop_pool()
            except Exception:
                logger.debug("Shutdown fault for worker pool.", exc_info=True)

        process = self.frontend_process
        if process is not None:
            try:
                process.terminate()
            except Exception:
                logger.debug("Frontend termination fault.", exc_info=True)

    def wait_forever(self) -> None:
        try:
            while True:
                time.sleep(0.5)
        except KeyboardInterrupt:
            pass
        finally:
            self.shutdown()

    def _bootstrap_umb(self) -> None:
        if self.umb is not None:
            return
        module = import_module("core.jarvis.umb.umb_daemon")
        self.umb = getattr(module, "umb")
        if self._boot_status.get("journal_daemon") == "starting":
            self._mark_boot_state("journal_daemon", "starting")

    def _bootstrap_core_runtime(self) -> None:
        if self.affinity is None:
            self.affinity = getattr(import_module("core.jarvis.os_bridge.affinity_manager"), "affinity")
        if self.glm is None:
            self.glm = getattr(import_module("core.jarvis.glm.lease_manager"), "glm")
        if self.symbiosis_service is None:
            service_cls = getattr(import_module("core.jarvis.os_bridge.symbiosis_service"), "OSSymbiosisService")
            self.symbiosis_service = service_cls()
        if self.watchdog is None:
            watchdog_cls = getattr(import_module("core.jarvis.glm.wddm_watchdog"), "WDDMWatchdog")
            self.watchdog = watchdog_cls(
                on_shared_pressure=lambda _shared, _local: None,
                on_sample=getattr(self.glm, "handle_wddm_sample", None),
                on_emergency_evict=getattr(self.glm, "handle_emergency_evict", None),
                jarvis_usage_provider=getattr(self.glm, "jarvis_gpu_usage_mb", None),
                poll_interval_s=0.1,
                shared_spike_mb=500,
            )
        attach_watchdog = None
        try:
            router = getattr(import_module("core.jarvis.glm.inference_router"), "router")
            attach_watchdog = getattr(router, "attach_watchdog", None)
        except Exception:
            attach_watchdog = None
        if callable(attach_watchdog):
            attach_watchdog(self.watchdog)
        start_watchdog = getattr(self.watchdog, "start", None)
        is_alive = getattr(self.watchdog, "is_alive", None)
        already_running = bool(is_alive()) if callable(is_alive) else False
        if callable(start_watchdog) and not already_running:
            start_watchdog()

    def _bootstrap_worker_pool(self) -> None:
        if self.worker_pool is None:
            pool_cls = getattr(import_module("core.jarvis.orchestration"), "WorkerPool")
            self.worker_pool = pool_cls(symbiosis_service=self.symbiosis_service)
        start_fn = getattr(self.worker_pool, "start", None)
        if callable(start_fn):
            start_fn()

    def _bootstrap_symbiosis(self) -> None:
        if self.symbiosis_service is None:
            service_cls = getattr(import_module("core.jarvis.os_bridge.symbiosis_service"), "OSSymbiosisService")
            self.symbiosis_service = service_cls()
        start_fn = getattr(self.symbiosis_service, "start", None)
        if callable(start_fn):
            start_fn()

    def _bootstrap_anticipatory_engine(self) -> None:
        if self.anticipatory_engine is None:
            engine_cls = getattr(import_module("core.jarvis.orchestration"), "AnticipatoryEngine")
            context_source = getattr(self.symbiosis_service, "hook", None)
            self.anticipatory_engine = engine_cls(
                context_source=context_source,
                worker_pool=self.worker_pool,
                workspace_root=self.workspace_root,
            )
        start_fn = getattr(self.anticipatory_engine, "start", None)
        if callable(start_fn):
            start_fn()

    def _bootstrap_presentation_layer(self) -> None:
        if self.bridge is None:
            bridge_module = import_module("core.jarvis.ui.matrix.umb_websocket_bridge")
            bridge_config_cls = getattr(bridge_module, "BridgeConfig")
            bridge_cls = getattr(bridge_module, "MatrixUmbWebSocketBridge")
            self.bridge = bridge_cls(
                umb_instance=self.umb,
                config=bridge_config_cls(host="127.0.0.1", port=self.bridge_port),
            )
        start_fn = getattr(self.bridge, "start", None)
        if callable(start_fn):
            start_fn()

        if self.frontend_process is None:
            try:
                self.frontend_process = self._frontend_launcher(self.frontend_root, self.frontend_port)
            except Exception as exc:
                logger.warning("Local Vite frontend launch degraded: %s", exc)
                self._mark_boot_state("presentation_layer", "degraded", error=str(exc))

    def _mark_boot_state(self, node_id: str, state: str, *, error: str = "") -> None:
        self._boot_status[str(node_id)] = str(state)
        if self.umb is None:
            return
        payload = {
            "step_id": str(node_id),
            "step_index": BOOT_NODES.index(str(node_id)) + 1,
            "state": str(state),
            "error": str(error or ""),
            "nodes": [{"id": key, "status": value} for key, value in self._boot_status.items()],
            "edges": [{"id": f"{source}->{target}", "source": source, "target": target} for source, target in BOOT_EDGES],
            "bridge_url": f"ws://127.0.0.1:{self.bridge_port}",
            "frontend_url": f"http://127.0.0.1:{self.frontend_port}",
            "timestamp": time.time(),
        }
        event_type = "system.boot.sequence"
        try:
            event_type = getattr(import_module("core.jarvis.umb.events"), "SYSTEM_BOOT_SEQUENCE")
        except Exception:
            event_type = "system.boot.sequence"
        self.umb.append_journal_event(
            stream="system",
            event_type=event_type,
            aggregate_id=BOOT_AGGREGATE_ID,
            payload=payload,
        )

    @staticmethod
    def _launch_local_vite_frontend(frontend_root: Path, port: int):
        package_json = frontend_root / "package.json"
        if not package_json.exists():
            raise FileNotFoundError(f"Frontend package.json not found: {package_json}")
        command = shutil.which("npm.cmd") or shutil.which("npm")
        if not command:
            raise FileNotFoundError("npm is unavailable; local Vite frontend cannot be started.")
        return subprocess.Popen(
            [command, "run", "dev", "--", "--host", "127.0.0.1", "--port", str(int(port))],
            cwd=str(frontend_root),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    initializer = SystemInitializer()
    initializer.boot()
    initializer.wait_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
