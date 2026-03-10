import logging
from dataclasses import dataclass

from core.jarvis.umb.umb_daemon import umb

# Setup clinical, dark-terminal logging
logging.basicConfig(level=logging.INFO, format='[%(asctime)s] [GLM-ARBITER] %(message)s')
logger = logging.getLogger("VRAM_Arbiter")


@dataclass
class HardwareEnvelope:
    TOTAL_VRAM_MB: int = 12288      # RTX 5070 Physical
    WDDM_OVERHEAD_MB: int = 800     # Minimum OS reservation
    SAFE_BUDGET_MB: int = 11488     # Absolute ceiling before paging thrash


class GPULeaseManager:
    """
    Centralized Resource Governance Triad: GLM Node.
    Prevents WDDM soft-OOM thrashing by acting as the sole authority for VRAM allocation.
    """

    def __init__(self):
        self.envelope = HardwareEnvelope()
        self.active_leases = {}
        self.current_allocated_mb = 0

    def _get_wddm_current_usage(self) -> int:
        # TODO: Ctypes wrapper for DXGI QueryVideoMemoryInfo goes here.
        # For now, we rely on strict internal accounting to simulate usage.
        return self.current_allocated_mb + self.envelope.WDDM_OVERHEAD_MB

    def request_lease(self, module_id: str, requested_mb: int, priority: str = "besteffort") -> bool:
        """
        Priority levels: 'realtime' (Elysium Audio), 'batch' (Genesis Indexing)
        """
        projected_usage = self._get_wddm_current_usage() + requested_mb

        if projected_usage > self.envelope.SAFE_BUDGET_MB:
            logger.warning(
                "Lease DENIED: %s. Projected %sMB exceeds safe WDDM budget of %sMB.",
                module_id,
                projected_usage,
                self.envelope.SAFE_BUDGET_MB,
            )
            umb.log_event(
                "GLM_LEASE_DENIED",
                {
                    "module_id": module_id,
                    "requested_mb": int(requested_mb),
                    "projected_usage_mb": int(projected_usage),
                    "safe_budget_mb": int(self.envelope.SAFE_BUDGET_MB),
                    "priority": str(priority),
                },
            )

            if priority == "realtime":
                self._trigger_eviction(required_mb=requested_mb)
                return self._evaluate_grant(module_id, requested_mb)

            return False

        return self._evaluate_grant(module_id, requested_mb)

    def _evaluate_grant(self, module_id: str, requested_mb: int) -> bool:
        if self._get_wddm_current_usage() + requested_mb <= self.envelope.SAFE_BUDGET_MB:
            self.active_leases[module_id] = requested_mb
            self.current_allocated_mb += requested_mb
            logger.info(
                "Lease GRANTED: %s for %sMB. Total Allocated: %sMB.",
                module_id,
                requested_mb,
                self.current_allocated_mb,
            )
            umb.log_event(
                "GLM_LEASE_GRANTED",
                {
                    "module_id": module_id,
                    "requested_mb": int(requested_mb),
                    "total_allocated_mb": int(self.current_allocated_mb),
                },
            )
            return True
        return False

    def release_lease(self, module_id: str):
        if module_id in self.active_leases:
            freed_mb = self.active_leases.pop(module_id)
            self.current_allocated_mb -= freed_mb
            logger.info(
                "Lease RELEASED: %s. Freed %sMB. Total Allocated: %sMB.",
                module_id,
                freed_mb,
                self.current_allocated_mb,
            )
            umb.log_event(
                "GLM_LEASE_RELEASED",
                {
                    "module_id": module_id,
                    "freed_mb": int(freed_mb),
                    "total_allocated_mb": int(self.current_allocated_mb),
                },
            )

    def _trigger_eviction(self, required_mb: int):
        """
        Forces background models (e.g., visual diffusion or embedding models)
        to CPU/RAM to make way for 'realtime' QoS lanes.
        """
        logger.warning("WDDM Paging Imminent. Triggering Tier-B Eviction Protocol.")
        umb.log_event(
            "GLM_EVICTION_TRIGGERED",
            {
                "required_mb": int(required_mb),
                "current_allocated_mb": int(self.current_allocated_mb),
                "safe_budget_mb": int(self.envelope.SAFE_BUDGET_MB),
            },
        )
        # Logic to message inference_manager to unload FLUX.1 or switch to CPU


# Global Singleton for the Orchestrator
glm = GPULeaseManager()
