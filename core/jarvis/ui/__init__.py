from __future__ import annotations

__all__ = ["COSY_SPACE_STYLESHEET", "JarvisMainWindow", "apply_cosy_space_theme"]


def __getattr__(name: str):
    if name == "JarvisMainWindow":
        from core.jarvis.ui.main_window import JarvisMainWindow

        return JarvisMainWindow
    if name in {"COSY_SPACE_STYLESHEET", "apply_cosy_space_theme"}:
        from core.jarvis.ui.theme import COSY_SPACE_STYLESHEET, apply_cosy_space_theme

        return {"COSY_SPACE_STYLESHEET": COSY_SPACE_STYLESHEET, "apply_cosy_space_theme": apply_cosy_space_theme}[name]
    raise AttributeError(name)
