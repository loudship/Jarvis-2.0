from __future__ import annotations

import sys

from PyQt6.QtWidgets import QApplication

from core.jarvis.ui.main_window import JarvisMainWindow
from core.jarvis.ui.theme import apply_cosy_space_theme
from core.jarvis.umb.umb_daemon import ensure_lore_services_started, ensure_sensory_services_started


MatrixWindow = JarvisMainWindow


def main() -> int:
    app = QApplication.instance()
    owns_app = app is None
    if app is None:
        app = QApplication(sys.argv)
    app.setApplicationName("Jarvis Matrix Dashboard")
    apply_cosy_space_theme(app)
    ensure_lore_services_started()
    ensure_sensory_services_started()

    window = JarvisMainWindow()
    window.show()

    if owns_app:
        return app.exec()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

