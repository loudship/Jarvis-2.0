from __future__ import annotations

from dataclasses import dataclass

from core.jarvis.glm.contracts import ActiveLease, LeasePriority, ResidencyAdapter


@dataclass(frozen=True)
class PreemptionCandidate:
    lease: ActiveLease
    reclaimable_vram_mb: int
    resume_cost: int


def build_preemption_candidates(
    leases: list[ActiveLease],
    adapters: dict[str, ResidencyAdapter],
) -> list[PreemptionCandidate]:
    candidates: list[PreemptionCandidate] = []
    for lease in leases:
        if lease.request.priority != LeasePriority.BEST_EFFORT:
            continue
        reclaimable_vram = int(lease.granted_vram_mb or lease.request.requested_vram_mb)
        adapter = adapters.get(lease.module_id)
        if adapter is not None:
            try:
                reclaimable_vram = max(reclaimable_vram, int(adapter.reclaimable_vram_mb(lease.request.model_key)))
            except Exception:
                pass
        candidates.append(
            PreemptionCandidate(
                lease=lease,
                reclaimable_vram_mb=int(reclaimable_vram),
                resume_cost=int(lease.resume_cost),
            )
        )

    candidates.sort(
        key=lambda item: (
            -int(item.reclaimable_vram_mb),
            float(item.lease.last_used_at),
            int(item.resume_cost),
        )
    )
    return candidates

