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
VALID_CONFIG_FIELD_TYPES = frozenset({"bool", "float", "int", "select", "text"})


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


@dataclass(frozen=True)
class PluginConfigField:
    field_id: str
    label: str
    field_type: str
    default: Any = None
    minimum: float | None = None
    maximum: float | None = None
    step: float | None = None
    options: tuple[tuple[str, str], ...] = ()
    placeholder: str = ""
    help_text: str = ""

    def __post_init__(self) -> None:
        field_id = str(self.field_id or "").strip()
        label = str(self.label or field_id).strip()
        field_type = str(self.field_type or "").strip().lower()
        if not field_id:
            raise ValueError("Plugin config field_id is required.")
        if field_type not in VALID_CONFIG_FIELD_TYPES:
            raise ValueError(f"Unsupported config field type '{self.field_type}'.")
        normalized_options: list[tuple[str, str]] = []
        for option in self.options or ():
            if isinstance(option, (tuple, list)) and len(option) == 2:
                value, option_label = option
            else:
                value = option
                option_label = option
            normalized_options.append((str(value), str(option_label)))
        object.__setattr__(self, "field_id", field_id)
        object.__setattr__(self, "label", label)
        object.__setattr__(self, "field_type", field_type)
        object.__setattr__(self, "options", tuple(normalized_options))

    def normalized_default(self) -> Any:
        value = self.default
        if self.field_type == "bool":
            return bool(value)
        if self.field_type == "int":
            return int(value if value is not None else 0)
        if self.field_type == "float":
            return float(value if value is not None else 0.0)
        if self.field_type == "select":
            if value in (None, "") and self.options:
                return str(self.options[0][0])
            return str(value or "")
        return str(value or "")

    def to_dict(self) -> dict[str, Any]:
        return {
            "field_id": self.field_id,
            "label": self.label,
            "field_type": self.field_type,
            "default": self.normalized_default(),
            "minimum": self.minimum,
            "maximum": self.maximum,
            "step": self.step,
            "options": [{"value": value, "label": label} for value, label in self.options],
            "placeholder": self.placeholder,
            "help_text": self.help_text,
        }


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
    footprint_mb = 0
    timeout_sec = 120
    artifact_mode = "file_pointer"
    prefetch_paths: tuple[str, ...] = ()

    input_ports: tuple[PluginPortSpec, ...] = ()
    output_ports: tuple[PluginPortSpec, ...] = ()
    default_config: dict[str, Any] = {}
    config_fields: tuple[PluginConfigField, ...] = ()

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
        field_ids = [config.field_id for config in self.config_fields]
        if len(input_ids) != len(set(input_ids)):
            raise ValueError(f"Plugin '{self.template_id}' has duplicate input port ids.")
        if len(output_ids) != len(set(output_ids)):
            raise ValueError(f"Plugin '{self.template_id}' has duplicate output port ids.")
        if len(field_ids) != len(set(field_ids)):
            raise ValueError(f"Plugin '{self.template_id}' has duplicate config field ids.")
        for port in self.input_ports:
            if port.direction != "input":
                raise ValueError(f"Plugin '{self.template_id}' has a non-input input port.")
        for port in self.output_ports:
            if port.direction != "output":
                raise ValueError(f"Plugin '{self.template_id}' has a non-output output port.")
        for config in self.config_fields:
            if config.field_type == "select" and not config.options:
                raise ValueError(
                    f"Plugin '{self.template_id}' select field '{config.field_id}' requires options."
                )
            try:
                config.normalized_default()
            except Exception as exc:
                raise ValueError(
                    f"Plugin '{self.template_id}' field '{config.field_id}' has invalid default: {exc}"
                ) from exc

    def resolved_default_config(self) -> dict[str, Any]:
        return self.resolve_config(self.default_config or {})

    def resolve_config(self, raw_config: Mapping[str, Any] | None) -> dict[str, Any]:
        resolved = dict(raw_config or {})
        for config in self.config_fields:
            value = resolved.get(config.field_id, config.normalized_default())
            try:
                if config.field_type == "bool":
                    value = bool(value)
                elif config.field_type == "int":
                    value = int(value if value is not None else config.normalized_default())
                    if config.minimum is not None:
                        value = max(int(config.minimum), value)
                    if config.maximum is not None:
                        value = min(int(config.maximum), value)
                elif config.field_type == "float":
                    value = float(value if value is not None else config.normalized_default())
                    if config.minimum is not None:
                        value = max(float(config.minimum), value)
                    if config.maximum is not None:
                        value = min(float(config.maximum), value)
                elif config.field_type == "select":
                    value = str(value if value is not None else config.normalized_default())
                    options = {option_value for option_value, _ in config.options}
                    if options and value not in options:
                        value = str(config.normalized_default())
                else:
                    value = str(value if value is not None else config.normalized_default())
            except Exception:
                value = config.normalized_default()
            resolved[config.field_id] = value
        return resolved

    def should_preload_model(self, context: PluginExecutionContext) -> bool:
        return True

    def runtime_manifest(self) -> dict[str, Any]:
        return {
            "executor_kind": str(self.executor_kind or "cpu"),
            "device_preference": str(self.device_preference or "cpu"),
            "model_key": str(self.model_key or ""),
            "prefetch_key": str(self.prefetch_key or ""),
            "footprint_mb": int(getattr(self, "footprint_mb", 0) or 0),
            "timeout_sec": int(self.timeout_sec),
            "artifact_mode": str(self.artifact_mode or "file_pointer"),
        }

    def router_manifest(self) -> dict[str, Any] | None:
        if not self.model_key or not self.router_model_id:
            return None
        target = str(self.device_preference or "cpu").lower()
        footprint_mb = int(getattr(self, "footprint_mb", 0) or 0)
        if target == "gpu":
            footprint_mb = max(512, footprint_mb)
        return {
            "id": str(self.router_model_id),
            "footprint_mb": footprint_mb,
            "lane": "matrix",
            "target": target,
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
    "PluginConfigField",
    "PluginExecutionContext",
    "PluginExecutionResult",
    "PluginInputPointer",
    "PluginPortSpec",
]



