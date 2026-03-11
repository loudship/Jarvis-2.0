from __future__ import annotations

from importlib import import_module

__all__ = [
    "AnticipatoryEngine",
    "PipelineResultSink",
    "WorkerCommand",
    "WorkerControlEvent",
    "WorkerDescriptor",
    "WorkerEventEnvelope",
    "WorkerEventKind",
    "WorkerExecutionRequest",
    "WorkerExecutionResult",
    "WorkerPool",
    "WorkerPoolLike",
    "WorkerState",
    "default_pool_size",
    "get_shared_worker_pool",
]

_EXPORT_MAP = {
    "PipelineResultSink": ("core.jarvis.orchestration.contracts", "PipelineResultSink"),
    "WorkerCommand": ("core.jarvis.orchestration.contracts", "WorkerCommand"),
    "WorkerControlEvent": ("core.jarvis.orchestration.contracts", "WorkerControlEvent"),
    "WorkerDescriptor": ("core.jarvis.orchestration.contracts", "WorkerDescriptor"),
    "WorkerEventEnvelope": ("core.jarvis.orchestration.contracts", "WorkerEventEnvelope"),
    "WorkerEventKind": ("core.jarvis.orchestration.contracts", "WorkerEventKind"),
    "WorkerExecutionRequest": ("core.jarvis.orchestration.contracts", "WorkerExecutionRequest"),
    "WorkerExecutionResult": ("core.jarvis.orchestration.contracts", "WorkerExecutionResult"),
    "WorkerPoolLike": ("core.jarvis.orchestration.contracts", "WorkerPoolLike"),
    "WorkerState": ("core.jarvis.orchestration.contracts", "WorkerState"),
    "default_pool_size": ("core.jarvis.orchestration.contracts", "default_pool_size"),
    "WorkerPool": ("core.jarvis.orchestration.worker_pool", "WorkerPool"),
    "get_shared_worker_pool": ("core.jarvis.orchestration.worker_pool", "get_shared_worker_pool"),
    "AnticipatoryEngine": ("core.jarvis.orchestration.anticipatory_engine", "AnticipatoryEngine"),
}


def __getattr__(name: str):
    if name not in _EXPORT_MAP:
        raise AttributeError(name)
    module_name, attr_name = _EXPORT_MAP[name]
    module = import_module(module_name)
    value = getattr(module, attr_name)
    globals()[name] = value
    return value
