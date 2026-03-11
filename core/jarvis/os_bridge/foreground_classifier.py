from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from core.jarvis.os_bridge.contracts import ForegroundAppContext

HEAVY_3D_PROFILES: dict[str, tuple[str, bool]] = {
    "blender.exe": ("dcc_3d", True),
    "maya.exe": ("dcc_3d", True),
    "3dsmax.exe": ("dcc_3d", True),
    "houdini.exe": ("dcc_3d", True),
    "unrealeditor.exe": ("editor_3d", True),
    "uefn.exe": ("editor_3d", True),
    "unity.exe": ("editor_3d", True),
    "godot.exe": ("editor_3d", True),
    "substancepainter.exe": ("dcc_3d", True),
    "zbrush.exe": ("dcc_3d", True),
    "eldenring.exe": ("game_3d", True),
    "cyberpunk2077.exe": ("game_3d", True),
    "hl2.exe": ("game_3d", True),
}

HEAVY_3D_TOKENS = (
    "unreal",
    "unity",
    "blender",
    "maya",
    "3dsmax",
    "houdini",
    "substance",
    "zbrush",
)


class ForegroundClassifier:
    def classify(self, context: ForegroundAppContext) -> ForegroundAppContext:
        exe_name = str(context.exe_name or "").strip().lower()
        exe_path = str(context.exe_path or "").strip().lower()

        profile, heavy_3d = HEAVY_3D_PROFILES.get(exe_name, ("desktop", False))
        if not heavy_3d:
            file_name = Path(exe_path).name.lower() if exe_path else exe_name
            heavy_3d = any(token in exe_name or token in file_name or token in exe_path for token in HEAVY_3D_TOKENS)
            profile = "editor_3d" if heavy_3d else "desktop"

        return replace(context, profile=profile, heavy_3d=heavy_3d)

