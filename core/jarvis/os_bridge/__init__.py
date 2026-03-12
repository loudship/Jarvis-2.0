from __future__ import annotations

from importlib import import_module

__all__ = [
    "AffinityManager",
    "ForegroundAppContext",
    "ForegroundClassifier",
    "GlobalContextHook",
    "OSSymbiosisService",
    "PROCESS_POWER_THROTTLING_STATE_STRUCT",
    "PowerThrottlingState",
    "QoSPolicyDecision",
    "QoSController",
    "WorkerRegistration",
    "WorkloadRegistry",
    "affinity",
    "enable_efficiency_mode",
    "revert_mmcss",
    "set_mmcss_priority",
    "set_pro_audio_priority",
]

_EXPORT_MAP = {
    "AffinityManager": ("core.jarvis.os_bridge.affinity_manager", "AffinityManager"),
    "affinity": ("core.jarvis.os_bridge.affinity_manager", "affinity"),
    "ForegroundAppContext": ("core.jarvis.os_bridge.contracts", "ForegroundAppContext"),
    "QoSPolicyDecision": ("core.jarvis.os_bridge.contracts", "QoSPolicyDecision"),
    "WorkerRegistration": ("core.jarvis.os_bridge.contracts", "WorkerRegistration"),
    "ForegroundClassifier": ("core.jarvis.os_bridge.foreground_classifier", "ForegroundClassifier"),
    "GlobalContextHook": ("core.jarvis.os_bridge.context_hook", "GlobalContextHook"),
    "QoSController": ("core.jarvis.os_bridge.qos_controller", "QoSController"),
    "OSSymbiosisService": ("core.jarvis.os_bridge.symbiosis_service", "OSSymbiosisService"),
    "WorkloadRegistry": ("core.jarvis.os_bridge.workload_registry", "WorkloadRegistry"),
    "PROCESS_POWER_THROTTLING_STATE_STRUCT": ("core.jarvis.os_bridge.scheduler", "PROCESS_POWER_THROTTLING_STATE_STRUCT"),
    "PowerThrottlingState": ("core.jarvis.os_bridge.scheduler", "PowerThrottlingState"),
    "enable_efficiency_mode": ("core.jarvis.os_bridge.scheduler", "enable_efficiency_mode"),
    "revert_mmcss": ("core.jarvis.os_bridge.scheduler", "revert_mmcss"),
    "set_mmcss_priority": ("core.jarvis.os_bridge.scheduler", "set_mmcss_priority"),
    "set_pro_audio_priority": ("core.jarvis.os_bridge.scheduler", "set_pro_audio_priority"),
}


def __getattr__(name: str):
    if name not in _EXPORT_MAP:
        raise AttributeError(name)
    module_name, attr_name = _EXPORT_MAP[name]
    module = import_module(module_name)
    value = getattr(module, attr_name)
    globals()[name] = value
    return value
