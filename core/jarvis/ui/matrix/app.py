from __future__ import annotations

import sys

from PyQt6.QtWidgets import QApplication

from core.jarvis.ui.matrix.main_window import MatrixWindow
from core.jarvis.ui.matrix.theme import COSY_SPACE_STYLESHEET


def main() -> int:
    app = QApplication.instance()
    owns_app = app is None
    if app is None:
        app = QApplication(sys.argv)
    app.setApplicationName("Jarvis Matrix Dashboard")
    app.setStyleSheet(COSY_SPACE_STYLESHEET)

    window = MatrixWindow()
    window.show()

    if owns_app:
        return app.exec()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
