from __future__ import annotations

from importlib import import_module

__all__ = [
    "BudgetSnapshot",
    "GPULeaseManager",
    "InferenceRouter",
    "LeaseDecision",
    "LeasePriority",
    "LeaseRequest",
    "LeaseState",
    "LocalInferenceRouter",
    "ModelResidency",
    "ResidencyAdapter",
    "WDDMWatchdog",
    "glm",
    "router",
]

_EXPORT_MAP = {
    "BudgetSnapshot": ("core.jarvis.glm.contracts", "BudgetSnapshot"),
    "LeaseDecision": ("core.jarvis.glm.contracts", "LeaseDecision"),
    "LeasePriority": ("core.jarvis.glm.contracts", "LeasePriority"),
    "LeaseRequest": ("core.jarvis.glm.contracts", "LeaseRequest"),
    "LeaseState": ("core.jarvis.glm.contracts", "LeaseState"),
    "ResidencyAdapter": ("core.jarvis.glm.contracts", "ResidencyAdapter"),
    "GPULeaseManager": ("core.jarvis.glm.lease_manager", "GPULeaseManager"),
    "glm": ("core.jarvis.glm.lease_manager", "glm"),
    "InferenceRouter": ("core.jarvis.glm.inference_router", "InferenceRouter"),
    "LocalInferenceRouter": ("core.jarvis.glm.inference_router", "LocalInferenceRouter"),
    "ModelResidency": ("core.jarvis.glm.inference_router", "ModelResidency"),
    "router": ("core.jarvis.glm.inference_router", "router"),
    "WDDMWatchdog": ("core.jarvis.glm.wddm_watchdog", "WDDMWatchdog"),
}


def __getattr__(name: str):
    if name not in _EXPORT_MAP:
        raise AttributeError(name)
    module_name, attr_name = _EXPORT_MAP[name]
    module = import_module(module_name)
    value = getattr(module, attr_name)
    globals()[name] = value
    return value
