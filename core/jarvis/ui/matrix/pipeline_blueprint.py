from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Sequence
from uuid import uuid4


class PortType(str, Enum):
    ANY = "any"
    COMMAND = "command"
    JSON = "json"
    TEXT = "text"


@dataclass(frozen=True)
class PortSpec:
    port_id: str
    label: str
    direction: str
    port_type: PortType
    required: bool = False
    multiple: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.port_id,
            "name": self.label,
            "direction": self.direction,
            "port_type": self.port_type.value,
            "required": bool(self.required),
            "multiple": bool(self.multiple),
        }


@dataclass(frozen=True)
class NodeSnapshot:
    node_id: str
    template_id: str
    title: str
    position: dict[str, float]
    size: dict[str, float]
    ports: list[dict[str, Any]]
    config: dict[str, Any]
    runtime: dict[str, Any]
    order: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.node_id,
            "template_id": self.template_id,
            "title": self.title,
            "position": dict(self.position),
            "size": dict(self.size),
            "ports": list(self.ports),
            "config": dict(self.config),
            "runtime": dict(self.runtime),
        }


@dataclass(frozen=True)
class EdgeSnapshot:
    edge_id: str
    source_node_id: str
    source_port_id: str
    target_node_id: str
    target_port_id: str
    port_type: PortType

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.edge_id,
            "source_node_id": self.source_node_id,
            "source_port_id": self.source_port_id,
            "target_node_id": self.target_node_id,
            "target_port_id": self.target_port_id,
            "port_type": self.port_type.value,
        }


@dataclass(frozen=True)
class PipelineBlueprint:
    schema_version: str
    execution_id: str
    graph_id: str
    ui_session_id: str
    heartbeat_key: str
    submitted_at: str
    topological_order: list[str]
    nodes: list[NodeSnapshot] = field(default_factory=list)
    edges: list[EdgeSnapshot] = field(default_factory=list)
    ui_context: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "execution_id": self.execution_id,
            "graph_id": self.graph_id,
            "ui_session_id": self.ui_session_id,
            "heartbeat_key": self.heartbeat_key,
            "submitted_at": self.submitted_at,
            "topological_order": list(self.topological_order),
            "nodes": [node.to_dict() for node in self.nodes],
            "edges": [edge.to_dict() for edge in self.edges],
            "ui_context": dict(self.ui_context),
        }


class PipelineBlueprintBuilder:
    SCHEMA_VERSION = "3.0"

    @classmethod
    def build(
        cls,
        scene: Any,
        ui_context: dict[str, Any] | None = None,
        *,
        ui_session_id: str,
        heartbeat_key: str,
    ) -> PipelineBlueprint:
        nodes = cls._snapshot_nodes(scene)
        edges = cls._snapshot_edges(scene)
        order = cls.topological_sort(nodes, edges)
        execution_id = str(uuid4())
        graph_id = f"graph_{uuid4().hex[:12]}"
        submitted_at = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        return PipelineBlueprint(
            schema_version=cls.SCHEMA_VERSION,
            execution_id=execution_id,
            graph_id=graph_id,
            ui_session_id=ui_session_id,
            heartbeat_key=heartbeat_key,
            submitted_at=submitted_at,
            topological_order=order,
            nodes=nodes,
            edges=edges,
            ui_context=dict(ui_context or {}),
        )

    @classmethod
    def topological_sort(
        cls,
        nodes: Sequence[NodeSnapshot],
        edges: Sequence[EdgeSnapshot],
    ) -> list[str]:
        node_ids = [node.node_id for node in nodes]
        order_index = {node.node_id: (node.order, node.node_id) for node in nodes}
        adjacency: dict[str, list[str]] = {node_id: [] for node_id in node_ids}
        in_degree: dict[str, int] = {node_id: 0 for node_id in node_ids}

        for edge in edges:
            if edge.source_node_id not in in_degree or edge.target_node_id not in in_degree:
                raise ValueError("Blueprint snapshot contains an edge to an unknown node.")
            adjacency[edge.source_node_id].append(edge.target_node_id)
            in_degree[edge.target_node_id] += 1

        ready = sorted(
            [node_id for node_id, degree in in_degree.items() if degree == 0],
            key=lambda node_id: order_index[node_id],
        )
        sorted_ids: list[str] = []

        while ready:
            current = ready.pop(0)
            sorted_ids.append(current)
            for target in sorted(adjacency[current], key=lambda node_id: order_index[node_id]):
                in_degree[target] -= 1
                if in_degree[target] == 0:
                    ready.append(target)
                    ready.sort(key=lambda node_id: order_index[node_id])

        if len(sorted_ids) != len(nodes):
            raise ValueError("Cycle detected in node canvas graph.")

        return sorted_ids

    @staticmethod
    def _snapshot_nodes(scene: Any) -> list[NodeSnapshot]:
        snapshots: list[NodeSnapshot] = []
        for index, node_item in enumerate(scene.iter_node_items()):
            snapshots.append(
                NodeSnapshot(
                    node_id=node_item.node_id,
                    template_id=node_item.template_id,
                    title=node_item.title,
                    position={
                        "x": round(float(node_item.pos().x()), 2),
                        "y": round(float(node_item.pos().y()), 2),
                    },
                    size={
                        "width": round(float(node_item.width), 2),
                        "height": round(float(node_item.height), 2),
                    },
                    ports=[port.spec.to_dict() for port in node_item.iter_ports()],
                    config=node_item.export_config(),
                    runtime=node_item.export_runtime(),
                    order=index,
                )
            )
        return snapshots

    @staticmethod
    def _snapshot_edges(scene: Any) -> list[EdgeSnapshot]:
        snapshots: list[EdgeSnapshot] = []
        for edge_item in scene.iter_edge_items():
            if edge_item.source_anchor is None or edge_item.target_anchor is None:
                continue
            edge_id = (
                f"{edge_item.source_anchor.node_item.node_id}:{edge_item.source_anchor.spec.port_id}->"
                f"{edge_item.target_anchor.node_item.node_id}:{edge_item.target_anchor.spec.port_id}"
            )
            snapshots.append(
                EdgeSnapshot(
                    edge_id=edge_id,
                    source_node_id=edge_item.source_anchor.node_item.node_id,
                    source_port_id=edge_item.source_anchor.spec.port_id,
                    target_node_id=edge_item.target_anchor.node_item.node_id,
                    target_port_id=edge_item.target_anchor.spec.port_id,
                    port_type=edge_item.port_type,
                )
            )
        return snapshots


def is_port_compatible(source_type: PortType, target_type: PortType) -> bool:
    return source_type == PortType.ANY or target_type == PortType.ANY or source_type == target_type


__all__ = [
    "EdgeSnapshot",
    "NodeSnapshot",
    "PipelineBlueprint",
    "PipelineBlueprintBuilder",
    "PortSpec",
    "PortType",
    "is_port_compatible",
]
