import type { Edge, Node } from '@xyflow/react'

import type { ExecutionProjection, LaneKey, LayoutJob, LayoutResult } from '../../types/bridge'
import type { ExecutionNodeData } from './ExecutionNode'
import type { EditableBlueprintState } from './editableBlueprint'

type FlowGraph = {
  nodes: Node<ExecutionNodeData>[]
  edges: Edge[]
}

type NodeSizeLookup = Record<string, Record<string, { width: number; height: number }>>
type ManualEdgeLookup = Record<
  string,
  Record<
    string,
    {
      id: string
      source: string
      target: string
      sourceHandle?: string
      targetHandle?: string
    }
  >
>
type OptimisticNodeLookup = Record<string, string[]>
type EditableBlueprintLookup = Record<string, EditableBlueprintState>
type MaterializingNodeLookup = Record<string, Record<string, true>>

const LANE_ORDER: LaneKey[] = [
  'creative_development',
  'writing_lore',
  'visual_idle',
  'hardware_reflex',
  'system_manual',
]

const LANE_Y: Record<LaneKey, number> = {
  creative_development: 120,
  writing_lore: 540,
  visual_idle: 960,
  hardware_reflex: 1380,
  system_manual: 1800,
}

export function defaultLaneOrder(): LaneKey[] {
  return [...LANE_ORDER]
}

export function buildFallbackLayout(jobs: LayoutJob[], laneOrder: LaneKey[] = defaultLaneOrder()): LayoutResult[] {
  const laneOffsets = new Map<LaneKey, number>(laneOrder.map((laneKey) => [laneKey, 120]))
  return jobs.map((job) => {
    const baseX = laneOffsets.get(job.laneKey) ?? 120
    const baseY = LANE_Y[job.laneKey] ?? 120
    const positions = Object.fromEntries(
      job.nodes.map((node, index) => [
        node.id,
        {
          x: baseX + index * 360,
          y: baseY + (index % 2) * 26,
        },
      ]),
    )
    const width = Math.max(320, job.nodes.length * 360)
    laneOffsets.set(job.laneKey, baseX + width + 140)
    return {
      projectionId: job.projectionId,
      executionId: job.executionId,
      topologyRevision: job.topologyRevision,
      laneKey: job.laneKey,
      positions,
      bounds: {
        x: baseX,
        y: baseY,
        width,
        height: 280,
      },
    }
  })
}

export function buildFlowGraph(
  projections: Record<string, ExecutionProjection>,
  layoutResults: LayoutResult[],
  sizeOverrides: NodeSizeLookup = {},
  manualEdgeOverrides: ManualEdgeLookup = {},
  optimisticNodeActivity: OptimisticNodeLookup = {},
  editableBlueprints: EditableBlueprintLookup = {},
  selectedProjectionId = '',
  materializingNodes: MaterializingNodeLookup = {},
): FlowGraph {
  const positionLookup = new Map(layoutResults.map((result) => [result.projectionId, result.positions]))
  const nodes: Node<ExecutionNodeData>[] = []
  const edges: Edge[] = []

  for (const result of layoutResults) {
    const projection = projections[result.projectionId]
    if (!projection) {
      continue
    }
    const positions = positionLookup.get(projection.projectionId) ?? {}
    const editable = editableBlueprints[projection.projectionId]
    const editableNodeLookup = new Map((editable?.draft.nodes ?? []).map((node) => [node.id, node]))
    const projectionNodes =
      projection.family === 'pipeline' && editable
        ? [
            ...projection.nodes.filter((node) => node.role === 'trigger'),
            ...(editable.draft.nodes ?? []).map((node, index) => ({
              id: node.id,
              title: String(node.title ?? node.id),
              templateId: String(node.template_id),
              ports: node.ports ?? [],
              role: 'task' as const,
              ordinal: index + 1,
            })),
          ]
        : projection.nodes
    for (const node of projectionNodes) {
      const editableNode = editableNodeLookup.get(node.id)
      const size = sizeOverrides[projection.projectionId]?.[node.id]
      const isEditableProjection = projection.family === 'pipeline' && projection.projectionId === selectedProjectionId
      nodes.push({
        id: `${projection.projectionId}:${node.id}`,
        type: 'executionNode',
        position: positions[node.id] ?? { x: 120, y: 120 },
        draggable: isEditableProjection && node.role !== 'trigger',
        dragHandle: '.node-drag-handle',
        selectable: true,
        width: size?.width,
        height: size?.height,
        style: size
          ? {
              width: size.width,
              height: size.height,
            }
          : editableNode?.size
            ? {
                width: Number(editableNode.size.width ?? 0),
                height: Number(editableNode.size.height ?? 0),
              }
          : undefined,
        data: {
          executionId: projection.executionId,
          graphId: projection.graphId,
          nodeId: node.id,
          title: node.title,
          templateId: node.templateId,
          ports: node.ports,
          kind: node.role,
          laneKey: projection.laneKey,
          ordinal: node.ordinal,
          bypassed: Boolean(editableNode?.runtime && 'bypassed' in editableNode.runtime ? editableNode.runtime.bypassed : false),
          materializing: Boolean(materializingNodes[projection.projectionId]?.[node.id]),
          isEditableProjection,
        },
      })
    }
    const projectionEdges =
      projection.family === 'pipeline' && editable
        ? [
            ...projection.edges.filter((edge) => edge.source === 'trigger' || edge.target === 'trigger'),
            ...(editable.draft.edges ?? []).map((edge) => ({
              id: edge.id,
              source: edge.source_node_id,
              target: edge.target_node_id,
              sourceHandle: edge.source_port_id || undefined,
              targetHandle: edge.target_port_id || undefined,
            })),
          ]
        : [
            ...projection.edges,
            ...Object.values(manualEdgeOverrides[projection.projectionId] ?? {}),
          ]
    const optimisticNodeIds = new Set(optimisticNodeActivity[projection.projectionId] ?? [])

    for (const edge of projectionEdges) {
      const isActive =
        projection.activeNodeIds.includes(edge.source) ||
        projection.activeNodeIds.includes(edge.target) ||
        optimisticNodeIds.has(edge.source) ||
        optimisticNodeIds.has(edge.target)
      edges.push({
        id: `${projection.projectionId}:${edge.id}`,
        source: `${projection.projectionId}:${edge.source}`,
        target: `${projection.projectionId}:${edge.target}`,
        sourceHandle: edge.sourceHandle,
        targetHandle: edge.targetHandle,
        animated: isActive,
        className: isActive
          ? 'stroke-cyan-300/70 stroke-[1.9px] drop-shadow-[0_0_16px_rgba(34,211,238,0.42)]'
          : 'stroke-cyan-300/42 stroke-[1.4px]',
      })
    }
  }

  return { nodes, edges }
}
