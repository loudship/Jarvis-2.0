from __future__ import annotations

from importlib import import_module

__all__ = ["MemoryBusJournal", "UMB_Daemon", "UniversalMemoryBus", "umb"]

_EXPORT_MAP = {
    "MemoryBusJournal": ("core.jarvis.umb.journal", "MemoryBusJournal"),
    "UMB_Daemon": ("core.jarvis.umb.umb_daemon", "UMB_Daemon"),
    "UniversalMemoryBus": ("core.jarvis.umb.umb_daemon", "UniversalMemoryBus"),
    "umb": ("core.jarvis.umb.umb_daemon", "umb"),
}


def __getattr__(name: str):
    if name not in _EXPORT_MAP:
        raise AttributeError(name)
    module_name, attr_name = _EXPORT_MAP[name]
    module = import_module(module_name)
    value = getattr(module, attr_name)
    globals()[name] = value
    return value
