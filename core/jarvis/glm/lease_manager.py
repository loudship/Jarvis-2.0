from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from uuid import uuid4

from core.jarvis.glm.budget_guard import BudgetGuard
from core.jarvis.glm.contracts import (
    ActiveLease,
    BudgetSnapshot,
    LeaseDecision,
    LeasePriority,
    LeaseRequest,
    LeaseState,
    ResidencyAdapter,
)
from core.jarvis.glm.preemption import build_preemption_candidates
from core.jarvis.glm.state_machine import LeaseStateMachine
from core.jarvis.umb import events
from core.jarvis.umb.umb_daemon import umb

logger = logging.getLogger("GLM_Lease_Manager")


@dataclass
class HardwareEnvelope:
    TOTAL_VRAM_MB: int = 12288
    WDDM_OVERHEAD_MB: int = 800
    SAFE_BUDGET_MB: int = 11488


class GPULeaseManager:
    def __init__(self) -> None:
        self.envelope = HardwareEnvelope()
        self.current_allocated_mb = 0
        self.active_leases: dict[str, int] = {}
        self._lock = threading.RLock()
        self._leases_by_id: dict[str, ActiveLease] = {}
        self._module_to_lease_id: dict[str, str] = {}
        self._adapters: dict[str, ResidencyAdapter] = {}
        self._latest_snapshot: BudgetSnapshot | None = None
        self._guard = BudgetGuard(
            safe_budget_mb=self.envelope.SAFE_BUDGET_MB,
            reserve_headroom_mb=512,
            shared_pressure_mb=500,
        )
        self._state_machine = LeaseStateMachine()

    def register_adapter(self, module_id: str, adapter: ResidencyAdapter) -> None:
        with self._lock:
            self._adapters[str(module_id)] = adapter

    def request_lease(self, request: LeaseRequest | None = None, **legacy_kwargs):
        if isinstance(request, LeaseRequest):
            return self._request_decision(request)
        if request is not None and not legacy_kwargs:
            return self._request_decision(request)
        return self.request_legacy_lease(
            module_id=str(legacy_kwargs.get("module_id") or legacy_kwargs.get("model_key") or request or ""),
            requested_mb=int(legacy_kwargs.get("requested_mb", 0) or 0),
            priority=str(legacy_kwargs.get("priority", LeasePriority.BEST_EFFORT.value)),
            backend=str(legacy_kwargs.get("backend", "legacy")),
            can_offload_to_host=bool(legacy_kwargs.get("can_offload_to_host", True)),
            requested_host_ram_mb=int(legacy_kwargs.get("requested_host_ram_mb", 0) or 0),
            deadline_ms=int(legacy_kwargs.get("deadline_ms", 50) or 50),
        )

    def request_legacy_lease(
        self,
        module_id: str,
        requested_mb: int,
        priority: str = "besteffort",
        *,
        backend: str = "legacy",
        can_offload_to_host: bool = True,
        requested_host_ram_mb: int = 0,
        deadline_ms: int = 50,
    ) -> bool:
        request = LeaseRequest(
            lease_id=str(module_id or uuid4()),
            module_id=str(module_id),
            model_key=str(module_id),
            backend=str(backend),
            priority=LeasePriority.coerce(priority),
            requested_vram_mb=int(requested_mb),
            requested_host_ram_mb=int(requested_host_ram_mb),
            can_offload_to_host=bool(can_offload_to_host),
            requested_at=time.time(),
            deadline_ms=int(deadline_ms),
        )
        return self._request_decision(request).granted

    def touch_lease(self, module_id: str) -> None:
        with self._lock:
            lease_id = self._module_to_lease_id.get(str(module_id))
            if not lease_id:
                return
            active = self._leases_by_id.get(lease_id)
            if active is not None:
                active.last_used_at = time.time()

    def handle_wddm_sample(self, sample: BudgetSnapshot) -> None:
        with self._lock:
            self._latest_snapshot = sample
        umb.append_journal_event(
            stream="glm",
            event_type=events.GLM_WDDM_SAMPLED,
            aggregate_id="wddm",
            payload={
                "local_usage_mb": sample.local_usage_mb,
                "local_budget_mb": sample.local_budget_mb,
                "shared_usage_mb": sample.shared_usage_mb,
                "shared_budget_mb": sample.shared_budget_mb,
                "sampled_at": sample.sampled_at,
            },
        )
        if self._guard.shared_pressure_active(sample):
            self.handle_emergency_evict(
                reason="shared_pressure",
                sample=sample,
            )

    def jarvis_gpu_usage_mb(self) -> int:
        with self._lock:
            return int(self.current_allocated_mb) + int(self.envelope.WDDM_OVERHEAD_MB)

    def handle_emergency_evict(
        self,
        *,
        reason: str,
        sample: BudgetSnapshot | None = None,
    ) -> None:
        snapshot = sample
        if snapshot is None:
            with self._lock:
                snapshot = self._latest_snapshot

        umb.append_journal_event(
            stream="glm",
            event_type=events.GLM_EMERGENCY_EVICT,
            aggregate_id="emergency_evict",
            payload={
                "reason": str(reason),
                "local_usage_mb": int(snapshot.local_usage_mb) if snapshot is not None else int(self.jarvis_gpu_usage_mb()),
                "local_budget_mb": int(snapshot.local_budget_mb) if snapshot is not None else 0,
                "shared_usage_mb": int(snapshot.shared_usage_mb) if snapshot is not None else 0,
                "shared_budget_mb": int(snapshot.shared_budget_mb) if snapshot is not None else 0,
            },
        )
        self._emergency_preempt(reason=str(reason), drain_all=True)

    def release_lease(self, lease_id: str | None = None, reason: str = "caller_release", **kwargs) -> None:
        target = str(lease_id or kwargs.get("module_id") or "").strip()
        if not target:
            return

        with self._lock:
            resolved_lease_id = target if target in self._leases_by_id else self._module_to_lease_id.get(target)
            if not resolved_lease_id:
                return
            active = self._leases_by_id.pop(resolved_lease_id, None)
            if active is None:
                return
            self._module_to_lease_id.pop(active.module_id, None)
            self.active_leases.pop(active.module_id, None)
            freed = int(active.granted_vram_mb or active.request.requested_vram_mb)
            self.current_allocated_mb = max(0, self.current_allocated_mb - freed)
            self._reduce_snapshot_usage(freed)
            active.state = self._state_machine.transition(active.state, LeaseState.RELEASED)

        umb.append_journal_event(
            stream="glm",
            event_type=events.GLM_LEASE_RELEASED,
            aggregate_id=target,
            payload={
                "lease_id": resolved_lease_id,
                "module_id": active.module_id,
                "freed_mb": freed,
                "reason": reason,
            },
        )

    def _request_decision(self, request: LeaseRequest) -> LeaseDecision:
        with self._lock:
            self._release_replaced_lease_locked(request.module_id)
            effective_budget = self._guard.effective_budget_mb(self._latest_snapshot)
            current_usage = self._get_wddm_current_usage()
            projected_usage = self._guard.projected_usage_mb(current_usage, request.requested_vram_mb)

        umb.append_journal_event(
            stream="glm",
            event_type=events.GLM_LEASE_REQUESTED,
            aggregate_id=request.lease_id,
            payload={
                "lease_id": request.lease_id,
                "module_id": request.module_id,
                "model_key": request.model_key,
                "backend": request.backend,
                "priority": request.priority.value,
                "requested_vram_mb": request.requested_vram_mb,
                "requested_host_ram_mb": request.requested_host_ram_mb,
                "deadline_ms": request.deadline_ms,
            },
        )

        if projected_usage > effective_budget:
            return self._attempt_preemption(request, effective_budget)
        return self._grant_request(request, effective_budget)

    def _attempt_preemption(self, request: LeaseRequest, effective_budget: int) -> LeaseDecision:
        request_state = ActiveLease(request=request, state=LeaseState.REQUESTED)
        request_state.state = self._state_machine.transition(request_state.state, LeaseState.PREEMPTING)
        deadline = time.perf_counter() + (max(0, int(request.deadline_ms)) / 1000.0)
        preempted: list[str] = []

        with self._lock:
            leases = list(self._leases_by_id.values())
            adapters = dict(self._adapters)
        candidates = build_preemption_candidates(leases, adapters)

        for candidate in candidates:
            if time.perf_counter() > deadline:
                break

            reclaimed = self._preempt_candidate(candidate.lease)
            if reclaimed <= 0:
                continue
            preempted.append(candidate.lease.lease_id)
            with self._lock:
                current_usage = self._get_wddm_current_usage()
                projected_usage = self._guard.projected_usage_mb(current_usage, request.requested_vram_mb)
                if projected_usage <= effective_budget:
                    return self._grant_request(request, effective_budget, preempted=tuple(preempted))

        with self._lock:
            projected_usage = self._guard.projected_usage_mb(self._get_wddm_current_usage(), request.requested_vram_mb)
        decision = LeaseDecision(
            lease_id=request.lease_id,
            state=LeaseState.DENIED,
            granted=False,
            reason="illegal_vram_projection",
            effective_budget_mb=effective_budget,
            projected_usage_mb=projected_usage,
            preempted_lease_ids=tuple(preempted),
        )
        umb.append_journal_event(
            stream="glm",
            event_type=events.GLM_LEASE_DENIED,
            aggregate_id=request.lease_id,
            payload={
                "lease_id": request.lease_id,
                "module_id": request.module_id,
                "projected_usage_mb": projected_usage,
                "effective_budget_mb": effective_budget,
                "preempted_lease_ids": list(preempted),
                "reason": decision.reason,
            },
        )
        return decision

    def _preempt_candidate(self, lease: ActiveLease) -> int:
        adapter = self._adapters.get(lease.module_id)
        snapshot = {}
        if adapter is not None:
            try:
                snapshot = dict(adapter.snapshot_state(lease.request.model_key))
            except Exception:
                logger.debug("GLM snapshot failure for %s", lease.module_id, exc_info=True)

        previous_state = lease.state
        if previous_state == LeaseState.GRANTED:
            lease.state = self._state_machine.transition(previous_state, LeaseState.PREEMPTING)

        offloaded = False
        if adapter is not None:
            try:
                offloaded = bool(adapter.offload_to_host(lease.request.model_key))
            except Exception:
                logger.debug("GLM host offload failure for %s", lease.module_id, exc_info=True)
                offloaded = False

        if offloaded:
            lease.state = self._state_machine.transition(lease.state, LeaseState.HOST_RESIDENT)
        else:
            if lease.state != LeaseState.PREEMPTING:
                lease.state = LeaseState.PREEMPTING
            lease.state = self._state_machine.transition(lease.state, LeaseState.UNLOADING)
            if adapter is not None:
                try:
                    adapter.unload_from_gpu(lease.request.model_key)
                except Exception:
                    logger.debug("GLM unload failure for %s", lease.module_id, exc_info=True)

        reclaimed = int(lease.granted_vram_mb or lease.request.requested_vram_mb)
        lease.offload_snapshot = snapshot
        lease.resume_cost = 1 if offloaded else 10

        with self._lock:
            self.active_leases.pop(lease.module_id, None)
            self.current_allocated_mb = max(0, self.current_allocated_mb - reclaimed)
            self._reduce_snapshot_usage(reclaimed)
            lease.granted_vram_mb = 0

        umb.append_journal_event(
            stream="glm",
            event_type=events.GLM_LEASE_PREEMPTED,
            aggregate_id=lease.lease_id,
            payload={
                "lease_id": lease.lease_id,
                "module_id": lease.module_id,
                "state": lease.state.value,
                "reclaimed_vram_mb": reclaimed,
            },
        )
        umb.append_journal_event(
            stream="glm",
            event_type=events.GLM_LEASE_OFFLOADED,
            aggregate_id=lease.lease_id,
            payload={
                "lease_id": lease.lease_id,
                "module_id": lease.module_id,
                "state": lease.state.value,
                "snapshot_present": bool(snapshot),
                "reclaimed_vram_mb": reclaimed,
            },
        )
        return reclaimed

    def _grant_request(
        self,
        request: LeaseRequest,
        effective_budget: int,
        *,
        preempted: tuple[str, ...] = (),
    ) -> LeaseDecision:
        with self._lock:
            current_usage = self._get_wddm_current_usage()
            projected_usage = self._guard.projected_usage_mb(current_usage, request.requested_vram_mb)
            active = ActiveLease(
                request=request,
                state=LeaseState.GPU_RESIDENT,
                granted_vram_mb=int(request.requested_vram_mb),
                host_ram_reserved_mb=int(request.requested_host_ram_mb),
                resume_cost=1 if request.can_offload_to_host else 10,
            )
            active.state = self._state_machine.transition(active.state, LeaseState.GRANTED)
            self._leases_by_id[request.lease_id] = active
            self._module_to_lease_id[request.module_id] = request.lease_id
            self.active_leases[request.module_id] = int(request.requested_vram_mb)
            self.current_allocated_mb += int(request.requested_vram_mb)
            self._increase_snapshot_usage(int(request.requested_vram_mb))

        decision = LeaseDecision(
            lease_id=request.lease_id,
            state=LeaseState.GRANTED,
            granted=True,
            reason="granted",
            effective_budget_mb=int(effective_budget),
            projected_usage_mb=int(projected_usage),
            preempted_lease_ids=tuple(preempted),
        )
        umb.append_journal_event(
            stream="glm",
            event_type=events.GLM_LEASE_GRANTED,
            aggregate_id=request.lease_id,
            payload={
                "lease_id": request.lease_id,
                "module_id": request.module_id,
                "projected_usage_mb": projected_usage,
                "effective_budget_mb": effective_budget,
                "preempted_lease_ids": list(preempted),
            },
        )
        return decision

    def _release_replaced_lease_locked(self, module_id: str) -> None:
        lease_id = self._module_to_lease_id.get(str(module_id))
        if not lease_id:
            return
        active = self._leases_by_id.get(lease_id)
        if active is None:
            return
        if active.granted_vram_mb > 0:
            self.current_allocated_mb = max(0, self.current_allocated_mb - int(active.granted_vram_mb))
            self._reduce_snapshot_usage(int(active.granted_vram_mb))
        self.active_leases.pop(active.module_id, None)
        self._leases_by_id.pop(lease_id, None)
        self._module_to_lease_id.pop(active.module_id, None)

    def _increase_snapshot_usage(self, delta_mb: int) -> None:
        if self._latest_snapshot is None:
            return
        self._latest_snapshot = BudgetSnapshot(
            local_usage_mb=max(0, self._latest_snapshot.local_usage_mb + int(delta_mb)),
            local_budget_mb=self._latest_snapshot.local_budget_mb,
            shared_usage_mb=self._latest_snapshot.shared_usage_mb,
            shared_budget_mb=self._latest_snapshot.shared_budget_mb,
            sampled_at=time.time(),
        )

    def _reduce_snapshot_usage(self, delta_mb: int) -> None:
        if self._latest_snapshot is None:
            return
        self._latest_snapshot = BudgetSnapshot(
            local_usage_mb=max(0, self._latest_snapshot.local_usage_mb - int(delta_mb)),
            local_budget_mb=self._latest_snapshot.local_budget_mb,
            shared_usage_mb=self._latest_snapshot.shared_usage_mb,
            shared_budget_mb=self._latest_snapshot.shared_budget_mb,
            sampled_at=time.time(),
        )

    def _emergency_preempt(self, reason: str, *, drain_all: bool = False) -> None:
        with self._lock:
            leases = list(self._leases_by_id.values())
            adapters = dict(self._adapters)
            effective_budget = self._guard.effective_budget_mb(self._latest_snapshot)
            if not drain_all and self._get_wddm_current_usage() <= effective_budget:
                return
        for candidate in build_preemption_candidates(leases, adapters):
            reclaimed = self._preempt_candidate(candidate.lease)
            if reclaimed <= 0:
                continue
            with self._lock:
                if not drain_all and self._get_wddm_current_usage() <= effective_budget:
                    break
        logger.warning("GLM emergency preemption executed for reason=%s", reason)

    def _get_wddm_current_usage(self) -> int:
        if self._latest_snapshot is not None and int(self._latest_snapshot.local_usage_mb) > 0:
            return int(self._latest_snapshot.local_usage_mb)
        return int(self.current_allocated_mb) + int(self.envelope.WDDM_OVERHEAD_MB)


glm = GPULeaseManager()

__all__ = ["GPULeaseManager", "HardwareEnvelope", "glm"]
