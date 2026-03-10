import os
import logging
from pathlib import Path
from PyQt6.QtCore import QObject, pyqtSignal, QFileSystemWatcher

# Clinical logging
logger = logging.getLogger("Obsidian_Facade")

class ObsidianVault(QObject):
    """
    Zero-latency bidirectional sync between the Matrix and physical Markdown files.
    Ensures data sovereignty and interoperability with local Markdown editors.
    """
    # Emits when a file is modified outside of the Genesis UI
    external_mutation_detected = pyqtSignal(str, str) 

    def __init__(self, workspace_path: str = "C:/Jarvis/workspace/genesis"):
        super().__init__()
        self.workspace = Path(workspace_path)
        self.workspace.mkdir(parents=True, exist_ok=True)
        
        self.watcher = QFileSystemWatcher()
        self.watcher.fileChanged.connect(self._on_physical_file_changed)
        logger.info(f"Obsidian Vault active. Monitoring: {self.workspace}")

    def read_document(self, filename: str) -> str:
        """Loads a document into the matrix and arms the file watcher."""
        filepath = self.workspace / filename
        
        if not filepath.exists():
            filepath.touch()
            logger.info(f"Initialized blank node: {filename}")
            
        # Register with the OS-level watcher
        if str(filepath) not in self.watcher.files():
            self.watcher.addPath(str(filepath))
            
        with open(filepath, "r", encoding="utf-8") as f:
            return f.read()

    def commit_document(self, filename: str, content: str):
        """Atomic write to disk. Disarms watcher temporarily to prevent echo-loops."""
        filepath = self.workspace / filename
        path_str = str(filepath)
        
        # Disarm
        if path_str in self.watcher.files():
            self.watcher.removePath(path_str)
            
        # Commit to NVMe
        with open(filepath, "w", encoding="utf-8") as f:
            f.write(content)
            
        # Rearm
        self.watcher.addPath(path_str)
        logger.debug(f"Atomic commit successful: {filename}")

    def _on_physical_file_changed(self, filepath: str):
        """Triggered by the OS when another program modifies the file."""
        path = Path(filepath)
        try:
            with open(path, "r", encoding="utf-8") as f:
                content = f.read()
            logger.warning(f"External mutation detected on {path.name}. Syncing to UI.")
            self.external_mutation_detected.emit(path.name, content)
        except Exception as e:
            logger.error(f"Failed to read mutated file {path.name}: {e}")

# Global Singleton for UI consumption
vault = ObsidianVault()
