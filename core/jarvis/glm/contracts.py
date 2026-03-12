from __future__ import annotations

import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Mapping, Protocol


class LeasePriority(str, Enum):
    REALTIME = "realtime"
    INTERACTIVE = "interactive"
    BEST_EFFORT = "besteffort"

    @classmethod
    def coerce(cls, value: str | "LeasePriority" | None) -> "LeasePriority":
        if isinstance(value, cls):
            return value
        normalized = str(value or cls.BEST_EFFORT.value).strip().lower()
        for member in cls:
            if member.value == normalized:
                return member
        return cls.BEST_EFFORT


class LeaseState(str, Enum):
    REQUESTED = "requested"
    PREEMPTING = "preempting"
    HOST_RESIDENT = "host_resident"
    UNLOADING = "unloading"
    RESAMPLING = "resampling"
    GPU_RESIDENT = "gpu_resident"
    GRANTED = "granted"
    DENIED = "denied"
    RELEASED = "released"


@dataclass(frozen=True)
class LeaseRequest:
    lease_id: str
    module_id: str
    model_key: str
    backend: str
    priority: LeasePriority
    requested_vram_mb: int
    requested_host_ram_mb: int
    can_offload_to_host: bool
    requested_at: float = field(default_factory=time.time)
    deadline_ms: int = 50


@dataclass(frozen=True)
class LeaseDecision:
    lease_id: str
    state: LeaseState
    granted: bool
    reason: str
    effective_budget_mb: int
    projected_usage_mb: int
    preempted_lease_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class BudgetSnapshot:
    local_usage_mb: int
    local_budget_mb: int
    shared_usage_mb: int
    shared_budget_mb: int
    sampled_at: float = field(default_factory=time.time)

    def as_dict(self) -> dict[str, float | int]:
        return {
            "local_usage_mb": int(self.local_usage_mb),
            "local_budget_mb": int(self.local_budget_mb),
            "shared_usage_mb": int(self.shared_usage_mb),
            "shared_budget_mb": int(self.shared_budget_mb),
            "timestamp": float(self.sampled_at),
        }


class ResidencyAdapter(Protocol):
    def snapshot_state(self, model_key: str) -> dict[str, Any]: ...

    def offload_to_host(self, model_key: str) -> bool: ...

    def unload_from_gpu(self, model_key: str) -> bool: ...

    def reload_to_gpu(self, model_key: str) -> bool: ...

    def reclaimable_vram_mb(self, model_key: str) -> int: ...


@dataclass
class ActiveLease:
    request: LeaseRequest
    state: LeaseState = LeaseState.REQUESTED
    granted_vram_mb: int = 0
    host_ram_reserved_mb: int = 0
    last_used_at: float = field(default_factory=time.time)
    resume_cost: int = 0
    offload_snapshot: Mapping[str, Any] | None = None

    @property
    def lease_id(self) -> str:
        return self.request.lease_id

    @property
    def module_id(self) -> str:
        return self.request.module_id

