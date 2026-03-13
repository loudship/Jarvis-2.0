import type {
  BlueprintDeltaManifest,
  BlueprintUpdatedNode,
  ExecutionProjection,
  NodeTemplateManifest,
  PipelineBlueprint,
  PipelineBlueprintEdge,
  PipelineBlueprintNode,
  PipelineExecution,
  PipelinePort,
} from '../../types/bridge'
import { coerceBlueprint, coerceObject } from '../../store/normalizers'

export type EditableBlueprintState = {
  graphId: string
  projectionId: string
  executionId: string
  topologyRevision: number
  committed: PipelineBlueprint
  draft: PipelineBlueprint
}

export type ManualEdgeOverride = {
  id: string
  source: string
  target: string
  sourceHandle?: string
  targetHandle?: string
}

export function buildViewportNodeId(projectionId: string, nodeId: string): string {
  return `${projectionId}:${nodeId}`
}

export function clonePipelinePort(port: PipelinePort): PipelinePort {
  return {
    id: String(port.id),
    name: port.name ? String(port.name) : undefined,
    direction: port.direction ? String(port.direction) : undefined,
    port_type: port.port_type ? String(port.port_type) : undefined,
    required: Boolean(port.required),
    multiple: Boolean(port.multiple),
  }
}

export function cloneBlueprintNode(node: PipelineBlueprintNode): PipelineBlueprintNode {
  return {
    id: String(node.id),
    template_id: String(node.template_id),
    title: node.title ? String(node.title) : undefined,
    position: node.position
      ? {
          x: Number(node.position.x ?? 0),
          y: Number(node.position.y ?? 0),
        }
      : undefined,
    size: node.size
      ? {
          width: Number(node.size.width ?? 0),
          height: Number(node.size.height ?? 0),
        }
      : undefined,
    ports: Array.isArray(node.ports) ? node.ports.map(clonePipelinePort) : [],
    config: coerceObject(node.config),
    runtime: coerceObject(node.runtime),
  }
}

export function cloneBlueprintEdge(edge: PipelineBlueprintEdge): PipelineBlueprintEdge {
  return {
    id: String(edge.id),
    source_node_id: String(edge.source_node_id),
    source_port_id: String(edge.source_port_id ?? ''),
    target_node_id: String(edge.target_node_id),
    target_port_id: String(edge.target_port_id ?? ''),
    port_type: edge.port_type ? String(edge.port_type) : undefined,
  }
}

export function cloneBlueprint(blueprint: PipelineBlueprint): PipelineBlueprint {
  return {
    schema_version: blueprint.schema_version ? String(blueprint.schema_version) : undefined,
    execution_id: blueprint.execution_id ? String(blueprint.execution_id) : undefined,
    graph_id: blueprint.graph_id ? String(blueprint.graph_id) : undefined,
    ui_session_id: blueprint.ui_session_id ? String(blueprint.ui_session_id) : undefined,
    heartbeat_key: blueprint.heartbeat_key ? String(blueprint.heartbeat_key) : undefined,
    submitted_at: blueprint.submitted_at ? String(blueprint.submitted_at) : undefined,
    topological_order: Array.isArray(blueprint.topological_order) ? blueprint.topological_order.map(String) : [],
    nodes: Array.isArray(blueprint.nodes) ? blueprint.nodes.map(cloneBlueprintNode) : [],
    edges: Array.isArray(blueprint.edges) ? blueprint.edges.map(cloneBlueprintEdge) : [],
    ui_context: coerceObject(blueprint.ui_context),
  }
}

function nodePortLookup(node: PipelineBlueprintNode | undefined, direction: 'input' | 'output'): Map<string, PipelinePort> {
  const ports = Array.isArray(node?.ports) ? node.ports : []
  return new Map(
    ports
      .filter((port) => String(port.direction ?? '').toLowerCase() === direction)
      .map((port) => [String(port.id), port]),
  )
}

export function resolvePortType(
  sourceNode: PipelineBlueprintNode | undefined,
  sourceHandle: string | undefined,
  targetNode: PipelineBlueprintNode | undefined,
  targetHandle: string | undefined,
): string {
  const sourcePort = sourceHandle ? nodePortLookup(sourceNode, 'output').get(sourceHandle) : undefined
  const targetPort = targetHandle ? nodePortLookup(targetNode, 'input').get(targetHandle) : undefined
  const sourceType = String(sourcePort?.port_type ?? '').toLowerCase()
  const targetType = String(targetPort?.port_type ?? '').toLowerCase()
  return sourceType || targetType || 'any'
}

export function buildEdgeId(
  sourceNodeId: string,
  sourceHandle: string | undefined,
  targetNodeId: string,
  targetHandle: string | undefined,
): string {
  return `${sourceNodeId}:${sourceHandle ?? ''}->${targetNodeId}:${targetHandle ?? ''}`
}

function mergeDraftOverrides(
  nodes: PipelineBlueprintNode[],
  edges: PipelineBlueprintEdge[],
  positionOverrides: Record<string, { x: number; y: number }>,
  sizeOverrides: Record<string, { width: number; height: number }>,
  manualEdgeOverrides: Record<string, ManualEdgeOverride>,
): PipelineBlueprint {
  const nextNodes = nodes.map((node) => {
    const cloned = cloneBlueprintNode(node)
    const position = positionOverrides[cloned.id]
    const size = sizeOverrides[cloned.id]
    if (position) {
      cloned.position = { x: Math.round(position.x), y: Math.round(position.y) }
    }
    if (size) {
      cloned.size = { width: Math.round(size.width), height: Math.round(size.height) }
    }
    return cloned
  })
  const nodeLookup = new Map(nextNodes.map((node) => [node.id, node]))
  const edgeMap = new Map(edges.map((edge) => [edge.id, cloneBlueprintEdge(edge)]))
  for (const override of Object.values(manualEdgeOverrides)) {
    const sourceNode = nodeLookup.get(String(override.source))
    const targetNode = nodeLookup.get(String(override.target))
    edgeMap.set(String(override.id), {
      id: String(override.id),
      source_node_id: String(override.source),
      source_port_id: String(override.sourceHandle ?? ''),
      target_node_id: String(override.target),
      target_port_id: String(override.targetHandle ?? ''),
      port_type: resolvePortType(sourceNode, override.sourceHandle, targetNode, override.targetHandle),
    })
  }
  return {
    nodes: nextNodes,
    edges: [...edgeMap.values()],
  }
}

export function buildEditableBlueprintState(
  execution: PipelineExecution,
  projection: ExecutionProjection,
  positionOverrides: Record<string, { x: number; y: number }>,
  sizeOverrides: Record<string, { width: number; height: number }>,
  manualEdgeOverrides: Record<string, ManualEdgeOverride>,
): EditableBlueprintState {
  const base = coerceBlueprint(execution.blueprint) as PipelineBlueprint
  const committed: PipelineBlueprint = {
    schema_version: String(base.schema_version ?? '3.0'),
    execution_id: String(base.execution_id ?? execution.execution_id),
    graph_id: String(base.graph_id ?? execution.graph_id ?? projection.graphId),
    ui_session_id: String(base.ui_session_id ?? execution.ui_session_id ?? ''),
    heartbeat_key: String(base.heartbeat_key ?? execution.heartbeat_key ?? ''),
    submitted_at: String(base.submitted_at ?? ''),
    topological_order: Array.isArray(base.topological_order) ? [...base.topological_order.map(String)] : [],
    nodes: Array.isArray(base.nodes) ? base.nodes.map(cloneBlueprintNode) : [],
    edges: Array.isArray(base.edges) ? base.edges.map(cloneBlueprintEdge) : [],
    ui_context: coerceObject(base.ui_context),
  }
  const merged = mergeDraftOverrides(
    committed.nodes ?? [],
    committed.edges ?? [],
    positionOverrides,
    sizeOverrides,
    manualEdgeOverrides,
  )
  const draft: PipelineBlueprint = {
    ...committed,
    nodes: merged.nodes,
    edges: merged.edges,
  }
  return {
    graphId: committed.graph_id || projection.graphId,
    projectionId: projection.projectionId,
    executionId: execution.execution_id,
    topologyRevision: projection.topologyRevision,
    committed,
    draft,
  }
}

export function createNodeFromTemplate(
  template: NodeTemplateManifest,
  nodeId: string,
  position: { x: number; y: number },
): PipelineBlueprintNode {
  return {
    id: nodeId,
    template_id: String(template.template_id),
    title: String(template.title || template.template_id),
    position: {
      x: Math.round(position.x),
      y: Math.round(position.y),
    },
    size: template.default_size
      ? {
          width: Math.round(Number(template.default_size.width ?? 220)),
          height: Math.round(Number(template.default_size.height ?? 140)),
        }
      : undefined,
    ports: [
      ...((template.inputs ?? []).map(clonePipelinePort)),
      ...((template.outputs ?? []).map(clonePipelinePort)),
    ],
    config: coerceObject(template.config_defaults),
    runtime: coerceObject(template.runtime),
  }
}

export function cloneNodeDraft(node: PipelineBlueprintNode, nextNodeId: string): PipelineBlueprintNode {
  const cloned = cloneBlueprintNode(node)
  cloned.id = nextNodeId
  cloned.position = {
    x: Math.round(Number(node.position?.x ?? 0) + 50),
    y: Math.round(Number(node.position?.y ?? 0) + 50),
  }
  return cloned
}

function stringifyComparable(value: unknown): string {
  return JSON.stringify(value ?? null)
}

function nodeChangedFields(current: PipelineBlueprintNode, next: PipelineBlueprintNode): string[] {
  const fields: Array<keyof PipelineBlueprintNode> = ['template_id', 'title', 'position', 'size', 'ports', 'config', 'runtime']
  return fields.filter((field) => stringifyComparable(current[field]) !== stringifyComparable(next[field])).map(String)
}

export function computeBlueprintDelta(editable: EditableBlueprintState): BlueprintDeltaManifest {
  const committedNodes = new Map((editable.committed.nodes ?? []).map((node) => [node.id, node]))
  const draftNodes = new Map((editable.draft.nodes ?? []).map((node) => [node.id, node]))
  const committedEdges = new Map((editable.committed.edges ?? []).map((edge) => [edge.id, edge]))
  const draftEdges = new Map((editable.draft.edges ?? []).map((edge) => [edge.id, edge]))

  const created_nodes = [...draftNodes.values()]
    .filter((node) => !committedNodes.has(node.id))
    .map(cloneBlueprintNode)
  const updated_nodes = [...draftNodes.values()]
    .flatMap((node) => {
      const committed = committedNodes.get(node.id)
      if (!committed) {
        return []
      }
      const changed_fields = nodeChangedFields(committed, node)
      if (!changed_fields.length) {
        return []
      }
      return [{ ...cloneBlueprintNode(node), changed_fields } satisfies BlueprintUpdatedNode]
    })
  const deleted_nodes = [...committedNodes.keys()].filter((nodeId) => !draftNodes.has(nodeId))
  const updated_edges = [
    ...[...draftEdges.values()]
      .filter((edge) => stringifyComparable(committedEdges.get(edge.id)) !== stringifyComparable(edge))
      .map((edge) => ({ op: 'upsert' as const, edge: cloneBlueprintEdge(edge) })),
    ...[...committedEdges.keys()]
      .filter((edgeId) => !draftEdges.has(edgeId))
      .map((edge_id) => ({ op: 'delete' as const, edge_id })),
  ]

  return {
    created_nodes,
    updated_nodes,
    deleted_nodes,
    updated_edges,
  }
}

export function isBlueprintDirty(editable: EditableBlueprintState): boolean {
  const delta = computeBlueprintDelta(editable)
  return Boolean(
    delta.created_nodes.length ||
      delta.updated_nodes.length ||
      delta.deleted_nodes.length ||
      delta.updated_edges.length,
  )
}

export function arePortTypesCompatible(sourceType: string, targetType: string): boolean {
  const normalizedSource = String(sourceType || 'any').toLowerCase()
  const normalizedTarget = String(targetType || 'any').toLowerCase()
  return normalizedSource === 'any' || normalizedTarget === 'any' || normalizedSource === normalizedTarget
}

export function topologicalOrderForBlueprint(
  blueprint: PipelineBlueprint,
  nodeTemplates: Record<string, NodeTemplateManifest>,
): string[] {
  const nodes = Array.isArray(blueprint.nodes) ? blueprint.nodes : []
  const edges = Array.isArray(blueprint.edges) ? blueprint.edges.map(cloneBlueprintEdge) : []
  const nodeIds = nodes.map((node) => node.id)
  const nodeById = new Map(nodes.map((node) => [node.id, node]))
  let remainingEdges = edges

  while (true) {
    const adjacency = new Map(nodeIds.map((nodeId) => [nodeId, [] as string[]]))
    const inDegree = new Map(nodeIds.map((nodeId) => [nodeId, 0]))
    const ordering = new Map(nodeIds.map((nodeId, index) => [nodeId, index]))

    for (const edge of remainingEdges) {
      if (!adjacency.has(edge.source_node_id) || !adjacency.has(edge.target_node_id)) {
        throw new Error('Manual wiring points at an unknown node.')
      }
      adjacency.get(edge.source_node_id)?.push(edge.target_node_id)
      inDegree.set(edge.target_node_id, (inDegree.get(edge.target_node_id) ?? 0) + 1)
    }

    const ready = [...inDegree.entries()]
      .filter(([, degree]) => degree === 0)
      .map(([nodeId]) => nodeId)
      .sort((left, right) => (ordering.get(left) ?? 0) - (ordering.get(right) ?? 0))
    const ordered: string[] = []

    while (ready.length) {
      const current = ready.shift()!
      ordered.push(current)
      for (const target of (adjacency.get(current) ?? []).sort(
        (left, right) => (ordering.get(left) ?? 0) - (ordering.get(right) ?? 0),
      )) {
        const nextDegree = (inDegree.get(target) ?? 0) - 1
        inDegree.set(target, nextDegree)
        if (nextDegree === 0) {
          ready.push(target)
          ready.sort((left, right) => (ordering.get(left) ?? 0) - (ordering.get(right) ?? 0))
        }
      }
    }

    if (ordered.length === nodeIds.length) {
      return ordered
    }

    const cyclicNodes = new Set(nodeIds.filter((nodeId) => !ordered.includes(nodeId)))
    const removableEdgeIds = new Set(
      remainingEdges
        .filter((edge) => cyclicNodes.has(edge.source_node_id) && cyclicNodes.has(edge.target_node_id))
        .filter((edge) => {
          const targetNode = nodeById.get(edge.target_node_id)
          const templateId = String(targetNode?.template_id ?? '')
          return Boolean(nodeTemplates[templateId]?.recursive_compatible)
        })
        .map((edge) => edge.id),
    )
    if (!removableEdgeIds.size) {
      throw new Error('Manual wiring created a cycle in the execution graph.')
    }
    remainingEdges = remainingEdges.filter((edge) => !removableEdgeIds.has(edge.id))
  }
}
