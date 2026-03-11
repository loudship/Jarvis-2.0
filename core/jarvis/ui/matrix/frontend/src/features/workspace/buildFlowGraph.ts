import type { Edge, Node } from '@xyflow/react'

import type { PipelineBlueprint, PipelineBlueprintNode, PipelineExecution, PipelineNodeRun } from '../../types/bridge'
import type { ExecutionNodeData } from './ExecutionNode'

type FlowGraph = {
  nodes: Node<ExecutionNodeData>[]
  edges: Edge[]
}

function coerceBlueprint(value: PipelineExecution['blueprint']): PipelineBlueprint {
  if (value && typeof value === 'object' && !Array.isArray(value)) {
    return value as PipelineBlueprint
  }
  return {}
}

function defaultPosition(ordinal: number): { x: number; y: number } {
  const row = Math.floor(ordinal / 3)
  const column = ordinal % 3
  return {
    x: 140 + column * 320,
    y: 100 + row * 220,
  }
}

function nodeStatus(execution: PipelineExecution, nodeRun: PipelineNodeRun | undefined, nodeId: string): string {
  if (nodeRun?.status) {
    return nodeRun.status
  }
  if (execution.current_node_id === nodeId && execution.status === 'running') {
    return 'running'
  }
  if (execution.status === 'completed') {
    return 'completed'
  }
  if (execution.status === 'failed') {
    return 'failed'
  }
  return 'queued'
}

function toFlowNode(
  execution: PipelineExecution,
  blueprintNode: PipelineBlueprintNode,
  nodeRun: PipelineNodeRun | undefined,
  ordinal: number,
): Node<ExecutionNodeData> {
  return {
    id: blueprintNode.id,
    type: 'executionNode',
    position: blueprintNode.position ?? defaultPosition(ordinal),
    data: {
      title: blueprintNode.title ?? blueprintNode.template_id ?? blueprintNode.id,
      templateId: blueprintNode.template_id,
      status: nodeStatus(execution, nodeRun, blueprintNode.id),
      summary: nodeRun?.summary ?? '',
      error: nodeRun?.error ?? '',
      ordinal,
      isActive: execution.current_node_id === blueprintNode.id,
      ports: blueprintNode.ports ?? [],
    },
  }
}

function toFallbackNode(execution: PipelineExecution, nodeRun: PipelineNodeRun, ordinal: number): Node<ExecutionNodeData> {
  return {
    id: nodeRun.node_id,
    type: 'executionNode',
    position: defaultPosition(ordinal),
    data: {
      title: nodeRun.template_id || nodeRun.node_id,
      templateId: nodeRun.template_id || 'unknown',
      status: nodeStatus(execution, nodeRun, nodeRun.node_id),
      summary: nodeRun.summary,
      error: nodeRun.error,
      ordinal,
      isActive: execution.current_node_id === nodeRun.node_id,
      ports: [],
    },
  }
}

export function buildFlowGraph(execution: PipelineExecution | undefined, nodeRuns: PipelineNodeRun[]): FlowGraph {
  if (!execution) {
    return { nodes: [], edges: [] }
  }

  const blueprint = coerceBlueprint(execution.blueprint)
  const nodesById = new Map(nodeRuns.map((nodeRun) => [nodeRun.node_id, nodeRun]))
  const orderedNodeIds = blueprint.topological_order ?? blueprint.nodes?.map((node) => node.id) ?? nodeRuns.map((nodeRun) => nodeRun.node_id)
  const blueprintNodes = blueprint.nodes ?? []
  const presentNodeIds = new Set<string>()

  const nodes = orderedNodeIds
    .map((nodeId, ordinal) => {
      const blueprintNode = blueprintNodes.find((candidate) => candidate.id === nodeId)
      if (!blueprintNode) {
        return undefined
      }
      presentNodeIds.add(nodeId)
      return toFlowNode(execution, blueprintNode, nodesById.get(nodeId), ordinal)
    })
    .filter((node): node is Node<ExecutionNodeData> => Boolean(node))

  for (const nodeRun of nodeRuns) {
    if (presentNodeIds.has(nodeRun.node_id)) {
      continue
    }
    nodes.push(toFallbackNode(execution, nodeRun, nodes.length))
  }

  const edges: Edge[] = (blueprint.edges ?? []).map((edge) => ({
    id: edge.id,
    source: edge.source_node_id,
    sourceHandle: edge.source_port_id || undefined,
    target: edge.target_node_id,
    targetHandle: edge.target_port_id || undefined,
    animated: execution.current_node_id === edge.target_node_id && execution.status === 'running',
    style: {
      stroke: 'rgba(77, 228, 255, 0.58)',
      strokeWidth: 1.4,
    },
  }))

  return { nodes, edges }
}
