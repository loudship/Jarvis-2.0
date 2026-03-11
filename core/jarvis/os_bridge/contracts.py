from __future__ import annotations

import time
from dataclasses import dataclass, field

from core.jarvis.glm.contracts import LeasePriority


@dataclass(frozen=True)
class ForegroundAppContext:
    hwnd: int
    pid: int
    exe_path: str
    exe_name: str
    window_title: str
    profile: str
    heavy_3d: bool
    detected_at: float = field(default_factory=time.time)


@dataclass(frozen=True)
class QoSPolicyDecision:
    pid: int
    tid: int | None
    role: str
    ecoqos_enabled: bool
    memory_priority: int | None
    background_lane: bool
    reason: str
    applied_at: float = field(default_factory=time.time)


@dataclass(frozen=True)
class WorkerRegistration:
    module_id: str
    pid: int
    tid: int | None
    role: str
    priority: LeasePriority
    registered_at: float = field(default_factory=time.time)

