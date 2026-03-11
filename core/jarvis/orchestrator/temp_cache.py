from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

DEFAULT_CACHE_ROOT = Path("C:/Jarvis/data/pipeline_cache")


class TempCache:
    def __init__(self, root: str | Path = DEFAULT_CACHE_ROOT):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def execution_dir(self, execution_id: str) -> Path:
        path = self.root / execution_id
        path.mkdir(parents=True, exist_ok=True)
        return path

    def node_dir(self, execution_id: str, node_id: str) -> Path:
        path = self.execution_dir(execution_id) / node_id
        path.mkdir(parents=True, exist_ok=True)
        return path

    def write_text(self, execution_id: str, node_id: str, port_id: str, text: str, suffix: str = ".txt") -> Path:
        path = self.node_dir(execution_id, node_id) / f"{port_id}{suffix}"
        path.write_text(str(text), encoding="utf-8")
        return path

    def write_json(self, execution_id: str, node_id: str, port_id: str, payload: Any, suffix: str = ".json") -> Path:
        path = self.node_dir(execution_id, node_id) / f"{port_id}{suffix}"
        path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        return path

    def write_bytes(self, execution_id: str, node_id: str, port_id: str, payload: bytes, suffix: str = ".bin") -> Path:
        path = self.node_dir(execution_id, node_id) / f"{port_id}{suffix}"
        path.write_bytes(payload)
        return path

    def _manifest_path(self, execution_id: str, node_id: str, port_id: str) -> Path:
        return self.node_dir(execution_id, node_id) / f"{port_id}.manifest.json"

    def _build_manifest(
        self,
        port_id: str,
        path: Path,
        payload_type: str,
        *,
        summary: str = "",
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return {
            "output_port_id": port_id,
            "payload_type": str(payload_type or "text").lower(),
            "file_path": path.resolve().as_posix(),
            "summary": str(summary or "").strip(),
            "metadata": dict(metadata or {}),
            "timestamp": time.time(),
        }

    def _write_manifest(self, execution_id: str, node_id: str, port_id: str, manifest: dict[str, Any]) -> dict[str, Any]:
        self._manifest_path(execution_id, node_id, port_id).write_text(
            json.dumps(manifest, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        return manifest

    def write_artifact(
        self,
        execution_id: str,
        node_id: str,
        port_id: str,
        payload: Any,
        payload_type: str,
        *,
        summary: str = "",
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        kind = str(payload_type or "text").lower()
        if kind == "json" or isinstance(payload, (dict, list)):
            path = self.write_json(execution_id, node_id, port_id, payload)
            kind = "json"
        elif isinstance(payload, (bytes, bytearray)):
            path = self.write_bytes(execution_id, node_id, port_id, bytes(payload))
            kind = "binary"
        else:
            path = self.write_text(execution_id, node_id, port_id, str(payload))
            kind = "text"

        manifest = self._build_manifest(port_id, path, kind, summary=summary, metadata=metadata)
        return self._write_manifest(execution_id, node_id, port_id, manifest)

    def register_artifact(
        self,
        execution_id: str,
        node_id: str,
        port_id: str,
        file_path: str | Path,
        payload_type: str,
        *,
        summary: str = "",
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        path = Path(file_path).expanduser()
        if not path.exists():
            raise FileNotFoundError(f"Artifact path does not exist: {path}")
        manifest = self._build_manifest(port_id, path, payload_type, summary=summary, metadata=metadata)
        return self._write_manifest(execution_id, node_id, port_id, manifest)


__all__ = ["DEFAULT_CACHE_ROOT", "TempCache"]

