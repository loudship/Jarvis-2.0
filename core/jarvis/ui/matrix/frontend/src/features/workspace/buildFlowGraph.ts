import type { Edge, Node } from '@xyflow/react'

import type { ExecutionProjection, LaneKey, LayoutJob, LayoutResult } from '../../types/bridge'
import type { ExecutionNodeData } from './ExecutionNode'

type FlowGraph = {
  nodes: Node<ExecutionNodeData>[]
  edges: Edge[]
}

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
    for (const node of projection.nodes) {
      nodes.push({
        id: `${projection.projectionId}:${node.id}`,
        type: 'executionNode',
        position: positions[node.id] ?? { x: 120, y: 120 },
        draggable: false,
        selectable: true,
        data: {
          executionId: projection.executionId,
          nodeId: node.id,
          title: node.title,
          templateId: node.templateId,
          ports: node.ports,
          kind: node.role,
          laneKey: projection.laneKey,
          ordinal: node.ordinal,
        },
      })
    }
    for (const edge of projection.edges) {
      const isActive = ['running', 'starting'].includes(String(projection.status).toLowerCase())
      edges.push({
        id: `${projection.projectionId}:${edge.id}`,
        source: `${projection.projectionId}:${edge.source}`,
        target: `${projection.projectionId}:${edge.target}`,
        sourceHandle: edge.sourceHandle,
        targetHandle: edge.targetHandle,
        animated: isActive,
        className: isActive
          ? 'stroke-violet-400/70 stroke-[1.7px] drop-shadow-[0_0_12px_rgba(34,211,238,0.28)]'
          : 'stroke-cyan-300/42 stroke-[1.4px]',
      })
    }
  }

  return { nodes, edges }
}
