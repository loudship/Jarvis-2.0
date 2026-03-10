import importlib.util
import logging
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from core.jarvis.interface.qt_bridge import install_qt_compat_shim

logger = logging.getLogger("Plugin_Matrix")


class PluginManager:
    """
    V4 Dynamic Tool Injector.
    Scans plugin directories and hot-loads Python modules into the active matrix.
    """

    def __init__(self, plugin_dirs: Optional[List[str]] = None):
        if plugin_dirs is None:
            plugin_dirs = ["C:/Jarvis/plugins/core", "C:/Jarvis/plugins/community"]
        self.plugin_dirs = [Path(directory) for directory in plugin_dirs]
        self.active_plugins: Dict[str, Any] = {}
        self.commands: Dict[str, Callable] = {}

    def load_all_plugins(self) -> int:
        """Flushes existing plugins and dynamically recompiles them from disk."""
        self.active_plugins.clear()
        self.commands.clear()
        count = 0

        qt_ready = install_qt_compat_shim()
        if qt_ready:
            logger.debug("Plugin matrix: Qt compatibility shim active.")
        else:
            logger.debug("Plugin matrix: Qt compatibility shim unavailable.")

        for plugin_dir in self.plugin_dirs:
            if not plugin_dir.exists():
                continue

            for file in plugin_dir.glob("*.py"):
                if file.name.startswith("__"):
                    continue

                module_name = file.stem
                unique_name = f"jarvis_plugin_{module_name}"

                try:
                    spec = importlib.util.spec_from_file_location(unique_name, str(file))
                    if spec and spec.loader:
                        module = importlib.util.module_from_spec(spec)
                        spec.loader.exec_module(module)

                        self.active_plugins[module_name] = module

                        # If plugin exposes register_commands, merge into command matrix.
                        if hasattr(module, "register_commands"):
                            commands = module.register_commands()
                            if isinstance(commands, dict):
                                self.commands.update(commands)

                        count += 1
                        logger.debug("Hot-loaded plugin: %s", module_name)
                except Exception as exc:
                    logger.error("Failed to load plugin %s: %s", module_name, exc)

        logger.info("Plugin Matrix synchronized. %s modules active.", count)
        return count

    def execute_command(self, command_name: str, *args, **kwargs) -> str:
        if command_name in self.commands:
            try:
                return str(self.commands[command_name](*args, **kwargs))
            except Exception as exc:
                return f"[PLUGIN FAULT]: {exc}"
        return f"Command '{command_name}' not recognized by the Plugin Matrix."


# Global Singleton
plugins = PluginManager()

__all__ = ["PluginManager", "plugins"]
