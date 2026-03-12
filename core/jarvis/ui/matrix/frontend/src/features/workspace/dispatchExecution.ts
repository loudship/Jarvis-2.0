import type {
  BridgeCommand,
  BridgeRuleTarget,
  JsonObject,
  PipelineBlueprint,
  PipelineBlueprintEdge,
  PipelineBlueprintNode,
  PipelineExecution,
  PipelinePort,
  SubmitBlueprintCommand,
  ExecutionProjection,
} from '../../types/bridge'
import type { QueuedBridgeCommandMeta } from '../../store/transportStore'
import { coerceBlueprint, coerceObject } from '../../store/normalizers'

const WORKSPACE_ROOT = 'C:/Jarvis/workspace'
const COMMAND_SURFACE = 'command_terminal'
const PROMPT_INJECTION_PRIORITY = ['prompt', 'draft', 'query', 'topic', 'payload']

type ManualEdgeOverride = {
  id: string
  source: string
  target: string
  sourceHandle?: string
  targetHandle?: string
}

type NodePositionOverride = { x: number; y: number }
type NodeSizeOverride = { width: number; height: number }

type BuildBlueprintCommandInput = {
  prompt: string
  projection: ExecutionProjection | undefined
  execution: PipelineExecution | undefined
  uiSessionId: string
  heartbeatKey: string
  positionOverrides: Record<string, NodePositionOverride>
  sizeOverrides: Record<string, NodeSizeOverride>
  manualEdgeOverrides: Record<string, ManualEdgeOverride>
}

type BuildBlueprintCommandResult =
  | {
      ok: true
      command: SubmitBlueprintCommand
      meta: QueuedBridgeCommandMeta
      focusProjectionId: string
    }
  | {
      ok: false
      error: string
    }

type BuildRuleCommandResult =
  | {
      ok: true
      command: BridgeCommand
      meta: QueuedBridgeCommandMeta
    }
  | {
      ok: false
      error: string
    }

function createUuid(prefix: string): string {
  return globalThis.crypto?.randomUUID?.() ?? `${prefix}-${Date.now()}-${Math.random().toString(16).slice(2, 10)}`
}

function toIsoTimestamp(): string {
  return new Date().toISOString()
}

export function createCommandId(): string {
  return createUuid('matrix')
}

function createExecutionId(): string {
  return createUuid('execution')
}

function createGraphId(): string {
  return `graph_${createUuid('graph').replace(/[^a-zA-Z0-9]/g, '').slice(0, 12)}`
}

function isPipelineBlueprint(value: PipelineExecution['blueprint']): value is PipelineBlueprint {
  const blueprint = coerceBlueprint(value)
  return Array.isArray(blueprint.nodes) && Array.isArray(blueprint.edges)
}

function normalizePorts(ports: PipelinePort[] | undefined): PipelinePort[] {
  return Array.isArray(ports) ? ports.map((port) => ({ ...port })) : []
}

function cloneBlueprintNode(node: PipelineBlueprintNode): PipelineBlueprintNode {
  return {
    ...node,
    position: node.position ? { ...node.position } : undefined,
    size: node.size ? { ...node.size } : undefined,
    ports: normalizePorts(node.ports),
    config: coerceObject(node.config),
    runtime: coerceObject(node.runtime),
  }
}

function cloneBlueprintEdge(edge: PipelineBlueprintEdge): PipelineBlueprintEdge {
  return {
    ...edge,
  }
}

function sourcePriorityPort(node: PipelineBlueprintNode): string {
  const outputs = normalizePorts(node.ports).filter((port) => port.direction === 'output')
  if (!outputs.length) {
    return ''
  }
  const preferred = outputs.find((port) => ['text', 'json', 'any'].includes(String(port.port_type ?? '').toLowerCase()))
  return preferred?.id ?? outputs[0].id
}

function targetPriorityPort(node: PipelineBlueprintNode): string {
  const inputs = normalizePorts(node.ports).filter((port) => port.direction === 'input')
  if (!inputs.length) {
    return ''
  }

  for (const portId of PROMPT_INJECTION_PRIORITY) {
    const match = inputs.find((port) => port.id === portId)
    if (match) {
      return match.id
    }
  }

  const typed = inputs.find((port) => ['text', 'any'].includes(String(port.port_type ?? '').toLowerCase()))
  return typed?.id ?? inputs[0].id
}

function topologicalSort(nodes: PipelineBlueprintNode[], edges: PipelineBlueprintEdge[]): string[] {
  const ordering = new Map(nodes.map((node, index) => [node.id, index]))
  const adjacency = new Map<string, string[]>()
  const inDegree = new Map<string, number>()

  for (const node of nodes) {
    adjacency.set(node.id, [])
    inDegree.set(node.id, 0)
  }

  for (const edge of edges) {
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

  if (ordered.length !== nodes.length) {
    throw new Error('Manual wiring created a cycle in the execution graph.')
  }

  return ordered
}

function buildInjectedUserNode(prompt: string, targets: PipelineBlueprintNode[]): PipelineBlueprintNode {
  const xs = targets.map((node) => Number(node.position?.x ?? 0))
  const ys = targets.map((node) => Number(node.position?.y ?? 0))
  const minX = xs.length ? Math.min(...xs) : 120
  const avgY = ys.length ? ys.reduce((sum, value) => sum + value, 0) / ys.length : 120

  return {
    id: 'user_input_terminal',
    template_id: 'user_input',
    title: 'User Input',
    position: {
      x: Math.round(minX - 280),
      y: Math.round(avgY),
    },
    size: {
      width: 220,
      height: 120,
    },
    ports: [
      {
        id: 'prompt',
        name: 'Prompt',
        direction: 'output',
        port_type: 'text',
        multiple: true,
      },
    ],
    config: {
      prompt,
      source: COMMAND_SURFACE,
    },
    runtime: {},
  }
}

export function buildRuleTriggerCommand(prompt: string, ruleTarget: BridgeRuleTarget): BuildRuleCommandResult {
  const commandId = createCommandId()
  return {
    ok: true,
    command: {
      command_id: commandId,
      action: 'MANUAL_TRIGGER',
      rule_id: ruleTarget.rule_id,
      trigger_payload: {
        prompt,
        source: COMMAND_SURFACE,
        surface: 'matrix_frontend',
        workspace_root: WORKSPACE_ROOT,
        timestamp: Math.floor(Date.now() / 1000),
      },
      source: 'matrix_frontend',
    },
    meta: {
      issuedBy: 'command_terminal',
    },
  }
}

export function buildBlueprintSubmissionCommand(input: BuildBlueprintCommandInput): BuildBlueprintCommandResult {
  const { prompt, projection, execution, uiSessionId, heartbeatKey, positionOverrides, sizeOverrides, manualEdgeOverrides } = input

  if (!projection || projection.family !== 'pipeline') {
    return { ok: false, error: 'The selected projection is monitoring-only and cannot be executed.' }
  }

  if (!execution || !isPipelineBlueprint(execution.blueprint)) {
    return { ok: false, error: 'The selected canvas graph does not expose a runnable blueprint.' }
  }

  const blueprint = coerceBlueprint(execution.blueprint) as PipelineBlueprint
  const baseNodes = (blueprint.nodes ?? []).map((node) => {
    const cloned = cloneBlueprintNode(node)
    const positionOverride = positionOverrides[cloned.id]
    const sizeOverride = sizeOverrides[cloned.id]
    if (positionOverride) {
      cloned.position = { ...positionOverride }
    }
    if (sizeOverride) {
      cloned.size = { ...sizeOverride }
    }
    return cloned
  })

  if (!baseNodes.length) {
    return { ok: false, error: 'The selected blueprint is missing node definitions.' }
  }

  const nodeLookup = new Map(baseNodes.map((node) => [node.id, node]))
  const baseEdges = (blueprint.edges ?? []).map(cloneBlueprintEdge)
  const mergedEdges = [
    ...baseEdges,
    ...Object.values(manualEdgeOverrides).map((edge) => ({
      id: edge.id,
      source_node_id: edge.source,
      source_port_id: edge.sourceHandle ?? '',
      target_node_id: edge.target,
      target_port_id: edge.targetHandle ?? '',
      port_type: '',
    })),
  ]

  const promptText = prompt.trim()
  const existingPromptSource = baseNodes.find((node) => node.template_id === 'user_input')

  if (promptText && existingPromptSource) {
    existingPromptSource.config = {
      ...coerceObject(existingPromptSource.config),
      prompt: promptText,
      source: COMMAND_SURFACE,
    }
  }

  if (promptText && !existingPromptSource) {
    const incomingTargets = new Set(mergedEdges.map((edge) => edge.target_node_id))
    const entryNodes = baseNodes.filter((node) => !incomingTargets.has(node.id))
    const compatibleTargets = entryNodes
      .map((node) => ({
        node,
        targetPortId: targetPriorityPort(node),
      }))
      .filter((item) => item.targetPortId)

    if (!compatibleTargets.length) {
      return {
        ok: false,
        error: 'The selected canvas graph has no compatible entry input for the terminal prompt.',
      }
    }

    const injectedNode = buildInjectedUserNode(promptText, compatibleTargets.map((item) => item.node))
    baseNodes.unshift(injectedNode)
    nodeLookup.set(injectedNode.id, injectedNode)
    mergedEdges.unshift(
      ...compatibleTargets.map((item) => ({
        id: `${injectedNode.id}:prompt->${item.node.id}:${item.targetPortId}`,
        source_node_id: injectedNode.id,
        source_port_id: sourcePriorityPort(injectedNode) || 'prompt',
        target_node_id: item.node.id,
        target_port_id: item.targetPortId,
        port_type: 'text',
      })),
    )
  }

  let topologicalOrder: string[]
  try {
    topologicalOrder = topologicalSort(baseNodes, mergedEdges)
  } catch (error) {
    return {
      ok: false,
      error: error instanceof Error ? error.message : 'The execution graph is cyclic and cannot be submitted.',
    }
  }

  const executionId = createExecutionId()
  const graphId = createGraphId()
  const submittedAt = toIsoTimestamp()
  const targetedNodeIds = new Set(mergedEdges.map((edge) => edge.target_node_id))
  const entryNodeIds = baseNodes
    .filter((node) => !targetedNodeIds.has(node.id))
    .map((node) => node.id)
  const optimisticEntryNodeIds = entryNodeIds.length ? entryNodeIds : topologicalOrder.slice(0, 1)
  const uiContext: JsonObject = {
    ...coerceObject(blueprint.ui_context),
    source: 'matrix_frontend',
    surface: COMMAND_SURFACE,
    prompt: promptText,
    target_kind: 'canvas_blueprint',
    target_id: projection.projectionId,
    workspace_root: WORKSPACE_ROOT,
    node_count: baseNodes.length,
    edge_count: mergedEdges.length,
    source_execution_id: execution.execution_id,
    entry_node_ids: optimisticEntryNodeIds,
  }

  const commandId = createCommandId()
  return {
    ok: true,
    command: {
      command_id: commandId,
      action: 'SUBMIT_BLUEPRINT',
      execution_id: executionId,
      graph_id: graphId,
      ui_session_id: uiSessionId,
      heartbeat_key: heartbeatKey,
      submitted_at: submittedAt,
      topological_order: topologicalOrder,
      nodes: baseNodes,
      edges: mergedEdges,
      ui_context: uiContext,
      source: 'matrix_frontend',
    },
    meta: {
      issuedBy: 'command_terminal',
      projectionId: executionId,
      entryNodeIds: optimisticEntryNodeIds,
    },
    focusProjectionId: executionId,
  }
}
