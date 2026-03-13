import type {
  BridgeCommand,
  BridgeRuleTarget,
  JsonObject,
  PipelineBlueprint,
  PipelineBlueprintNode,
  PipelinePort,
  SubmitBlueprintCommand,
  ExecutionProjection,
  UpdateBlueprintCommand,
} from '../../types/bridge'
import type { QueuedBridgeCommandMeta } from '../../store/transportStore'
import { cloneBlueprint } from './editableBlueprint'
import { coerceObject } from '../../store/normalizers'

const WORKSPACE_ROOT = 'C:/Jarvis/workspace'
const COMMAND_SURFACE = 'command_terminal'
const PROMPT_INJECTION_PRIORITY = ['prompt', 'draft', 'query', 'topic', 'payload']

type BuildBlueprintCommandInput = {
  prompt: string
  projection: ExecutionProjection | undefined
  blueprint: PipelineBlueprint | null
  sourceExecutionId: string
  uiSessionId: string
  heartbeatKey: string
}

type BuildUpdateBlueprintCommandInput = {
  graphId: string
  sourceExecutionId: string
  uiSessionId: string
  deltaManifest: UpdateBlueprintCommand['delta_manifest']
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

type BuildUpdateBlueprintResult =
  | {
      ok: true
      command: UpdateBlueprintCommand
      meta: QueuedBridgeCommandMeta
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

function ensureTopologicalOrder(blueprint: PipelineBlueprint): string[] {
  const current = Array.isArray(blueprint.topological_order) ? blueprint.topological_order.map(String) : []
  const nodeIds = (blueprint.nodes ?? []).map((node) => node.id)
  const orderedIds = current.filter((nodeId) => nodeIds.includes(nodeId))
  const missingIds = nodeIds.filter((nodeId) => !orderedIds.includes(nodeId))
  return [...orderedIds, ...missingIds]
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

export function buildUpdateBlueprintCommand(input: BuildUpdateBlueprintCommandInput): BuildUpdateBlueprintResult {
  if (!input.graphId || !input.sourceExecutionId) {
    return { ok: false, error: 'A selected pipeline blueprint is required before layout can be saved.' }
  }

  const hasChanges =
    input.deltaManifest.created_nodes.length ||
    input.deltaManifest.updated_nodes.length ||
    input.deltaManifest.deleted_nodes.length ||
    input.deltaManifest.updated_edges.length
  if (!hasChanges) {
    return { ok: false, error: 'No local layout changes are waiting to be saved.' }
  }

  const commandId = createCommandId()
  return {
    ok: true,
    command: {
      command_id: commandId,
      action: 'UPDATE_BLUEPRINT',
      graph_id: input.graphId,
      source_execution_id: input.sourceExecutionId,
      ui_session_id: input.uiSessionId,
      delta_manifest: input.deltaManifest,
      source: 'matrix_frontend',
    },
    meta: {
      issuedBy: 'command_terminal',
    },
  }
}

export function buildBlueprintSubmissionCommand(input: BuildBlueprintCommandInput): BuildBlueprintCommandResult {
  const { prompt, projection, blueprint, sourceExecutionId, uiSessionId, heartbeatKey } = input

  if (!projection || projection.family !== 'pipeline') {
    return { ok: false, error: 'The selected projection is monitoring-only and cannot be executed.' }
  }

  if (!blueprint?.nodes?.length) {
    return { ok: false, error: 'The selected canvas graph does not expose a runnable blueprint.' }
  }

  const draftBlueprint = cloneBlueprint(blueprint)
  const baseNodes = (draftBlueprint.nodes ?? []).map(cloneBlueprintNode)
  const mergedEdges = [...(draftBlueprint.edges ?? [])]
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
    draftBlueprint.topological_order = [injectedNode.id, ...ensureTopologicalOrder(draftBlueprint)]
  } else {
    draftBlueprint.topological_order = ensureTopologicalOrder(draftBlueprint)
  }

  const executionId = createExecutionId()
  const graphId = String(draftBlueprint.graph_id ?? projection.graphId ?? createGraphId())
  const submittedAt = toIsoTimestamp()
  const targetedNodeIds = new Set(mergedEdges.map((edge) => edge.target_node_id))
  const entryNodeIds = baseNodes
    .filter((node) => !targetedNodeIds.has(node.id))
    .map((node) => node.id)
  const optimisticEntryNodeIds = entryNodeIds.length ? entryNodeIds : draftBlueprint.topological_order.slice(0, 1)
  const uiContext: JsonObject = {
    ...coerceObject(draftBlueprint.ui_context),
    source: 'matrix_frontend',
    surface: COMMAND_SURFACE,
    prompt: promptText,
    target_kind: 'canvas_blueprint',
    target_id: projection.projectionId,
    workspace_root: WORKSPACE_ROOT,
    node_count: baseNodes.length,
    edge_count: mergedEdges.length,
    source_execution_id: sourceExecutionId,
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
      topological_order: draftBlueprint.topological_order,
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
