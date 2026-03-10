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

        manifest = {
            "output_port_id": port_id,
            "payload_type": kind,
            "file_path": str(path.resolve()),
            "summary": str(summary or "").strip(),
            "metadata": dict(metadata or {}),
            "timestamp": time.time(),
        }
        manifest_path = self.node_dir(execution_id, node_id) / f"{port_id}.manifest.json"
        manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
        return manifest


__all__ = ["DEFAULT_CACHE_ROOT", "TempCache"]
