from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from core.jarvis.glm.inference_router import InferenceRouter
from core.jarvis.glm.wddm_watchdog import WDDMWatchdog
from tests.glm.test_inference_router import FakeLeaseManager, FakeLlama, FakeWatchdog


class SequencedWatchdog(WDDMWatchdog):
    def __init__(self, samples, on_shared_pressure, poll_interval_s: float = 0.01, shared_spike_mb: int = 500, **kwargs):
        super().__init__(
            on_shared_pressure=on_shared_pressure,
            poll_interval_s=poll_interval_s,
            shared_spike_mb=shared_spike_mb,
            **kwargs,
        )
        self._samples = list(samples)

    def _bind_dxgi(self) -> bool:
        return False

    def sample(self):
        if self._samples:
            sample = dict(self._samples.pop(0))
            if not self._samples:
                self.stop()
            return sample
        self.stop()
        return {
            "local_usage_mb": 0,
            "local_budget_mb": 0,
            "shared_usage_mb": 0,
            "shared_budget_mb": 0,
            "timestamp": 0.0,
        }


class WDDMWatchdogTests(unittest.TestCase):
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

    def test_watchdog_ignores_local_only_usage(self) -> None:
        events: list[tuple[float, float]] = []
        watchdog = SequencedWatchdog(
            [
                {"local_usage_mb": 4000, "local_budget_mb": 12000, "shared_usage_mb": 100, "shared_budget_mb": 16000, "timestamp": 1.0},
                {"local_usage_mb": 4200, "local_budget_mb": 12000, "shared_usage_mb": 200, "shared_budget_mb": 16000, "timestamp": 2.0},
            ],
            on_shared_pressure=lambda shared, local: events.append((shared, local)),
        )
        watchdog.start()
        watchdog.join(timeout=1.0)

        self.assertEqual([], events)

    def test_watchdog_fires_once_when_shared_usage_crosses_threshold(self) -> None:
        events: list[tuple[float, float]] = []
        watchdog = SequencedWatchdog(
            [
                {"local_usage_mb": 4000, "local_budget_mb": 12000, "shared_usage_mb": 100, "shared_budget_mb": 16000, "timestamp": 1.0},
                {"local_usage_mb": 4050, "local_budget_mb": 12000, "shared_usage_mb": 650, "shared_budget_mb": 16000, "timestamp": 2.0},
                {"local_usage_mb": 4100, "local_budget_mb": 12000, "shared_usage_mb": 700, "shared_budget_mb": 16000, "timestamp": 3.0},
                {"local_usage_mb": 3900, "local_budget_mb": 12000, "shared_usage_mb": 200, "shared_budget_mb": 16000, "timestamp": 4.0},
            ],
            on_shared_pressure=lambda shared, local: events.append((shared, local)),
        )
        watchdog.start()
        watchdog.join(timeout=1.0)

        self.assertEqual([(650.0, 4050.0)], events)

    def test_watchdog_triggers_router_trim_and_model_stays_loaded(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            model_path = Path(tmp_dir) / "elysium.gguf"
            model_path.write_bytes(b"gguf")
            lease_manager = FakeLeaseManager()
            router = None

            with mock.patch("core.jarvis.glm.inference_router.Llama", FakeLlama):
                router = InferenceRouter(registry=self._manifest(model_path), lease_manager=lease_manager, watchdog=FakeWatchdog())
                self.assertTrue(router.load_model("elysium_core"))
                self.assertTrue(router.update_context_state("elysium_core", range(1400), system_prompt_tokens=32, n_tokens=1400))
                watchdog = SequencedWatchdog(
                    [
                        {"local_usage_mb": 4100, "local_budget_mb": 12000, "shared_usage_mb": 100, "shared_budget_mb": 16000, "timestamp": 1.0},
                        {"local_usage_mb": 4200, "local_budget_mb": 12000, "shared_usage_mb": 650, "shared_budget_mb": 16000, "timestamp": 2.0},
                        {"local_usage_mb": 3900, "local_budget_mb": 12000, "shared_usage_mb": 50, "shared_budget_mb": 16000, "timestamp": 3.0},
                    ],
                    on_shared_pressure=router.handle_shared_vram_pressure,
                )
                router.attach_watchdog(watchdog)
                watchdog.join(timeout=1.0)

            self.assertIsNotNone(router)
            self.assertIn("elysium_core", router.loaded_models)
            instance = FakeLlama.instances[-1]
            self.assertEqual([(-1, 288, 800)], instance._ctx.rm_calls)
            self.assertEqual([(0, 800, 1400, -512)], instance._ctx.shift_calls)

    def test_watchdog_triggers_emergency_evict_on_non_jarvis_local_spike(self) -> None:
        events: list[tuple[str, int]] = []
        watchdog = SequencedWatchdog(
            [
                {"local_usage_mb": 4200, "local_budget_mb": 12000, "shared_usage_mb": 100, "shared_budget_mb": 16000, "timestamp": 1.0},
                {"local_usage_mb": 6200, "local_budget_mb": 12000, "shared_usage_mb": 120, "shared_budget_mb": 16000, "timestamp": 2.0},
                {"local_usage_mb": 6250, "local_budget_mb": 12000, "shared_usage_mb": 120, "shared_budget_mb": 16000, "timestamp": 3.0},
            ],
            on_shared_pressure=lambda _shared, _local: None,
            on_emergency_evict=lambda reason, sample: events.append((reason, sample.local_usage_mb)),
            jarvis_usage_provider=lambda: 4200,
            local_spike_mb=768,
        )
        watchdog.start()
        watchdog.join(timeout=1.0)

        self.assertEqual([("non_jarvis_vram_spike", 6200)], events)


if __name__ == "__main__":
    unittest.main()
