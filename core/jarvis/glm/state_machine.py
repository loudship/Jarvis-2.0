from __future__ import annotations

from core.jarvis.glm.contracts import LeaseState

ALLOWED_TRANSITIONS: dict[LeaseState, set[LeaseState]] = {
    LeaseState.REQUESTED: {LeaseState.PREEMPTING, LeaseState.GPU_RESIDENT, LeaseState.GRANTED, LeaseState.DENIED},
    LeaseState.PREEMPTING: {LeaseState.HOST_RESIDENT, LeaseState.UNLOADING, LeaseState.RESAMPLING, LeaseState.DENIED},
    LeaseState.HOST_RESIDENT: {LeaseState.RESAMPLING, LeaseState.RELEASED},
    LeaseState.UNLOADING: {LeaseState.RESAMPLING, LeaseState.RELEASED},
    LeaseState.RESAMPLING: {LeaseState.GPU_RESIDENT, LeaseState.GRANTED, LeaseState.DENIED},
    LeaseState.GPU_RESIDENT: {LeaseState.GRANTED, LeaseState.RELEASED},
    LeaseState.GRANTED: {LeaseState.PREEMPTING, LeaseState.HOST_RESIDENT, LeaseState.UNLOADING, LeaseState.RELEASED},
    LeaseState.DENIED: set(),
    LeaseState.RELEASED: set(),
}


class LeaseStateMachine:
    def transition(self, current: LeaseState, target: LeaseState) -> LeaseState:
        if target == current:
            return current
        allowed = ALLOWED_TRANSITIONS.get(current, set())
        if target not in allowed:
            raise ValueError(f"Illegal GLM transition: {current.value} -> {target.value}")
        return target

