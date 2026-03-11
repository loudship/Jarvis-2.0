from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from core.jarvis.plugins.base import (
    BaseNodePlugin,
    PluginConfigField,
    PluginExecutionContext,
    PluginExecutionResult,
    PluginPortSpec,
)

SUPPORTED_TEXT_SUFFIXES = {".md", ".pdf", ".txt"}


class LibrarianContextRefreshNodePlugin(BaseNodePlugin):
    template_id = "librarian_context_refresh"
    title = "Librarian Context Refresh"
    accent = "#58D5E0"
    default_size = (250.0, 150.0)
    description = "Scans the local workspace for changed lore files and emits an indexing manifest."
    sort_order = 18

    executor_kind = "workspace_refresh"
    device_preference = "cpu"
    timeout_sec = 180

    input_ports = ()
    output_ports = (PluginPortSpec("manifest", "Manifest", "output", "json", required=True),)
    default_config = {
        "workspace_root": "C:/Jarvis/workspace",
        "recursive": True,
        "max_files": 256,
    }
    config_fields = (
        PluginConfigField(
            "workspace_root",
            "Workspace Root",
            "text",
            default="C:/Jarvis/workspace",
            placeholder="C:/Jarvis/workspace",
            help_text="Local workspace path scanned for modified files.",
        ),
        PluginConfigField(
            "recursive",
            "Recursive Scan",
            "bool",
            default=True,
            help_text="Include nested files under the workspace root.",
        ),
        PluginConfigField(
            "max_files",
            "Max Files",
            "int",
            default=256,
            minimum=1,
            maximum=4096,
            step=1,
            help_text="Safety cap for one refresh pass.",
        ),
    )

    def execute(self, context: PluginExecutionContext) -> PluginExecutionResult:
        config = self.resolve_config(context.config)
        workspace_root = Path(str(config.get("workspace_root") or "C:/Jarvis/workspace")).expanduser()
        recursive = bool(config.get("recursive", True))
        max_files = max(1, int(config.get("max_files", 256) or 256))

        workspace_root.mkdir(parents=True, exist_ok=True)
        snapshot_path = self._snapshot_path(context, workspace_root)
        previous_snapshot = self._load_snapshot(snapshot_path)
        current_snapshot = self._build_snapshot(workspace_root, recursive=recursive, max_files=max_files)

        changed_files: list[str] = []
        deleted_files: list[str] = []
        for path_key, metadata in current_snapshot.items():
            if previous_snapshot.get(path_key) != metadata:
                changed_files.append(path_key)
        for path_key in previous_snapshot:
            if path_key not in current_snapshot:
                deleted_files.append(path_key)

        snapshot_path.write_text(json.dumps(current_snapshot, indent=2, ensure_ascii=False), encoding="utf-8")

        manifest = {
            "workspace_root": workspace_root.resolve().as_posix(),
            "changed_files": changed_files,
            "deleted_files": deleted_files,
            "scanned_files": len(current_snapshot),
            "snapshot_path": snapshot_path.resolve().as_posix(),
            "event": "librarian_context_refresh",
        }
        summary = (
            f"Context refresh detected {len(changed_files)} changed and {len(deleted_files)} deleted file(s) "
            f"across {len(current_snapshot)} tracked workspace artifact(s)."
        )
        outputs = [
            context.write_artifact(
                "manifest",
                manifest,
                "json",
                summary=summary,
                metadata={
                    "kind": "librarian_context_refresh",
                    "workspace_root": manifest["workspace_root"],
                    "scanned_files": int(manifest["scanned_files"]),
                },
            )
        ]
        return PluginExecutionResult(outputs=outputs, summary=summary, metadata={"manifest": manifest})

    @staticmethod
    def _snapshot_path(context: PluginExecutionContext, workspace_root: Path) -> Path:
        snapshots_root = context.cache.root / "_anticipatory"
        snapshots_root.mkdir(parents=True, exist_ok=True)
        key = hashlib.sha256(workspace_root.resolve().as_posix().encode("utf-8")).hexdigest()[:16]
        return snapshots_root / f"librarian_context_refresh_{key}.json"

    @staticmethod
    def _load_snapshot(snapshot_path: Path) -> dict[str, dict[str, Any]]:
        if not snapshot_path.exists():
            return {}
        try:
            raw = json.loads(snapshot_path.read_text(encoding="utf-8"))
        except Exception:
            return {}
        return raw if isinstance(raw, dict) else {}

    @staticmethod
    def _build_snapshot(workspace_root: Path, *, recursive: bool, max_files: int) -> dict[str, dict[str, Any]]:
        iterator = workspace_root.rglob("*") if recursive else workspace_root.glob("*")
        snapshot: dict[str, dict[str, Any]] = {}
        for path in iterator:
            if len(snapshot) >= max_files:
                break
            if not path.is_file():
                continue
            if path.suffix.lower() not in SUPPORTED_TEXT_SUFFIXES:
                continue
            try:
                stat = path.stat()
            except OSError:
                continue
            snapshot[path.resolve().as_posix()] = {
                "size": int(stat.st_size),
                "mtime_ns": int(getattr(stat, "st_mtime_ns", int(stat.st_mtime * 1_000_000_000))),
            }
        return snapshot


__all__ = ["LibrarianContextRefreshNodePlugin"]
