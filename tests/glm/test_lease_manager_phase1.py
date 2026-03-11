from __future__ import annotations

import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from core.jarvis.glm.budget_guard import BudgetGuard
from core.jarvis.glm.contracts import ActiveLease, BudgetSnapshot, LeasePriority, LeaseRequest
from core.jarvis.glm.lease_manager import GPULeaseManager
from core.jarvis.glm.preemption import build_preemption_candidates
from core.jarvis.umb.umb_daemon import UMB_Daemon


class FakeAdapter:
    def __init__(self, reclaimable_vram_mb: int, *, offload_result: bool):
        self._reclaimable = int(reclaimable_vram_mb)
        self._offload_result = bool(offload_result)
        self.offloaded: list[str] = []
        self.unloaded: list[str] = []
        self.snapshots: list[str] = []

    def snapshot_state(self, model_key: str) -> dict[str, object]:
        self.snapshots.append(str(model_key))
        return {"model_key": str(model_key), "snapshot": True}

    def offload_to_host(self, model_key: str) -> bool:
        self.offloaded.append(str(model_key))
        return self._offload_result

    def unload_from_gpu(self, model_key: str) -> bool:
        self.unloaded.append(str(model_key))
        return True

    def reload_to_gpu(self, model_key: str) -> bool:
        return True

    def reclaimable_vram_mb(self, model_key: str) -> int:
        return self._reclaimable


class LeaseManagerPhase1Tests(unittest.TestCase):
    def test_budget_guard_uses_wddm_budget_minus_headroom(self) -> None:
        guard = BudgetGuard()
        snapshot = BudgetSnapshot(local_usage_mb=4000, local_budget_mb=12000, shared_usage_mb=0, shared_budget_mb=16000)
        self.assertEqual(11488, guard.effective_budget_mb(snapshot))
        tighter = BudgetSnapshot(local_usage_mb=4000, local_budget_mb=8000, shared_usage_mb=0, shared_budget_mb=16000)
        self.assertEqual(7488, guard.effective_budget_mb(tighter))

    def test_preemption_candidates_sort_by_reclaimable_then_age_then_resume_cost(self) -> None:
        older = ActiveLease(
            request=LeaseRequest(
                lease_id="older",
                module_id="older",
                model_key="older",
                backend="legacy",
                priority=LeasePriority.BEST_EFFORT,
                requested_vram_mb=2000,
                requested_host_ram_mb=0,
                can_offload_to_host=False,
            ),
            granted_vram_mb=2000,
            resume_cost=5,
        )
        newer = ActiveLease(
            request=LeaseRequest(
                lease_id="newer",
                module_id="newer",
                model_key="newer",
                backend="legacy",
                priority=LeasePriority.BEST_EFFORT,
                requested_vram_mb=2000,
                requested_host_ram_mb=0,
                can_offload_to_host=False,
            ),
            granted_vram_mb=2000,
            resume_cost=1,
        )
        bigger = ActiveLease(
            request=LeaseRequest(
                lease_id="bigger",
                module_id="bigger",
                model_key="bigger",
                backend="legacy",
                priority=LeasePriority.BEST_EFFORT,
                requested_vram_mb=4000,
                requested_host_ram_mb=0,
                can_offload_to_host=False,
            ),
            granted_vram_mb=4000,
            resume_cost=10,
        )
        older.last_used_at = time.time() - 10
        newer.last_used_at = time.time()
        bigger.last_used_at = time.time() - 5

        ordered = build_preemption_candidates(
            [newer, older, bigger],
            {"older": FakeAdapter(2000, offload_result=False), "newer": FakeAdapter(2000, offload_result=False), "bigger": FakeAdapter(4000, offload_result=False)},
        )

        self.assertEqual(["bigger", "older", "newer"], [item.lease.module_id for item in ordered])

    def test_realtime_request_offloads_diffusion_model_to_host(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            temp_umb = UMB_Daemon(str(Path(tmp_dir) / "glm_offload.db"))
            manager = GPULeaseManager()
            adapter = FakeAdapter(5000, offload_result=True)
            manager.register_adapter("flux", adapter)

            with mock.patch("core.jarvis.glm.lease_manager.umb", temp_umb):
                self.assertTrue(
                    manager.request_legacy_lease(
                        "flux",
                        5000,
                        priority="besteffort",
                        backend="flux_diffusers",
                        can_offload_to_host=True,
                        requested_host_ram_mb=5000,
                    )
                )
                granted = manager.request_legacy_lease("elysium", 7000, priority="realtime", backend="llama_cpp")
                journal = temp_umb.read_journal()
            temp_umb.shutdown()

        self.assertTrue(granted)
        self.assertEqual(["flux"], adapter.offloaded)
        self.assertEqual([], adapter.unloaded)
        self.assertNotIn("flux", manager.active_leases)
        self.assertIn("elysium", manager.active_leases)
        self.assertIn("glm.lease.offloaded", [entry["event_type"] for entry in journal])

    def test_realtime_request_falls_back_to_snapshot_unload(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            temp_umb = UMB_Daemon(str(Path(tmp_dir) / "glm_unload.db"))
            manager = GPULeaseManager()
            adapter = FakeAdapter(5000, offload_result=False)
            manager.register_adapter("vision", adapter)

            with mock.patch("core.jarvis.glm.lease_manager.umb", temp_umb):
                self.assertTrue(manager.request_legacy_lease("vision", 5000, priority="besteffort", backend="llava"))
                granted = manager.request_legacy_lease("elysium", 7000, priority="realtime", backend="llama_cpp")
            temp_umb.shutdown()

        self.assertTrue(granted)
        self.assertEqual(["vision"], adapter.offloaded)
        self.assertEqual(["vision"], adapter.unloaded)

    def test_shared_pressure_triggers_emergency_preemption(self) -> None:
        manager = GPULeaseManager()
        adapter = FakeAdapter(5000, offload_result=False)
        manager.register_adapter("vision", adapter)
        self.assertTrue(manager.request_legacy_lease("vision", 5000, priority="besteffort", backend="llava"))

        manager.handle_wddm_sample(
            BudgetSnapshot(local_usage_mb=12000, local_budget_mb=12000, shared_usage_mb=700, shared_budget_mb=16000)
        )

        self.assertEqual(["vision"], adapter.offloaded)
        self.assertEqual(["vision"], adapter.unloaded)
        self.assertNotIn("vision", manager.active_leases)

    def test_emergency_evict_drains_all_best_effort_leases_and_journals_signal(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            temp_umb = UMB_Daemon(str(Path(tmp_dir) / "glm_emergency.db"))
            manager = GPULeaseManager()
            flux_adapter = FakeAdapter(3000, offload_result=True)
            vision_adapter = FakeAdapter(2500, offload_result=False)
            manager.register_adapter("flux", flux_adapter)
            manager.register_adapter("vision", vision_adapter)

            with mock.patch("core.jarvis.glm.lease_manager.umb", temp_umb):
                self.assertTrue(
                    manager.request_legacy_lease(
                        "flux",
                        3000,
                        priority="besteffort",
                        backend="flux_diffusers",
                        can_offload_to_host=True,
                        requested_host_ram_mb=3000,
                    )
                )
                self.assertTrue(manager.request_legacy_lease("vision", 2500, priority="besteffort", backend="llava"))
                manager.handle_emergency_evict(
                    reason="non_jarvis_vram_spike",
                    sample=BudgetSnapshot(local_usage_mb=11000, local_budget_mb=12000, shared_usage_mb=100, shared_budget_mb=16000),
                )
                journal = temp_umb.read_journal()
            temp_umb.shutdown()

        self.assertEqual(["flux"], flux_adapter.offloaded)
        self.assertEqual(["vision"], vision_adapter.offloaded)
        self.assertEqual(["vision"], vision_adapter.unloaded)
        self.assertEqual({}, manager.active_leases)
        self.assertIn("glm.emergency_evict", [entry["event_type"] for entry in journal])


if __name__ == "__main__":
    unittest.main()
