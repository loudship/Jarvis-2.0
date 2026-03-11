from __future__ import annotations

__all__ = ["MatrixWindow", "main"]


def __getattr__(name: str):
    if name == "MatrixWindow":
        from core.jarvis.ui.matrix.main_window import MatrixWindow

        return MatrixWindow
    if name == "main":
        from core.jarvis.ui.matrix.app import main

        return main
    raise AttributeError(name)
