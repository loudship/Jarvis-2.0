"""Genesis UI bridge components."""

from core.jarvis.interface.telemetry_bridge import TelemetryWatcher


def __getattr__(name):
    if name in {"GenesisWidget", "GenesisWindow", "CommandDrawer"}:
        from core.jarvis.interface.genesis_frame import CommandDrawer, GenesisWidget, GenesisWindow

        mapping = {
            "GenesisWidget": GenesisWidget,
            "GenesisWindow": GenesisWindow,
            "CommandDrawer": CommandDrawer,
        }
        return mapping[name]
    if name == "JarvisShell":
        from core.jarvis.interface.jarvis_shell import JarvisShell

        return JarvisShell
    if name == "SystemMatrixWidget":
        from core.jarvis.interface.system_matrix import SystemMatrixWidget

        return SystemMatrixWidget
    if name == "LoreArchiveWidget":
        from core.jarvis.interface.lore_archive import LoreArchiveWidget

        return LoreArchiveWidget
    raise AttributeError(name)


__all__ = [
    "CommandDrawer",
    "GenesisWidget",
    "GenesisWindow",
    "JarvisShell",
    "LoreArchiveWidget",
    "SystemMatrixWidget",
    "TelemetryWatcher",
]

