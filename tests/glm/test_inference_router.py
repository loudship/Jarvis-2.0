from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from core.jarvis.glm.inference_router import InferenceRouter


class FakeLeaseManager:
    def __init__(self, grant: bool = True):
        self.grant = grant
        self.active_leases: dict[str, int] = {}
        self.requests: list[tuple[str, int, str]] = []
        self.releases: list[str] = []

    def request_lease(self, module_id: str, requested_mb: int, priority: str = "batch") -> bool:
        self.requests.append((module_id, int(requested_mb), str(priority)))
        if not self.grant:
            return False
        self.active_leases[module_id] = int(requested_mb)
        return True

    def release_lease(self, module_id: str | None = None, **kwargs) -> None:
        target = str(module_id or kwargs.get("module_id") or "")
        if not target:
            return
        self.releases.append(target)
        self.active_leases.pop(target, None)


class FakeWatchdog:
    def __init__(self):
        self.started = 0
        self.stopped = 0
        self._alive = False

    def start(self) -> None:
        self.started += 1
        self._alive = True

    def stop(self) -> None:
        self.stopped += 1
        self._alive = False

    def is_alive(self) -> bool:
        return self._alive


class FakeCtx:
    def __init__(self):
        self.rm_calls: list[tuple[int, int, int]] = []
        self.shift_calls: list[tuple[int, int, int, int]] = []

    def kv_cache_seq_rm(self, seq_id: int, start: int, end: int) -> None:
        self.rm_calls.append((int(seq_id), int(start), int(end)))

    def kv_cache_seq_shift(self, seq_id: int, start: int, end: int, offset: int) -> None:
        self.shift_calls.append((int(seq_id), int(start), int(end), int(offset)))


class FakeLlama:
    instances: list["FakeLlama"] = []
    raise_on_init = False

    def __init__(self, **kwargs):
        if self.__class__.raise_on_init:
            raise RuntimeError("boom")
        self.kwargs = dict(kwargs)
        self._ctx = FakeCtx()
        self.input_ids = list(range(1400))
        self.n_tokens = 1400
        self.closed = False
        self.__class__.instances.append(self)

    def close(self) -> None:
        self.closed = True

    @classmethod
    def reset(cls) -> None:
        cls.instances = []
        cls.raise_on_init = False


class InferenceRouterTests(unittest.TestCase):
    def setUp(self) -> None:
        FakeLlama.reset()

    def _manifest(self, model_path: Path) -> dict[str, dict[str, object]]:
        return {
            "elysium_core": {
                "id": "Qwen3.5-35B-A3B-MoE",
                "model_path": str(model_path),
                "footprint_mb": 6144,
                "lane": "realtime",
                "target": "gpu",
                "backend": "llama_cpp",
            }
        }

    def test_load_model_uses_hardcoded_llama_defaults(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            model_path = Path(tmp_dir) / "elysium.gguf"
            model_path.write_bytes(b"gguf")
            lease_manager = FakeLeaseManager()
            watchdog = FakeWatchdog()

            with mock.patch("core.jarvis.glm.inference_router.Llama", FakeLlama):
                router = InferenceRouter(registry=self._manifest(model_path), lease_manager=lease_manager, watchdog=watchdog)
                ok = router.load_model("elysium_core")

            self.assertTrue(ok)
            self.assertEqual([("elysium_core", 6144, "realtime")], lease_manager.requests)
            self.assertEqual("gpu", router.active_models["elysium_core"])
            self.assertEqual("llama_cpp", router.loaded_models["elysium_core"]["backend"])
            self.assertEqual(1, watchdog.started)

            kwargs = FakeLlama.instances[-1].kwargs
            self.assertEqual(44, kwargs["n_gpu_layers"])
            self.assertEqual(32, kwargs["n_threads"])
            self.assertTrue(kwargs["flash_attn"])
            self.assertEqual(str(model_path), kwargs["model_path"])

    def test_load_model_does_not_construct_llama_when_lease_denied(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            model_path = Path(tmp_dir) / "elysium.gguf"
            model_path.write_bytes(b"gguf")
            lease_manager = FakeLeaseManager(grant=False)

            with mock.patch("core.jarvis.glm.inference_router.Llama", FakeLlama):
                router = InferenceRouter(registry=self._manifest(model_path), lease_manager=lease_manager, watchdog=FakeWatchdog())
                ok = router.load_model("elysium_core")

            self.assertFalse(ok)
            self.assertEqual([], FakeLlama.instances)
            self.assertEqual({}, router.loaded_models)
            self.assertEqual({}, lease_manager.active_leases)

    def test_load_failure_releases_lease_and_unload_closes_model(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            model_path = Path(tmp_dir) / "elysium.gguf"
            model_path.write_bytes(b"gguf")
            lease_manager = FakeLeaseManager()
            watchdog = FakeWatchdog()

            FakeLlama.raise_on_init = True
            with mock.patch("core.jarvis.glm.inference_router.Llama", FakeLlama):
                router = InferenceRouter(registry=self._manifest(model_path), lease_manager=lease_manager, watchdog=watchdog)
                failed = router.load_model("elysium_core")

            self.assertFalse(failed)
            self.assertEqual(["elysium_core"], lease_manager.releases)
            self.assertEqual({}, lease_manager.active_leases)

            FakeLlama.reset()
            lease_manager = FakeLeaseManager()
            watchdog = FakeWatchdog()
            with mock.patch("core.jarvis.glm.inference_router.Llama", FakeLlama):
                router = InferenceRouter(registry=self._manifest(model_path), lease_manager=lease_manager, watchdog=watchdog)
                self.assertTrue(router.load_model("elysium_core"))
                instance = FakeLlama.instances[-1]
                router.unload_model("elysium_core")

            self.assertTrue(instance.closed)
            self.assertIn("elysium_core", lease_manager.releases)
            self.assertEqual({}, router.loaded_models)
            self.assertEqual({}, router.active_models)
            self.assertEqual(1, watchdog.stopped)

    def test_trim_kv_cache_uses_low_level_bindings_and_updates_token_state(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            model_path = Path(tmp_dir) / "elysium.gguf"
            model_path.write_bytes(b"gguf")
            lease_manager = FakeLeaseManager()

            with mock.patch("core.jarvis.glm.inference_router.Llama", FakeLlama):
                router = InferenceRouter(registry=self._manifest(model_path), lease_manager=lease_manager, watchdog=FakeWatchdog())
                self.assertTrue(router.load_model("elysium_core"))
                self.assertTrue(router.update_context_state("elysium_core", range(1400), system_prompt_tokens=32, n_tokens=1400))
                trimmed = router.trim_kv_cache(keep_tokens=256, drop_tokens=512)

            self.assertTrue(trimmed)
            instance = FakeLlama.instances[-1]
            self.assertEqual([(-1, 288, 800)], instance._ctx.rm_calls)
            self.assertEqual([(0, 800, 1400, -512)], instance._ctx.shift_calls)
            self.assertEqual(888, instance.n_tokens)
            self.assertEqual(888, router.loaded_models["elysium_core"]["n_tokens"])
            self.assertEqual(list(range(288)), instance.input_ids[:288])
            self.assertEqual(800, instance.input_ids[288])
            self.assertEqual(1399, instance.input_ids[887])

    def test_trim_kv_cache_is_noop_when_not_enough_tokens_exist(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            model_path = Path(tmp_dir) / "elysium.gguf"
            model_path.write_bytes(b"gguf")
            lease_manager = FakeLeaseManager()

            with mock.patch("core.jarvis.glm.inference_router.Llama", FakeLlama):
                router = InferenceRouter(registry=self._manifest(model_path), lease_manager=lease_manager, watchdog=FakeWatchdog())
                self.assertTrue(router.load_model("elysium_core"))
                self.assertTrue(router.update_context_state("elysium_core", range(700), system_prompt_tokens=32, n_tokens=700))
                trimmed = router.trim_kv_cache(keep_tokens=256, drop_tokens=512)

            self.assertFalse(trimmed)
            instance = FakeLlama.instances[-1]
            self.assertEqual([], instance._ctx.rm_calls)
            self.assertEqual([], instance._ctx.shift_calls)


if __name__ == "__main__":
    unittest.main()
