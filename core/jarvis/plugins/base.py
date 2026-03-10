from __future__ import annotations

import json
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping

from core.jarvis.orchestrator.temp_cache import TempCache
from core.jarvis.umb.umb_daemon import umb

VALID_DIRECTIONS = frozenset({"input", "output"})
VALID_PORT_TYPES = frozenset({"any", "command", "json", "text"})


@dataclass(frozen=True)
class PluginPortSpec:
    port_id: str
    label: str
    direction: str
    port_type: str
    required: bool = False
    multiple: bool = False

    def __post_init__(self) -> None:
        port_id = str(self.port_id or "").strip()
        direction = str(self.direction or "").strip().lower()
        port_type = str(self.port_type or "").strip().lower()
        label = str(self.label or port_id).strip()
        if not port_id:
            raise ValueError("Plugin port_id is required.")
        if direction not in VALID_DIRECTIONS:
            raise ValueError(f"Unsupported port direction '{self.direction}'.")
        if port_type not in VALID_PORT_TYPES:
            raise ValueError(f"Unsupported port type '{self.port_type}'.")
        object.__setattr__(self, "port_id", port_id)
        object.__setattr__(self, "label", label)
        object.__setattr__(self, "direction", direction)
        object.__setattr__(self, "port_type", port_type)


@dataclass
class PluginInputPointer:
    pointer: Mapping[str, Any]
    _loaded: bool = field(default=False, init=False, repr=False)
    _value: Any = field(default=None, init=False, repr=False)

    @property
    def source_node_id(self) -> str:
        return str(self.pointer.get("source_node_id") or "")

    @property
    def source_port_id(self) -> str:
        return str(self.pointer.get("source_port_id") or self.pointer.get("output_port_id") or "")

    @property
    def target_port_id(self) -> str:
        return str(self.pointer.get("target_port_id") or "input")

    @property
    def output_port_id(self) -> str:
        return str(self.pointer.get("output_port_id") or self.source_port_id or "output")

    @property
    def payload_type(self) -> str:
        return str(self.pointer.get("payload_type") or "text").lower()

    @property
    def file_path(self) -> Path | None:
        raw_path = str(self.pointer.get("file_path") or "").strip()
        if not raw_path:
            return None
        return Path(raw_path).expanduser()

    @property
    def metadata(self) -> dict[str, Any]:
        raw = self.pointer.get("metadata") or {}
        if isinstance(raw, dict):
            return dict(raw)
        if isinstance(raw, str):
            try:
                parsed = json.loads(raw)
            except Exception:
                return {"raw": raw}
            return parsed if isinstance(parsed, dict) else {"value": parsed}
        return {"value": raw}

    @property
    def summary(self) -> str:
        return str(self.pointer.get("summary") or "")

    def exists(self) -> bool:
        path = self.file_path
        return bool(path and path.exists())

    def read(self) -> Any:
        if self._loaded:
            return self._value
        path = self.file_path
        if path is None or not path.exists():
            self._loaded = True
            self._value = None
            return self._value
        if self.payload_type == "json":
            self._value = json.loads(path.read_text(encoding="utf-8"))
        elif self.payload_type == "binary":
            self._value = path.read_bytes()
        else:
            self._value = path.read_text(encoding="utf-8")
        self._loaded = True
        return self._value

    def read_text(self) -> str:
        value = self.read()
        if value is None:
            return ""
        if isinstance(value, str):
            return value
        if isinstance(value, (dict, list)):
            return json.dumps(value, ensure_ascii=False)
        if isinstance(value, (bytes, bytearray)):
            return bytes(value).decode("utf-8", errors="replace")
        return str(value)

    def read_json(self) -> Any:
        value = self.read()
        if isinstance(value, (dict, list)):
            return value
        text = self.read_text().strip()
        return json.loads(text) if text else None

    def read_bytes(self) -> bytes:
        value = self.read()
        if value is None:
            return b""
        if isinstance(value, (bytes, bytearray)):
            return bytes(value)
        return self.read_text().encode("utf-8")


@dataclass
class PluginExecutionContext:
    execution_id: str
    ui_session_id: str
    node_payload: dict[str, Any]
    cache: TempCache
    inputs: dict[str, list[PluginInputPointer]]

    @classmethod
    def from_resolved_inputs(
        cls,
        *,
        execution_id: str,
        ui_session_id: str,
        node_payload: dict[str, Any],
        cache: TempCache,
        resolved_inputs: list[dict[str, Any]],
    ) -> "PluginExecutionContext":
        grouped: dict[str, list[PluginInputPointer]] = {}
        for item in resolved_inputs:
            port_id = str(item.get("target_port_id") or "input")
            grouped.setdefault(port_id, []).append(PluginInputPointer(item))
        return cls(
            execution_id=str(execution_id),
            ui_session_id=str(ui_session_id),
            node_payload=dict(node_payload or {}),
            cache=cache,
            inputs=grouped,
        )

    @property
    def node_id(self) -> str:
        return str(self.node_payload.get("id") or "unknown")

    @property
    def template_id(self) -> str:
        return str(self.node_payload.get("template_id") or "")

    @property
    def config(self) -> dict[str, Any]:
        return dict(self.node_payload.get("config") or {})

    def input_pointers(self, *port_ids: str) -> tuple[PluginInputPointer, ...]:
        pointers: list[PluginInputPointer] = []
        for port_id in port_ids:
            pointers.extend(self.inputs.get(str(port_id), ()))
        return tuple(pointers)

    def first_pointer(self, *port_ids: str) -> PluginInputPointer | None:
        pointers = self.input_pointers(*port_ids)
        return pointers[0] if pointers else None

    def all_values(self, *port_ids: str) -> list[Any]:
        return [pointer.read() for pointer in self.input_pointers(*port_ids)]

    def first_value(self, *port_ids: str) -> Any:
        pointer = self.first_pointer(*port_ids)
        return pointer.read() if pointer is not None else None

    def first_text(self, *port_ids: str) -> str:
        pointer = self.first_pointer(*port_ids)
        return pointer.read_text().strip() if pointer is not None else ""

    def write_artifact(
        self,
        port_id: str,
        payload: Any,
        payload_type: str,
        *,
        summary: str = "",
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return self.cache.write_artifact(
            self.execution_id,
            self.node_id,
            port_id,
            payload,
            payload_type,
            summary=summary,
            metadata=metadata,
        )

    def register_artifact(
        self,
        port_id: str,
        file_path: str | Path,
        payload_type: str,
        *,
        summary: str = "",
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return self.cache.register_artifact(
            self.execution_id,
            self.node_id,
            port_id,
            file_path,
            payload_type,
            summary=summary,
            metadata=metadata,
        )


@dataclass
class PluginExecutionResult:
    outputs: list[dict[str, Any]] = field(default_factory=list)
    summary: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)


class BaseNodePlugin(ABC):
    template_id = ""
    title = ""
    accent = "#9AA5B1"
    default_size = (220.0, 140.0)
    description = ""
    sort_order = 100

    executor_kind = "cpu"
    device_preference = "cpu"
    model_key = ""
    router_model_id = ""
    prefetch_key = ""
    timeout_sec = 120
    artifact_mode = "file_pointer"
    prefetch_paths: tuple[str, ...] = ()

    input_ports: tuple[PluginPortSpec, ...] = ()
    output_ports: tuple[PluginPortSpec, ...] = ()
    default_config: dict[str, Any] = {}

    def validate(self) -> None:
        if not str(self.template_id or "").strip():
            raise ValueError("Plugin template_id is required.")
        if not str(self.title or "").strip():
            raise ValueError(f"Plugin '{self.template_id}' is missing title.")
        if self.artifact_mode != "file_pointer":
            raise ValueError(f"Plugin '{self.template_id}' must use artifact_mode='file_pointer'.")
        if not isinstance(self.default_size, tuple) or len(self.default_size) != 2:
            raise ValueError(f"Plugin '{self.template_id}' has invalid default_size.")
        input_ids = [port.port_id for port in self.input_ports]
        output_ids = [port.port_id for port in self.output_ports]
        if len(input_ids) != len(set(input_ids)):
            raise ValueError(f"Plugin '{self.template_id}' has duplicate input port ids.")
        if len(output_ids) != len(set(output_ids)):
            raise ValueError(f"Plugin '{self.template_id}' has duplicate output port ids.")
        for port in self.input_ports:
            if port.direction != "input":
                raise ValueError(f"Plugin '{self.template_id}' has a non-input input port.")
        for port in self.output_ports:
            if port.direction != "output":
                raise ValueError(f"Plugin '{self.template_id}' has a non-output output port.")

    def runtime_manifest(self) -> dict[str, Any]:
        return {
            "executor_kind": str(self.executor_kind or "cpu"),
            "device_preference": str(self.device_preference or "cpu"),
            "model_key": str(self.model_key or ""),
            "prefetch_key": str(self.prefetch_key or ""),
            "timeout_sec": int(self.timeout_sec),
            "artifact_mode": str(self.artifact_mode or "file_pointer"),
        }

    def router_manifest(self) -> dict[str, Any] | None:
        if not self.model_key or not self.router_model_id:
            return None
        return {
            "id": str(self.router_model_id),
            "footprint_mb": 0,
            "lane": "matrix",
            "target": str(self.device_preference or "cpu").lower(),
            "label": str(self.title or self.template_id),
        }

    def stream_to_umb(
        self,
        context: PluginExecutionContext,
        output_port_id: str,
        token_iter: Iterable[Any],
        *,
        payload_type: str = "text",
        metadata: Mapping[str, Any] | None = None,
    ) -> int:
        emitted = 0
        shared_metadata = dict(metadata or {})
        for sequence, chunk in enumerate(token_iter, start=1):
            text = "" if chunk is None else str(chunk)
            if not text:
                continue
            chunk_metadata = dict(shared_metadata)
            chunk_metadata.update(
                {
                    "event": "stream_chunk",
                    "output_port_id": str(output_port_id),
                    "sequence": sequence,
                }
            )
            umb.append_pipeline_result(
                context.execution_id,
                context.ui_session_id,
                context.node_id,
                str(output_port_id),
                str(payload_type or "text"),
                "",
                summary=text,
                metadata=chunk_metadata,
            )
            emitted = sequence
        return emitted

    @staticmethod
    def summarize_value(value: Any) -> str:
        if value is None:
            return "no upstream context"
        if isinstance(value, str):
            text = value.strip().replace("\n", " ")
            return text[:220] + ("..." if len(text) > 220 else "")
        if isinstance(value, list):
            return f"{len(value)} item(s)"
        if isinstance(value, dict):
            keys = list(value.keys())[:6]
            return f"keys={keys}"
        return str(value)

    @abstractmethod
    def execute(self, context: PluginExecutionContext) -> PluginExecutionResult:
        raise NotImplementedError


__all__ = [
    "BaseNodePlugin",
    "PluginExecutionContext",
    "PluginExecutionResult",
    "PluginInputPointer",
    "PluginPortSpec",
]
