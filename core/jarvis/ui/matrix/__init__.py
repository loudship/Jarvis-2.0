from __future__ import annotations

__all__ = ["MatrixUmbWebSocketBridge", "MatrixWindow", "main", "matrix_umb_bridge"]


def __getattr__(name: str):
    if name == "MatrixUmbWebSocketBridge":
        from core.jarvis.ui.matrix.umb_websocket_bridge import MatrixUmbWebSocketBridge

        return MatrixUmbWebSocketBridge
    if name == "MatrixWindow":
        from core.jarvis.ui.matrix.main_window import MatrixWindow

        return MatrixWindow
    if name == "matrix_umb_bridge":
        from core.jarvis.ui.matrix.umb_websocket_bridge import matrix_umb_bridge

        return matrix_umb_bridge
    if name == "main":
        from core.jarvis.ui.matrix.app import main

        return main
    raise AttributeError(name)
