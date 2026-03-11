from __future__ import annotations

from core.jarvis.glm.contracts import BudgetSnapshot


class BudgetGuard:
    def __init__(
        self,
        *,
        safe_budget_mb: int = 11488,
        reserve_headroom_mb: int = 512,
        shared_pressure_mb: int = 500,
    ) -> None:
        self.safe_budget_mb = int(safe_budget_mb)
        self.reserve_headroom_mb = int(reserve_headroom_mb)
        self.shared_pressure_mb = int(shared_pressure_mb)

    def effective_budget_mb(self, snapshot: BudgetSnapshot | None) -> int:
        if snapshot is None or int(snapshot.local_budget_mb) <= 0:
            return int(self.safe_budget_mb)
        wddm_budget = max(0, int(snapshot.local_budget_mb) - int(self.reserve_headroom_mb))
        return min(int(self.safe_budget_mb), wddm_budget)

    def projected_usage_mb(self, current_usage_mb: int, requested_vram_mb: int) -> int:
        return max(0, int(current_usage_mb)) + max(0, int(requested_vram_mb))

    def is_illegal(self, projected_usage_mb: int, snapshot: BudgetSnapshot | None) -> bool:
        return int(projected_usage_mb) > self.effective_budget_mb(snapshot)

    def shared_pressure_active(self, snapshot: BudgetSnapshot | None) -> bool:
        return snapshot is not None and int(snapshot.shared_usage_mb) > int(self.shared_pressure_mb)

