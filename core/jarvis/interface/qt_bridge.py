import logging
import sys
import types
from typing import Optional

logger = logging.getLogger("Qt_Bridge")


def install_qt_compat_shim(force: bool = False) -> bool:
    """
    Provides a PyQt6 namespace backed by PySide6 modules.

    This allows plugins authored for PyQt6 imports (PyQt6.QtCore/QtGui/QtWidgets)
    to run when only PySide6 is installed.
    """
    if not force:
        # If real PyQt6 exists, prefer native package.
        try:
            __import__("PyQt6")
            return True
        except Exception:
            pass

    try:
        from PySide6 import QtCore, QtGui, QtWidgets
    except Exception as exc:
        logger.debug("Qt bridge unavailable (PySide6 missing): %s", exc)
        return False

    # PyQt6 compatibility aliases expected by many plugins.
    if not hasattr(QtCore, "pyqtSignal"):
        QtCore.pyqtSignal = QtCore.Signal  # type: ignore[attr-defined]
    if not hasattr(QtCore, "pyqtSlot"):
        QtCore.pyqtSlot = QtCore.Slot  # type: ignore[attr-defined]
    if not hasattr(QtCore, "pyqtProperty"):
        QtCore.pyqtProperty = QtCore.Property  # type: ignore[attr-defined]

    pyqt6_pkg: Optional[types.ModuleType] = sys.modules.get("PyQt6")
    if pyqt6_pkg is None or force:
        pyqt6_pkg = types.ModuleType("PyQt6")
        pyqt6_pkg.__path__ = []  # type: ignore[attr-defined]
        pyqt6_pkg.__jarvis_qt_bridge__ = True  # type: ignore[attr-defined]

    pyqt6_pkg.QtCore = QtCore  # type: ignore[attr-defined]
    pyqt6_pkg.QtGui = QtGui  # type: ignore[attr-defined]
    pyqt6_pkg.QtWidgets = QtWidgets  # type: ignore[attr-defined]

    sys.modules["PyQt6"] = pyqt6_pkg
    sys.modules["PyQt6.QtCore"] = QtCore
    sys.modules["PyQt6.QtGui"] = QtGui
    sys.modules["PyQt6.QtWidgets"] = QtWidgets

    logger.debug("Qt compatibility shim active (PyQt6 -> PySide6).")
    return True


__all__ = ["install_qt_compat_shim"]
