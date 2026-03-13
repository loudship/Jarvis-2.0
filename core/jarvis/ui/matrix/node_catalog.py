from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from core.jarvis.plugins.base import PluginConfigField
from core.jarvis.plugins.registry import iter_node_plugins
from core.jarvis.ui.matrix.pipeline_blueprint import PortSpec, PortType


@dataclass(frozen=True)
class NodeTemplate:
    template_id: str
    title: str
    accent: str
    default_size: tuple[float, float]
    inputs: tuple[PortSpec, ...] = field(default_factory=tuple)
    outputs: tuple[PortSpec, ...] = field(default_factory=tuple)
    config: dict[str, Any] = field(default_factory=dict)
    config_schema: tuple[PluginConfigField, ...] = field(default_factory=tuple)
    runtime: dict[str, Any] = field(default_factory=dict)
    description: str = ""
    tags: tuple[str, ...] = field(default_factory=tuple)
    recursive_compatible: bool = False

    def all_ports(self) -> tuple[PortSpec, ...]:
        return self.inputs + self.outputs


NODE_TEMPLATES: tuple[NodeTemplate, ...] = ()
NODE_TEMPLATE_MAP: dict[str, NodeTemplate] = {}


def _port_type_from_plugin(port_type: str) -> PortType:
    normalized = str(port_type or "any").lower()
    if normalized == PortType.TEXT.value:
        return PortType.TEXT
    if normalized == PortType.JSON.value:
        return PortType.JSON
    if normalized == PortType.COMMAND.value:
        return PortType.COMMAND
    return PortType.ANY


def _build_template(plugin) -> NodeTemplate:
    return NodeTemplate(
        template_id=str(plugin.template_id),
        title=str(plugin.title),
        accent=str(plugin.accent or "#9AA5B1"),
        default_size=(float(plugin.default_size[0]), float(plugin.default_size[1])),
        inputs=tuple(
            PortSpec(
                port.port_id,
                port.label,
                port.direction,
                _port_type_from_plugin(port.port_type),
                required=bool(port.required),
                multiple=bool(port.multiple),
            )
            for port in plugin.input_ports
        ),
        outputs=tuple(
            PortSpec(
                port.port_id,
                port.label,
                port.direction,
                _port_type_from_plugin(port.port_type),
                required=bool(port.required),
                multiple=bool(port.multiple),
            )
            for port in plugin.output_ports
        ),
        config=plugin.resolved_default_config() if hasattr(plugin, "resolved_default_config") else dict(plugin.default_config or {}),
        config_schema=tuple(getattr(plugin, "config_fields", ()) or ()),
        runtime=plugin.runtime_manifest(),
        description=str(plugin.description or ""),
        tags=tuple(str(tag).strip() for tag in (getattr(plugin, "tags", ()) or ()) if str(tag).strip()),
        recursive_compatible=bool(getattr(plugin, "recursive_compatible", False)),
    )


def _refresh_catalog(*, force_reload: bool = False) -> tuple[NodeTemplate, ...]:
    global NODE_TEMPLATES, NODE_TEMPLATE_MAP
    NODE_TEMPLATES = tuple(_build_template(plugin) for plugin in iter_node_plugins(force_reload=force_reload))
    NODE_TEMPLATE_MAP = {template.template_id: template for template in NODE_TEMPLATES}
    return NODE_TEMPLATES


def iter_node_templates(*, force_reload: bool = False) -> tuple[NodeTemplate, ...]:
    if force_reload or not NODE_TEMPLATES:
        return _refresh_catalog(force_reload=force_reload)
    return NODE_TEMPLATES


def get_node_template(template_id: str) -> NodeTemplate:
    if not NODE_TEMPLATE_MAP:
        _refresh_catalog()
    try:
        return NODE_TEMPLATE_MAP[template_id]
    except KeyError as exc:
        raise ValueError(f"Unknown node template '{template_id}'.") from exc


_refresh_catalog()


__all__ = ["NodeTemplate", "NODE_TEMPLATES", "NODE_TEMPLATE_MAP", "get_node_template", "iter_node_templates"]
