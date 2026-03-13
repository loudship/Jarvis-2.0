import type {
  CanvasNodeRole,
  ExecutionProjection,
  ExecutionProjectionEdge,
  ExecutionProjectionNode,
  JsonObject,
  LayoutJob,
  LaneKey,
  PipelineBlueprint,
  PipelineBlueprintEdge,
  PipelineBlueprintNode,
  PipelineExecution,
  PipelineNodeRun,
  PipelinePort,
  TriggerKind,
} from '../../types/bridge'
import type { SyntheticExecutionState } from '../../store/executionStore'
import { coerceBlueprint, coerceObject } from '../../store/normalizers'
import type { EditableBlueprintState } from './editableBlueprint'

type ProjectionBuildInput = {
  pipelineExecutions: Record<string, PipelineExecution>
  pipelineNodeRuns: Record<string, PipelineNodeRun>
  syntheticExecutions: Record<string, SyntheticExecutionState>
  topologyRevisions: Record<string, number>
}

const CREATIVE_EXECUTABLES = new Set(['code.exe', 'pycharm64.exe', 'unrealengine.exe', 'unrealeditor.exe'])
const WRITING_EXECUTABLES = new Set(['obsidian.exe', 'winword.exe'])
const VISUAL_EXECUTABLES = new Set(['blender.exe'])

function humanize(value: string): string {
  return value
    .replaceAll(/[_:.]+/g, ' ')
    .replaceAll(/\s+/g, ' ')
    .trim()
    .replace(/\b\w/g, (character) => character.toUpperCase())
}

function ensurePorts(ports: PipelinePort[] | undefined): PipelinePort[] {
  return Array.isArray(ports) ? ports : []
}

function ruleLane(ruleId: string, triggerPayload: JsonObject): LaneKey {
  if (ruleId === 'librarian_context_refresh') {
    return 'creative_development'
  }
  if (ruleId === 'lore_consistency_check') {
    return 'writing_lore'
  }
  if (ruleId === 'flux_lora_prewarming') {
    return 'visual_idle'
  }
  if (ruleId === 'wddm_reflex_guard') {
    return 'hardware_reflex'
  }
  const exeName = String(triggerPayload.exe_name ?? '').trim().toLowerCase()
  if (CREATIVE_EXECUTABLES.has(exeName)) {
    return 'creative_development'
  }
  if (WRITING_EXECUTABLES.has(exeName)) {
    return 'writing_lore'
  }
  if (VISUAL_EXECUTABLES.has(exeName) || String(triggerPayload.source ?? '') === 'idle_duration') {
    return 'visual_idle'
  }
  if (String(triggerPayload.reason ?? '').includes('watchdog')) {
    return 'hardware_reflex'
  }
  return 'system_manual'
}

function inferTriggerKind(triggerPayload: JsonObject, source: string): TriggerKind {
  const sourceHint = String(triggerPayload.source ?? source ?? '').trim().toLowerCase()
  if (sourceHint.includes('idle')) {
    return 'idle'
  }
  if (sourceHint.includes('watchdog') || String(triggerPayload.reason ?? '').includes('watchdog')) {
    return 'watchdog'
  }
  if (triggerPayload.exe_name || triggerPayload.window_title) {
    return 'foreground'
  }
  if (sourceHint.includes('boot')) {
    return 'boot'
  }
  return 'manual'
}

function describeTriggerTitle(ruleId: string, source: string, triggerKind: TriggerKind): string {
  if (ruleId) {
    return `${humanize(ruleId)} Trigger`
  }
  if (source) {
    return `${humanize(source)} Trigger`
  }
  if (triggerKind === 'boot') {
    return 'Boot Sequence Trigger'
  }
  return 'Manual Trigger'
}

function pipelineTitle(execution: PipelineExecution, ruleId: string): string {
  if (ruleId) {
    return humanize(ruleId)
  }
  if (execution.graph_id) {
    return humanize(execution.graph_id)
  }
  return humanize(execution.execution_id)
}

function nodeStatusTitle(node: PipelineBlueprintNode, fallbackId: string): string {
  return node.title ?? node.template_id ?? fallbackId
}

function findNodeRun(nodeRuns: Record<string, PipelineNodeRun>, executionId: string, nodeId: string): PipelineNodeRun | undefined {
  return nodeRuns[`${executionId}:${nodeId}`]
}

function coerceBlueprintNodes(
  execution: PipelineExecution,
  nodeRuns: Record<string, PipelineNodeRun>,
): Array<PipelineBlueprintNode | (PipelineNodeRun & { ports?: PipelinePort[] })> {
  const blueprint = coerceBlueprint(execution.blueprint) as PipelineBlueprint
  const orderedIds =
    blueprint.topological_order ??
    blueprint.nodes?.map((node) => node.id) ??
    Object.values(nodeRuns)
      .filter((nodeRun) => nodeRun.execution_id === execution.execution_id)
      .sort((left, right) => left.ordinal - right.ordinal)
      .map((nodeRun) => nodeRun.node_id)

  const mapped = orderedIds
    .map((nodeId) => blueprint.nodes?.find((candidate) => candidate.id === nodeId))
    .filter((node): node is PipelineBlueprintNode => Boolean(node))

  const presentIds = new Set(mapped.map((node) => node.id))
  const fallbackNodes = Object.values(nodeRuns)
    .filter((nodeRun) => nodeRun.execution_id === execution.execution_id && !presentIds.has(nodeRun.node_id))
    .sort((left, right) => left.ordinal - right.ordinal)

  return [...mapped, ...fallbackNodes]
}

function entryNodeIds(nodes: ExecutionProjectionNode[], edges: ExecutionProjectionEdge[]): string[] {
  const targeted = new Set(edges.map((edge) => edge.target))
  const entryIds = nodes.filter((node) => node.role !== 'trigger' && !targeted.has(node.id)).map((node) => node.id)
  return entryIds.length ? entryIds : nodes.filter((node) => node.role !== 'trigger').slice(0, 1).map((node) => node.id)
}

function isProcessingStatus(status: string): boolean {
  const normalized = String(status).trim().toLowerCase()
  return normalized === 'running' || normalized === 'starting'
}

function activePipelineNodeIds(
  execution: PipelineExecution,
  nodeRuns: Record<string, PipelineNodeRun>,
  workflowNodes: ExecutionProjectionNode[],
): string[] {
  const activeIds = new Set<string>()

  if (execution.current_node_id && isProcessingStatus(execution.status)) {
    activeIds.add(execution.current_node_id)
  }

  for (const nodeRun of Object.values(nodeRuns)) {
    if (nodeRun.execution_id !== execution.execution_id || !isProcessingStatus(nodeRun.status)) {
      continue
    }
    activeIds.add(nodeRun.node_id)
  }

  return workflowNodes.filter((node) => activeIds.has(node.id)).map((node) => node.id)
}

function activeSyntheticNodeIds(execution: SyntheticExecutionState): string[] {
  return execution.nodeOrder.filter((nodeId) => isProcessingStatus(execution.nodeStates[nodeId]?.status ?? ''))
}

function buildPipelineProjection(
  execution: PipelineExecution,
  nodeRuns: Record<string, PipelineNodeRun>,
  topologyRevision: number,
): ExecutionProjection {
  const blueprint = coerceBlueprint(execution.blueprint) as PipelineBlueprint
  const uiContext = coerceObject(blueprint.ui_context)
  const ruleId = String(uiContext.rule_id ?? '').trim().toLowerCase()
  const triggerPayload = coerceObject(uiContext.trigger_payload)
  const laneKey = ruleLane(ruleId, triggerPayload)
  const triggerKind = inferTriggerKind(triggerPayload, execution.source)
  const triggerNode: ExecutionProjectionNode = {
    id: 'trigger',
    title: describeTriggerTitle(ruleId, execution.source, triggerKind),
    templateId: `trigger.${triggerKind}`,
    ports: [],
    role: 'trigger',
    ordinal: 0,
  }

  const workflowNodes = coerceBlueprintNodes(execution, nodeRuns).map((node, index) => {
    const blueprintNode = node as PipelineBlueprintNode
    const fallbackNodeRun = node as PipelineNodeRun
    return {
      id: blueprintNode.id ?? fallbackNodeRun.node_id,
      title: blueprintNode.id ? nodeStatusTitle(blueprintNode, blueprintNode.id) : fallbackNodeRun.template_id || fallbackNodeRun.node_id,
      templateId: blueprintNode.id ? blueprintNode.template_id : fallbackNodeRun.template_id || 'unknown',
      ports: ensurePorts(blueprintNode.id ? blueprintNode.ports : []),
      role: 'task' as CanvasNodeRole,
      ordinal: index + 1,
    }
  })

  const workflowEdges: ExecutionProjectionEdge[] = (blueprint.edges ?? []).map((edge: PipelineBlueprintEdge) => ({
    id: edge.id,
    source: edge.source_node_id,
    target: edge.target_node_id,
    sourceHandle: edge.source_port_id || undefined,
    targetHandle: edge.target_port_id || undefined,
  }))

  const nodes = [triggerNode, ...workflowNodes]
  const edges = [
    ...entryNodeIds(workflowNodes, workflowEdges).map((nodeId, index) => ({
      id: `trigger->${nodeId}:${index + 1}`,
      source: 'trigger',
      target: nodeId,
    })),
    ...workflowEdges,
  ]

  return {
    projectionId: execution.execution_id,
    executionId: execution.execution_id,
    aggregateId: execution.execution_id,
    graphId: execution.graph_id || execution.execution_id,
    title: pipelineTitle(execution, ruleId),
    family: 'pipeline',
    triggerKind,
    laneKey,
    topologyRevision,
    entryNodeIds: entryNodeIds(nodes, edges),
    nodeIds: nodes.map((node) => node.id),
    edgeIds: edges.map((edge) => edge.id),
    activeNodeIds: activePipelineNodeIds(execution, nodeRuns, workflowNodes),
    nodes,
    edges,
    isSingleNode: workflowNodes.length <= 1,
    status: execution.status,
    source: execution.source,
    currentNodeId: execution.current_node_id,
    updatedAt: Number(execution.updated_at ?? execution.started_at ?? execution.created_at ?? Date.now()),
  }
}

function buildSyntheticProjection(execution: SyntheticExecutionState, topologyRevision: number): ExecutionProjection {
  const nodes = execution.nodeOrder.map((nodeId) => {
    const node = execution.nodeStates[nodeId]
    return {
      id: node.node_id,
      title: node.title,
      templateId: node.template_id,
      ports: node.ports,
      role: node.role,
      ordinal: node.ordinal,
    } satisfies ExecutionProjectionNode
  })
  const edges = execution.edges.map((edge) => ({
    id: edge.id,
    source: edge.source,
    target: edge.target,
  }))

  return {
    projectionId: execution.executionId,
    executionId: execution.executionId,
    aggregateId: execution.executionId,
    graphId: execution.executionId,
    title: execution.title,
    family: execution.family,
    triggerKind: execution.triggerKind,
    laneKey: execution.laneKey,
    topologyRevision,
    entryNodeIds: entryNodeIds(nodes, edges),
    nodeIds: nodes.map((node) => node.id),
    edgeIds: edges.map((edge) => edge.id),
    activeNodeIds: activeSyntheticNodeIds(execution),
    nodes,
    edges,
    isSingleNode: nodes.filter((node) => node.role !== 'trigger').length <= 1,
    status: execution.status,
    source: execution.source,
    currentNodeId: execution.currentNodeId,
    updatedAt: execution.updatedAt,
  }
}

export function buildExecutionProjections(input: ProjectionBuildInput): Record<string, ExecutionProjection> {
  const projections: Record<string, ExecutionProjection> = {}

  for (const execution of Object.values(input.pipelineExecutions)) {
    projections[execution.execution_id] = buildPipelineProjection(
      execution,
      input.pipelineNodeRuns,
      input.topologyRevisions[execution.execution_id] ?? 1,
    )
  }

  for (const execution of Object.values(input.syntheticExecutions)) {
    projections[execution.executionId] = buildSyntheticProjection(
      execution,
      input.topologyRevisions[execution.executionId] ?? 1,
    )
  }

  return projections
}

function nodeSize(node: ExecutionProjectionNode): { width: number; height: number } {
  if (node.role === 'trigger') {
    return { width: 220, height: 132 }
  }
  if (node.role === 'boot_step') {
    return { width: 244, height: 156 }
  }
  const portRows = Math.max(1, Math.ceil(node.ports.length / 2))
  return { width: 304, height: 196 + portRows * 22 }
}

export function buildLayoutJobs(
  projections: Record<string, ExecutionProjection>,
  previousLayouts: Record<string, Record<string, { x: number; y: number }>>,
  sizeOverrides: Record<string, Record<string, { width: number; height: number }>>,
  editableBlueprints: Record<string, EditableBlueprintState> = {},
): LayoutJob[] {
  return Object.values(projections)
    .sort((left, right) => right.updatedAt - left.updatedAt)
    .map((projection) => {
      const editable = editableBlueprints[projection.projectionId]
      const triggerNodes = projection.nodes.filter((node) => node.role === 'trigger')
      const nodes =
        projection.family === 'pipeline' && editable
          ? [
              ...triggerNodes,
              ...(editable.draft.nodes ?? []).map(
                (node, index) =>
                  ({
                    id: node.id,
                    role: 'task' as CanvasNodeRole,
                    title: String(node.title ?? node.id),
                    templateId: String(node.template_id),
                    ports: node.ports ?? [],
                    ordinal: index + 1,
                  }) satisfies ExecutionProjectionNode,
              ),
            ]
          : projection.nodes
      const edges =
        projection.family === 'pipeline' && editable
          ? [
              ...projection.edges.filter((edge) => edge.source === 'trigger' || edge.target === 'trigger'),
              ...(editable.draft.edges ?? []).map((edge) => ({
                id: edge.id,
                source: edge.source_node_id,
                target: edge.target_node_id,
              })),
            ]
          : projection.edges

      return {
        projectionId: projection.projectionId,
        executionId: projection.executionId,
        topologyRevision: projection.topologyRevision,
        family: projection.family,
        laneKey: projection.laneKey,
        updatedAt: projection.updatedAt,
        previousLayout: previousLayouts[projection.projectionId],
        nodes: nodes.map((node) => ({
          id: node.id,
          role: node.role,
          ...(sizeOverrides[projection.projectionId]?.[node.id] ??
            (projection.family === 'pipeline' && editable
              ? {
                  width: Math.round(Number((editable.draft.nodes ?? []).find((draftNode) => draftNode.id === node.id)?.size?.width ?? nodeSize(node).width)),
                  height: Math.round(Number((editable.draft.nodes ?? []).find((draftNode) => draftNode.id === node.id)?.size?.height ?? nodeSize(node).height)),
                }
              : nodeSize(node))),
        })),
        edges: edges.map((edge) => ({
          id: edge.id,
          source: edge.source,
          target: edge.target,
        })),
      }
    })
}
