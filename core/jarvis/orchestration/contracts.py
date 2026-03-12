from __future__ import annotations

import os
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Mapping, Protocol


class WorkerState(str, Enum):
    STARTING = "starting"
    IDLE = "idle"
    BUSY = "busy"
    STOPPED = "stopped"
    FAILED = "failed"


class WorkerCommand(str, Enum):
    EXECUTE = "execute"
    STOP = "stop"


class WorkerEventKind(str, Enum):
    CONTROL = "control"
    JOURNAL = "journal"
    PIPELINE_RESULT = "pipeline_result"


@dataclass(frozen=True)
class WorkerExecutionRequest:
    request_id: str
    execution_id: str
    ui_session_id: str
    node_payload: dict[str, Any]
    resolved_inputs: list[dict[str, Any]]
    cache_root: str
    timeout_sec: int
    submitted_at: float = field(default_factory=time.time)


@dataclass(frozen=True)
class WorkerExecutionResult:
    request_id: str
    worker_id: str
    payload: dict[str, Any] | None
    process_exitcode: int | None = 0
    emitted_at: float = field(default_factory=time.time)


@dataclass(frozen=True)
class WorkerControlEvent:
    worker_id: str
    pid: int
    state: WorkerState
    request_id: str = ""
    role: str = "dag_worker"
    timestamp: float = field(default_factory=time.time)


@dataclass(frozen=True)
class WorkerEventEnvelope:
    kind: WorkerEventKind
    worker_id: str
    payload: Mapping[str, Any]
    emitted_at: float = field(default_factory=time.time)


@dataclass
class WorkerDescriptor:
    worker_id: str
    worker_index: int
    pid: int = 0
    state: WorkerState = WorkerState.STARTING
    active_request_id: str = ""
    started_at: float = field(default_factory=time.time)
    last_event_at: float = field(default_factory=time.time)


class PipelineResultSink(Protocol):
    def append_pipeline_result(
        self,
        execution_id: str,
        ui_session_id: str,
        node_id: str,
        output_port_id: str,
        payload_type: str,
        file_path: str,
        *,
        summary: str = "",
        metadata: Any | None = None,
        timestamp: float | None = None,
    ) -> None: ...


class WorkerPoolLike(Protocol):
    def start(self) -> None: ...

    def stop(self, timeout_s: float = 5.0) -> None: ...

    def execute_node(
        self,
        *,
        execution_id: str,
        ui_session_id: str,
        node_payload: dict[str, Any],
        resolved_inputs: list[dict[str, Any]],
        timeout_sec: int,
        cache_root: str,
        request_id: str,
    ) -> dict[str, Any] | None: ...

    def cancel(self, request_id: str, reason: str = "cancelled") -> bool: ...

    def describe_request(self, request_id: str) -> dict[str, Any]: ...


def default_pool_size(logical_processors: int | None = None) -> int:
    total = max(1, int(logical_processors if logical_processors is not None else (os.cpu_count() or 1)))
    ccd1_logical = max(1, total // 2)
    baseline = max(1, ccd1_logical // 4)
    return max(2, min(4, baseline))


__all__ = [
    "PipelineResultSink",
    "WorkerCommand",
    "WorkerControlEvent",
    "WorkerDescriptor",
    "WorkerEventEnvelope",
    "WorkerEventKind",
    "WorkerExecutionRequest",
    "WorkerExecutionResult",
    "WorkerPoolLike",
    "WorkerState",
    "default_pool_size",
]
