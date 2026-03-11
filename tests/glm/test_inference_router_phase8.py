from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from core.jarvis.glm.inference_router import InferenceRouter


class FakeLeaseManager:
    def __init__(self, grant: bool = True, current_usage_mb: int = 0):
        self.grant = grant
        self.current_usage_mb = int(current_usage_mb)
        self.active_leases: dict[str, int] = {}
        self.requests: list[tuple[str, int, str]] = []
        self.releases: list[str] = []

    def _get_wddm_current_usage(self) -> int:
        return int(self.current_usage_mb)

    def request_lease(self, module_id: str, requested_mb: int, priority: str = "batch") -> bool:
        self.requests.append((str(module_id), int(requested_mb), str(priority)))
        if not self.grant:
            return False
        self.active_leases[str(module_id)] = int(requested_mb)
        self.current_usage_mb += int(requested_mb)
        return True

    def release_lease(self, module_id: str | None = None, **kwargs) -> None:
        target = str(module_id or kwargs.get("module_id") or "")
        if not target:
            return
        self.releases.append(target)
        released = int(self.active_leases.pop(target, 0) or 0)
        self.current_usage_mb = max(0, self.current_usage_mb - released)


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


class FakeLlama:
    instances: list["FakeLlama"] = []

    def __init__(self, **kwargs):
        self.kwargs = dict(kwargs)
        self.closed = False
        self.last_chat: dict[str, object] | None = None
        self.n_tokens = 0
        self.input_ids = []
        self.__class__.instances.append(self)

    def close(self) -> None:
        self.closed = True

    def create_chat_completion(self, **kwargs):
        self.last_chat = dict(kwargs)
        return {"choices": [{"message": {"content": "vision analysis"}}]}

    @classmethod
    def reset(cls) -> None:
        cls.instances = []


class FakeTorchModule:
    def __init__(self):
        self.float16 = object()
        self.empty_cache_calls = 0
        self.cuda = self._Cuda(self)

    class _Cuda:
        def __init__(self, owner: "FakeTorchModule"):
            self._owner = owner

        def empty_cache(self) -> None:
            self._owner.empty_cache_calls += 1

    class Generator:
        def __init__(self, device: str = "cpu"):
            self.device = str(device)
            self.seed = None

        def manual_seed(self, seed: int):
            self.seed = int(seed)
            return self


class FakeFluxPipeline:
    instances: list["FakeFluxPipeline"] = []

    def __init__(self, model_path: str, torch_dtype):
        self.model_path = str(model_path)
        self.torch_dtype = torch_dtype
        self.cpu_offload_enabled = False
        self.attention_slicing_args = None
        self.progress_bar_kwargs: dict[str, object] | None = None
        self.__class__.instances.append(self)

    @classmethod
    def from_pretrained(cls, model_path: str, torch_dtype=None):
        return cls(model_path, torch_dtype)

    def enable_attention_slicing(self, *args):
        self.attention_slicing_args = args

    def enable_model_cpu_offload(self) -> None:
        self.cpu_offload_enabled = True

    def set_progress_bar_config(self, **kwargs) -> None:
        self.progress_bar_kwargs = dict(kwargs)

    @classmethod
    def reset(cls) -> None:
        cls.instances = []


class FakeLlava15ChatHandler:
    instances: list["FakeLlava15ChatHandler"] = []

    def __init__(self, clip_model_path: str, verbose: bool = True):
        self.clip_model_path = str(clip_model_path)
        self.verbose = bool(verbose)
        self.__class__.instances.append(self)

    @classmethod
    def reset(cls) -> None:
        cls.instances = []


class InferenceRouterVisionPhaseTests(unittest.TestCase):
    def setUp(self) -> None:
        FakeLlama.reset()
        FakeFluxPipeline.reset()
        FakeLlava15ChatHandler.reset()
        self.fake_torch = FakeTorchModule()

    def _import_module_side_effect(self, name: str, package=None):
        if name == "torch":
            return self.fake_torch
        if name == "diffusers":
            return SimpleNamespace(FluxPipeline=FakeFluxPipeline)
        if name == "llama_cpp.llama_chat_format":
            return SimpleNamespace(Llava15ChatHandler=FakeLlava15ChatHandler)
        raise AssertionError(f"Unexpected import_module call: {name}")

    def test_router_unloads_llm_before_loading_flux_and_clears_torch_cache_on_return(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir)
            llm_path = tmp_path / "elysium.gguf"
            llm_path.write_bytes(b"gguf")
            flux_dir = tmp_path / "flux"
            flux_dir.mkdir()
            registry = {
                "elysium_core": {
                    "id": "elysium",
                    "model_path": str(llm_path),
                    "footprint_mb": 4096,
                    "lane": "realtime",
                    "target": "gpu",
                    "backend": "llama_cpp",
                },
                "genesis_vision": {
                    "id": "flux-dev",
                    "model_path": str(flux_dir),
                    "footprint_mb": 4096,
                    "lane": "batch",
                    "target": "gpu",
                    "backend": "flux_diffusers",
                },
            }
            lease = FakeLeaseManager()

            with mock.patch("core.jarvis.glm.inference_router.Llama", FakeLlama), mock.patch(
                "core.jarvis.glm.inference_router.importlib.import_module",
                side_effect=self._import_module_side_effect,
            ):
                router = InferenceRouter(registry=registry, lease_manager=lease, watchdog=FakeWatchdog())
                self.assertTrue(router.load_model("elysium_core"))
                llm_instance = FakeLlama.instances[-1]
                self.assertEqual("llm", router.active_model_type)

                self.assertTrue(router.load_model("genesis_vision"))
                self.assertTrue(llm_instance.closed)
                self.assertEqual("flux", router.active_model_type)
                self.assertEqual(["genesis_vision"], list(router.loaded_models.keys()))
                self.assertTrue(FakeFluxPipeline.instances[-1].cpu_offload_enabled)
                self.assertIn("elysium_core", lease.releases)

                self.assertTrue(router.load_model("elysium_core"))
                self.assertEqual("llm", router.active_model_type)
                self.assertGreaterEqual(self.fake_torch.empty_cache_calls, 1)
                self.assertEqual(["elysium_core"], list(router.loaded_models.keys()))

    def test_analyze_image_loads_llava_with_mmproj_and_file_uri(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir)
            llm_path = tmp_path / "elysium.gguf"
            llm_path.write_bytes(b"gguf")
            vision_path = tmp_path / "vision.gguf"
            vision_path.write_bytes(b"gguf")
            mmproj_path = tmp_path / "mmproj.gguf"
            mmproj_path.write_bytes(b"gguf")
            image_path = tmp_path / "frame.png"
            image_path.write_bytes(b"png")
            registry = {
                "elysium_core": {
                    "id": "elysium",
                    "model_path": str(llm_path),
                    "footprint_mb": 4096,
                    "lane": "realtime",
                    "target": "gpu",
                    "backend": "llama_cpp",
                },
                "vision_vlm": {
                    "id": "llava",
                    "model_path": str(vision_path),
                    "mmproj_path": str(mmproj_path),
                    "footprint_mb": 4096,
                    "lane": "batch",
                    "target": "gpu",
                    "backend": "llama_cpp_vision",
                    "context_window": 4096,
                },
            }
            lease = FakeLeaseManager()

            with mock.patch("core.jarvis.glm.inference_router.Llama", FakeLlama), mock.patch(
                "core.jarvis.glm.inference_router.importlib.import_module",
                side_effect=self._import_module_side_effect,
            ):
                router = InferenceRouter(registry=registry, lease_manager=lease, watchdog=FakeWatchdog())
                self.assertTrue(router.load_model("elysium_core"))
                llm_instance = FakeLlama.instances[-1]

                analysis = router.analyze_image(str(image_path), "Describe the scene.")
                self.assertEqual("vision analysis", analysis)
                self.assertTrue(llm_instance.closed)
                self.assertEqual("vision", router.active_model_type)

                vision_instance = FakeLlama.instances[-1]
                self.assertEqual("llava", vision_instance.kwargs["chat_format"])
                self.assertIsInstance(vision_instance.kwargs["chat_handler"], FakeLlava15ChatHandler)
                self.assertEqual(mmproj_path.resolve().as_posix(), Path(vision_instance.kwargs["chat_handler"].clip_model_path).resolve().as_posix())
                self.assertEqual(
                    image_path.resolve().as_uri(),
                    vision_instance.last_chat["messages"][0]["content"][0]["image_url"]["url"],
                )

                self.assertTrue(router.load_model("elysium_core"))
                self.assertEqual("llm", router.active_model_type)

    def test_missing_flux_assets_fail_without_stale_active_state(self) -> None:
        registry = {
            "genesis_vision": {
                "id": "flux-dev",
                "model_path": "C:/does/not/exist",
                "footprint_mb": 4096,
                "lane": "batch",
                "target": "gpu",
                "backend": "flux_diffusers",
            }
        }
        lease = FakeLeaseManager()
        with mock.patch(
            "core.jarvis.glm.inference_router.importlib.import_module",
            side_effect=self._import_module_side_effect,
        ):
            router = InferenceRouter(registry=registry, lease_manager=lease, watchdog=FakeWatchdog())
            self.assertFalse(router.load_model("genesis_vision"))

        self.assertEqual("none", router.active_model_type)
        self.assertEqual({}, router.loaded_models)
        self.assertEqual({}, router.active_models)

    def test_missing_mmproj_fails_without_leaving_vision_residency(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir)
            vision_path = tmp_path / "vision.gguf"
            vision_path.write_bytes(b"gguf")
            registry = {
                "vision_vlm": {
                    "id": "llava",
                    "model_path": str(vision_path),
                    "mmproj_path": str(tmp_path / "missing.gguf"),
                    "footprint_mb": 4096,
                    "lane": "batch",
                    "target": "gpu",
                    "backend": "llama_cpp_vision",
                }
            }
            lease = FakeLeaseManager()
            with mock.patch("core.jarvis.glm.inference_router.Llama", FakeLlama), mock.patch(
                "core.jarvis.glm.inference_router.importlib.import_module",
                side_effect=self._import_module_side_effect,
            ):
                router = InferenceRouter(registry=registry, lease_manager=lease, watchdog=FakeWatchdog())
                self.assertFalse(router.load_model("vision_vlm"))

        self.assertEqual("none", router.active_model_type)
        self.assertIsNone(router._vision_model)
        self.assertEqual({}, router.loaded_models)


if __name__ == "__main__":
    unittest.main()
