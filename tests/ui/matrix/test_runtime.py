from __future__ import annotations

import json
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.request import Request, urlopen

from core.jarvis.ui.matrix.runtime import MatrixRuntime, MatrixRuntimeConfig


class _FakeBridge:
    def __init__(self) -> None:
        self.started = False
        self.stopped = False

    def start(self) -> None:
        self.started = True

    def stop(self) -> None:
        self.stopped = True

    def bridge_url(self) -> str:
        return "ws://127.0.0.1:9901"


class _FakeCommandPlane:
    def __init__(self) -> None:
        self._active = False

    def start(self) -> None:
        self._active = True

    def stop(self) -> None:
        self._active = False


class _FakeEngine:
    def __init__(self) -> None:
        self._active = False

    def start(self) -> None:
        self._active = True

    def stop(self) -> None:
        self._active = False


class _FakeWorkerPool:
    def __init__(self) -> None:
        self._started = True
        self.stopped = False

    def stop(self, timeout_s: float = 5.0) -> None:
        self._started = False
        self.stopped = True

    def describe_workers(self) -> list[dict[str, object]]:
        return [{"worker_id": "worker-1", "pid": 4242, "state": "idle", "worker_index": 0}]


class MatrixRuntimeTests(unittest.TestCase):
    def test_runtime_serves_health_and_shutdown(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            dist_dir = root / "dist"
            dist_dir.mkdir(parents=True, exist_ok=True)
            (dist_dir / "index.html").write_text("<!doctype html><title>Jarvis</title>", encoding="utf-8")
            state_path = root / "matrix-runtime.json"

            bridge = _FakeBridge()
            command_plane = _FakeCommandPlane()
            engine = _FakeEngine()
            worker_pool = _FakeWorkerPool()
            runtime = MatrixRuntime(
                MatrixRuntimeConfig(
                    workspace_root="C:/Jarvis",
                    frontend_dist=str(dist_dir),
                    http_host="127.0.0.1",
                    http_port=0,
                    state_path=str(state_path),
                    state_poll_interval_s=0.25,
                ),
                bridge=bridge,
                engine=engine,
                worker_pool=worker_pool,
                command_plane=command_plane,
                lore_startup=lambda **_: None,
                lore_shutdown=lambda: None,
            )

            waiter = threading.Thread(target=runtime.wait, daemon=True)
            runtime.start()
            waiter.start()
            try:
                with urlopen(f"{runtime.http_url()}/__health__", timeout=2.0) as response:
                    payload = json.loads(response.read().decode("utf-8"))
                self.assertTrue(bridge.started)
                self.assertTrue(command_plane._active)
                self.assertTrue(engine._active)
                self.assertEqual(runtime.ws_url(), payload["ws_url"])
                self.assertEqual(4242, payload["worker_pool"]["workers"][0]["pid"])
                self.assertTrue(state_path.exists())

                request = Request(f"{runtime.http_url()}/__shutdown__", method="POST")
                with urlopen(request, timeout=2.0) as response:
                    shutdown_payload = json.loads(response.read().decode("utf-8"))
                self.assertTrue(bool(shutdown_payload["accepted"]))
                self.assertTrue(runtime._stop_requested.wait(timeout=2.0))
                waiter.join(timeout=2.0)
            finally:
                runtime.stop()

            self.assertTrue(bridge.stopped)
            self.assertTrue(worker_pool.stopped)
            self.assertFalse(command_plane._active)
            self.assertFalse(engine._active)
            self.assertFalse(state_path.exists())


if __name__ == "__main__":
    unittest.main()
