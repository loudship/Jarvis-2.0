import { create } from 'zustand'

import type {
  BridgeBootstrapPayload,
  CanvasNodeRole,
  ExecutionFamily,
  JournalEvent,
  JsonObject,
  JsonValue,
  LaneKey,
  NodeTemplateManifest,
  PipelineBlueprint,
  PipelineExecution,
  PipelineNodeRun,
  PipelinePort,
  PipelineResult,
  TriggerKind,
} from '../types/bridge'
import { coerceBlueprint, coerceObject, normalizeExecution, normalizeNodeRun, normalizePipelineResult, parseJsonValue } from './normalizers'

export type SyntheticNodeState = {
  execution_id: string
  node_id: string
  title: string
  template_id: string
  ordinal: number
  role: CanvasNodeRole
  ports: PipelinePort[]
  status: string
  summary: string
  error: string
  started_at?: number | null
  finished_at?: number | null
  updated_at?: number | null
}

export type ExecutionNodeRuntime = SyntheticNodeState | PipelineNodeRun

export type SyntheticExecutionState = {
  executionId: string
  title: string
  family: ExecutionFamily
  laneKey: LaneKey
  triggerKind: TriggerKind
  source: string
  status: string
  currentNodeId: string
  updatedAt: number
  nodeOrder: string[]
  nodeStates: Record<string, SyntheticNodeState>
  edges: Array<{
    id: string
    source: string
    target: string
  }>
}

export type ExecutionStoreState = {
  pipelineExecutions: Record<string, PipelineExecution>
  pipelineNodeRuns: Record<string, PipelineNodeRun>
  pipelineResults: Record<string, PipelineResult[]>
  syntheticExecutions: Record<string, SyntheticExecutionState>
  nodeTemplates: Record<string, NodeTemplateManifest>
  topologyRevisions: Record<string, number>
  runtimeRevisions: Record<string, number>
  topologyKeys: Record<string, string>
  ingestBootstrap: (payload: BridgeBootstrapPayload) => void
  ingestJournalEvents: (events: JournalEvent[]) => void
}

const RULE_SYNTHETIC_TEMPLATES = {
  flux_lora_prewarming: {
    executionId: 'rule:flux_lora_prewarming',
    title: 'FLUX LoRA Prewarming',
    laneKey: 'visual_idle' as LaneKey,
    triggerKind: 'idle' as TriggerKind,
    actionNodeId: 'prewarm_flux_gpu',
    actionTitle: 'Pre-warm FLUX',
    templateId: 'gpu_model_prewarm',
  },
  wddm_reflex_guard: {
    executionId: 'rule:wddm_reflex_guard',
    title: 'WDDM Reflex Guard',
    laneKey: 'hardware_reflex' as LaneKey,
    triggerKind: 'watchdog' as TriggerKind,
    actionNodeId: 'emergency_host_ram_evict',
    actionTitle: 'Emergency Host RAM Evict',
    templateId: 'glm_evict_all',
  },
  system_diagnostic: {
    executionId: 'rule:system_diagnostic',
    title: 'System Diagnostic',
    laneKey: 'hardware_reflex' as LaneKey,
    triggerKind: 'manual' as TriggerKind,
    actionNodeId: 'emit_diagnostic_signal',
    actionTitle: 'Emit Telemetry Spike',
    templateId: 'emit_journal_event',
  },
} as const

const BOOT_EXECUTION_ID = 'system:boot_sequence'
const EMPTY_NODE_RUNTIMES: ExecutionNodeRuntime[] = []
const EMPTY_PIPELINE_RESULTS: PipelineResult[] = []
const EMPTY_JSON_OBJECT: JsonObject = {}

function withRuntimeRevision(runtimeRevisions: Record<string, number>, executionId: string): void {
  runtimeRevisions[executionId] = (runtimeRevisions[executionId] ?? 0) + 1
}

function withTopologyRevision(
  topologyKeys: Record<string, string>,
  topologyRevisions: Record<string, number>,
  executionId: string,
  nextKey: string,
): void {
  if (topologyKeys[executionId] === nextKey) {
    return
  }
  topologyKeys[executionId] = nextKey
  topologyRevisions[executionId] = (topologyRevisions[executionId] ?? 0) + 1
}

function executionTopologyKey(execution: PipelineExecution): string {
  const blueprint = coerceBlueprint(execution.blueprint) as PipelineBlueprint
  return JSON.stringify({
    graphId: execution.graph_id,
    source: execution.source,
    uiContext: coerceObject(blueprint.ui_context),
    order: blueprint.topological_order ?? [],
    nodes: (blueprint.nodes ?? []).map((node) => ({
      id: node.id,
      templateId: node.template_id,
      title: node.title ?? '',
      ports: (node.ports ?? []).map((port) => ({
        id: port.id,
        direction: port.direction ?? '',
        type: port.port_type ?? '',
      })),
    })),
    edges: (blueprint.edges ?? []).map((edge) => ({
      id: edge.id,
      source: edge.source_node_id,
      target: edge.target_node_id,
      sourceHandle: edge.source_port_id ?? '',
      targetHandle: edge.target_port_id ?? '',
    })),
  })
}

function syntheticTopologyKey(execution: SyntheticExecutionState): string {
  return JSON.stringify({
    title: execution.title,
    family: execution.family,
    laneKey: execution.laneKey,
    triggerKind: execution.triggerKind,
    nodeOrder: execution.nodeOrder,
    nodes: execution.nodeOrder.map((nodeId) => {
      const node = execution.nodeStates[nodeId]
      return {
        id: node.node_id,
        title: node.title,
        templateId: node.template_id,
        role: node.role,
      }
    }),
    edges: execution.edges,
  })
}

function inferActionStatus(status: string): string {
  if (status === 'completed' || status === 'failed' || status === 'cancelled' || status === 'degraded') {
    return status
  }
  return 'running'
}

function inferTriggerKindFromPayload(payload: Record<string, unknown>, fallback: TriggerKind): TriggerKind {
  const source = String(payload.source ?? '').trim().toLowerCase()
  if (source === 'idle_duration') {
    return 'idle'
  }
  if (source === 'watchdog' || String(payload.reason ?? '').includes('watchdog')) {
    return 'watchdog'
  }
  if (payload.exe_name || payload.window_title) {
    return 'foreground'
  }
  return fallback
}

function buildSyntheticRuleExecution(
  event: JournalEvent,
  previous: SyntheticExecutionState | undefined,
): SyntheticExecutionState | undefined {
  const ruleId = String(event.payload.rule_id ?? '').trim().toLowerCase() as keyof typeof RULE_SYNTHETIC_TEMPLATES
  const template = RULE_SYNTHETIC_TEMPLATES[ruleId]
  if (!template) {
    return previous
  }
  const payload = coerceObject(event.payload.trigger_payload)
  const updatedAt = Number(event.created_at ?? Date.now())
  const triggerSummary =
    String(payload.window_title ?? '') ||
    String(payload.source ?? '') ||
    String(payload.reason ?? '') ||
    `${template.title} trigger received.`
  const actionSummary =
    event.event_type === 'orchestration.rule.completed'
      ? 'Rule actions completed.'
      : event.event_type === 'orchestration.rule.failed'
        ? String(event.payload.error ?? 'Rule execution failed.')
        : event.event_type === 'orchestration.rule.skipped'
          ? String(event.payload.reason ?? 'Rule execution skipped.')
          : 'Awaiting completion telemetry.'
  const actionStatus =
    event.event_type === 'orchestration.rule.completed'
      ? 'completed'
      : event.event_type === 'orchestration.rule.failed'
        ? 'failed'
        : event.event_type === 'orchestration.rule.skipped'
          ? 'cancelled'
          : 'running'
  const triggerKind = inferTriggerKindFromPayload(payload, template.triggerKind)
  const triggerTemplateId = `trigger.${triggerKind}`

  return {
    executionId: template.executionId,
    title: template.title,
    family: 'anticipatory_rule',
    laneKey: template.laneKey,
    triggerKind,
    source: 'anticipatory_engine',
    status: event.event_type === 'orchestration.rule.failed' ? 'failed' : inferActionStatus(actionStatus),
    currentNodeId: template.actionNodeId,
    updatedAt,
    nodeOrder: ['trigger', template.actionNodeId],
    nodeStates: {
      trigger: {
        execution_id: template.executionId,
        node_id: 'trigger',
        title: 'Rule Trigger',
        template_id: triggerTemplateId,
        ordinal: 0,
        role: 'trigger',
        ports: [],
        status: 'completed',
        summary: triggerSummary,
        error: '',
        started_at: updatedAt,
        finished_at: updatedAt,
        updated_at: updatedAt,
      },
      [template.actionNodeId]: {
        execution_id: template.executionId,
        node_id: template.actionNodeId,
        title: template.actionTitle,
        template_id: template.templateId,
        ordinal: 1,
        role: 'task',
        ports: [],
        status: actionStatus,
        summary: actionSummary,
        error: event.event_type === 'orchestration.rule.failed' ? String(event.payload.error ?? '') : '',
        started_at: previous?.nodeStates[template.actionNodeId]?.started_at ?? updatedAt,
        finished_at: event.event_type === 'orchestration.rule.triggered' ? null : updatedAt,
        updated_at: updatedAt,
      },
    },
    edges: [
      {
        id: `${template.executionId}:trigger`,
        source: 'trigger',
        target: template.actionNodeId,
      },
    ],
  }
}

function buildBootSyntheticExecution(event: JournalEvent): SyntheticExecutionState {
  const nodes = Array.isArray(event.payload.nodes) ? event.payload.nodes : []
  const edges = Array.isArray(event.payload.edges) ? event.payload.edges : []
  const nodeStates = Object.fromEntries(
    nodes.map((node, index) => {
      const item = coerceObject(node)
      const nodeId = String(item.id ?? `step_${index + 1}`)
      return [
        nodeId,
        {
          execution_id: BOOT_EXECUTION_ID,
          node_id: nodeId,
          title: String(item.id ?? nodeId).replaceAll('_', ' '),
          template_id: 'system.boot_step',
          ordinal: index,
          role: 'boot_step' as CanvasNodeRole,
          ports: [],
          status: String(item.status ?? 'pending'),
          summary: `${String(item.id ?? nodeId)} | ${String(item.status ?? 'pending')}`,
          error: '',
          started_at: Number(event.created_at ?? Date.now()),
          finished_at: String(item.status ?? '') === 'completed' ? Number(event.created_at ?? Date.now()) : null,
          updated_at: Number(event.created_at ?? Date.now()),
        } satisfies SyntheticNodeState,
      ]
    }),
  )
  return {
    executionId: BOOT_EXECUTION_ID,
    title: 'Sovereign Boot Sequence',
    family: 'boot_sequence',
    laneKey: 'system_manual',
    triggerKind: 'boot',
    source: 'system_initializer',
    status: String(event.payload.state ?? 'pending'),
    currentNodeId: String(event.payload.step_id ?? ''),
    updatedAt: Number(event.created_at ?? Date.now()),
    nodeOrder: nodes.map((node, index) => String(coerceObject(node).id ?? `step_${index + 1}`)),
    nodeStates,
    edges: edges.map((edge, index) => {
      const item = coerceObject(edge)
      return {
        id: String(item.id ?? `boot_edge_${index + 1}`),
        source: String(item.source ?? ''),
        target: String(item.target ?? ''),
      }
    }),
  }
}

function isSyntheticEvent(event: JournalEvent): boolean {
  return (
    event.event_type === 'system.boot.sequence' ||
    event.event_type === 'orchestration.rule.triggered' ||
    event.event_type === 'orchestration.rule.completed' ||
    event.event_type === 'orchestration.rule.failed' ||
    event.event_type === 'orchestration.rule.skipped'
  )
}

function sortNodeRuntimes(items: ExecutionNodeRuntime[]): ExecutionNodeRuntime[] {
  return [...items].sort((left, right) => {
    const leftOrdinal = 'ordinal' in left ? Number(left.ordinal ?? 0) : 0
    const rightOrdinal = 'ordinal' in right ? Number(right.ordinal ?? 0) : 0
    return leftOrdinal - rightOrdinal
  })
}

function fallbackPipelineNodeRuntimes(state: ExecutionStoreState, executionId: string): ExecutionNodeRuntime[] {
  const execution = state.pipelineExecutions[executionId]
  if (!execution) {
    return EMPTY_NODE_RUNTIMES
  }
  const blueprint = coerceBlueprint(execution.blueprint) as PipelineBlueprint
  const nodes = blueprint.nodes ?? []
  return nodes.map((node, index) => ({
    execution_id: executionId,
    node_id: node.id,
    template_id: node.template_id,
    ordinal: index,
    status: execution.current_node_id === node.id && execution.status === 'running' ? 'running' : execution.status || 'queued',
    summary: '',
    error: execution.error ?? '',
    output_manifest: {},
    updated_at: execution.updated_at ?? Date.now(),
  }))
}

export const useExecutionStore = create<ExecutionStoreState>((set) => ({
  pipelineExecutions: {},
  pipelineNodeRuns: {},
  pipelineResults: {},
  syntheticExecutions: {},
  nodeTemplates: {},
  topologyRevisions: {},
  runtimeRevisions: {},
  topologyKeys: {},
  ingestBootstrap: (payload) =>
    set((state) => {
      const pipelineExecutions = Object.fromEntries(payload.pipeline_executions.map((item) => [item.execution_id, normalizeExecution(item)]))
      const pipelineNodeRuns = Object.fromEntries(
        payload.pipeline_node_runs.map((item) => {
          const normalized = normalizeNodeRun(item)
          return [`${normalized.execution_id}:${normalized.node_id}`, normalized]
        }),
      )
      const pipelineResults = payload.pipeline_results.reduce<Record<string, PipelineResult[]>>((accumulator, item) => {
        const normalized = normalizePipelineResult(item)
        accumulator[normalized.execution_id] = [...(accumulator[normalized.execution_id] ?? []), normalized]
        return accumulator
      }, {})
      const nodeTemplates = Object.fromEntries(
        (payload.node_templates ?? []).map((template) => [template.template_id, template]),
      )
      const syntheticExecutions: Record<string, SyntheticExecutionState> = {}

      for (const event of payload.journal_events) {
        if (!isSyntheticEvent(event)) {
          continue
        }
        if (event.event_type === 'system.boot.sequence') {
          syntheticExecutions[BOOT_EXECUTION_ID] = buildBootSyntheticExecution(event)
          continue
        }
        const ruleId = String(event.payload.rule_id ?? '').trim().toLowerCase() as keyof typeof RULE_SYNTHETIC_TEMPLATES
        const previousExecutionId = RULE_SYNTHETIC_TEMPLATES[ruleId]?.executionId
        const nextExecution = buildSyntheticRuleExecution(event, previousExecutionId ? syntheticExecutions[previousExecutionId] : undefined)
        if (nextExecution) {
          syntheticExecutions[nextExecution.executionId] = nextExecution
        }
      }

      const topologyKeys = { ...state.topologyKeys }
      const topologyRevisions = { ...state.topologyRevisions }
      const runtimeRevisions = { ...state.runtimeRevisions }

      for (const execution of Object.values(pipelineExecutions)) {
        const key = executionTopologyKey(execution)
        withTopologyRevision(topologyKeys, topologyRevisions, execution.execution_id, key)
        withRuntimeRevision(runtimeRevisions, execution.execution_id)
      }

      for (const execution of Object.values(syntheticExecutions)) {
        const key = syntheticTopologyKey(execution)
        withTopologyRevision(topologyKeys, topologyRevisions, execution.executionId, key)
        withRuntimeRevision(runtimeRevisions, execution.executionId)
      }

      return {
        pipelineExecutions,
        pipelineNodeRuns,
        pipelineResults,
        syntheticExecutions,
        nodeTemplates,
        topologyKeys,
        topologyRevisions,
        runtimeRevisions,
      }
    }),
  ingestJournalEvents: (events) =>
    set((state) => {
      if (!events.length) {
        return state
      }

      const pipelineExecutions = { ...state.pipelineExecutions }
      const pipelineNodeRuns = { ...state.pipelineNodeRuns }
      const pipelineResults = { ...state.pipelineResults }
      const syntheticExecutions = { ...state.syntheticExecutions }
      const topologyKeys = { ...state.topologyKeys }
      const topologyRevisions = { ...state.topologyRevisions }
      const runtimeRevisions = { ...state.runtimeRevisions }

      for (const event of events) {
        if (event.event_type === 'pipeline.execution.updated') {
          const executionId = String(event.payload.execution_id ?? '')
          if (!executionId) {
            continue
          }
          const existing = pipelineExecutions[executionId]
          const nextExecution = normalizeExecution({
            ...existing,
            execution_id: executionId,
            graph_id: String(event.payload.graph_id ?? existing?.graph_id ?? executionId),
            ui_session_id: String(event.payload.ui_session_id ?? existing?.ui_session_id ?? ''),
            heartbeat_key: String(event.payload.heartbeat_key ?? existing?.heartbeat_key ?? ''),
            status: String(event.payload.status ?? existing?.status ?? 'queued'),
            current_node_id: String(event.payload.current_node_id ?? existing?.current_node_id ?? ''),
            source: String(event.payload.source ?? existing?.source ?? ''),
            blueprint: coerceBlueprint(
              (event.payload.blueprint as PipelineExecution['blueprint'] | undefined) ??
                (event.payload.blueprint_json as string | undefined) ??
                existing?.blueprint,
              existing?.blueprint,
            ),
            error: String(event.payload.error ?? existing?.error ?? ''),
            created_at: Number(event.payload.created_at ?? existing?.created_at ?? 0) || existing?.created_at,
            submitted_at: Number(event.payload.submitted_at ?? existing?.submitted_at ?? 0) || existing?.submitted_at,
            started_at: Number(event.payload.started_at ?? existing?.started_at ?? 0) || existing?.started_at,
            finished_at: Number(event.payload.finished_at ?? existing?.finished_at ?? 0) || existing?.finished_at,
            updated_at: Number(event.payload.updated_at ?? event.created_at ?? existing?.updated_at ?? Date.now()),
          } as PipelineExecution)
          pipelineExecutions[executionId] = nextExecution
          withTopologyRevision(topologyKeys, topologyRevisions, executionId, executionTopologyKey(nextExecution))
          withRuntimeRevision(runtimeRevisions, executionId)
          continue
        }

        if (event.event_type === 'pipeline.node.updated') {
          const executionId = String(event.payload.execution_id ?? '')
          const nodeId = String(event.payload.node_id ?? '')
          if (!executionId || !nodeId) {
            continue
          }
          pipelineNodeRuns[`${executionId}:${nodeId}`] = normalizeNodeRun({
            execution_id: executionId,
            node_id: nodeId,
            template_id: String(event.payload.template_id ?? ''),
            ordinal: Number(event.payload.ordinal ?? 0),
            status: String(event.payload.status ?? 'unknown'),
            summary: String(event.payload.summary ?? ''),
            error: String(event.payload.error ?? ''),
            output_manifest: parseJsonValue(event.payload.output_manifest_json as string | undefined),
            output: parseJsonValue(
              (event.payload.output_json as string | undefined) ??
                (event.payload.output as JsonValue | undefined),
            ),
            runtime: parseJsonValue(
              (event.payload.runtime_json as string | undefined) ??
                (event.payload.runtime as JsonValue | undefined),
            ),
            started_at: Number(event.payload.started_at ?? 0) || null,
            finished_at: Number(event.payload.finished_at ?? 0) || null,
            updated_at: Number(event.payload.updated_at ?? event.created_at ?? Date.now()),
          })
          withRuntimeRevision(runtimeRevisions, executionId)
          continue
        }

        if (event.event_type === 'pipeline.result.appended') {
          const executionId = String(event.payload.execution_id ?? '')
          if (!executionId) {
            continue
          }
          pipelineResults[executionId] = [
            ...(pipelineResults[executionId] ?? []),
            normalizePipelineResult({
              id: Number(event.sequence_id),
              execution_id: executionId,
              ui_session_id: String(event.payload.ui_session_id ?? ''),
              node_id: String(event.payload.node_id ?? ''),
              output_port_id: String(event.payload.output_port_id ?? 'output'),
              payload_type: String(event.payload.payload_type ?? 'text'),
              file_path: String(event.payload.file_path ?? ''),
              summary: String(event.payload.summary ?? ''),
              metadata: parseJsonValue(event.payload.metadata_json as string | undefined),
              timestamp: Number(event.payload.timestamp ?? event.created_at ?? Date.now()),
            }),
          ]
          withRuntimeRevision(runtimeRevisions, executionId)
          continue
        }

        if (!isSyntheticEvent(event)) {
          continue
        }

        let syntheticExecution: SyntheticExecutionState | undefined
        if (event.event_type === 'system.boot.sequence') {
          syntheticExecution = buildBootSyntheticExecution(event)
        } else {
          const ruleId = String(event.payload.rule_id ?? '').trim().toLowerCase()
          syntheticExecution = buildSyntheticRuleExecution(event, syntheticExecutions[RULE_SYNTHETIC_TEMPLATES[ruleId as keyof typeof RULE_SYNTHETIC_TEMPLATES]?.executionId])
        }

        if (!syntheticExecution) {
          continue
        }

        syntheticExecutions[syntheticExecution.executionId] = syntheticExecution
        withTopologyRevision(topologyKeys, topologyRevisions, syntheticExecution.executionId, syntheticTopologyKey(syntheticExecution))
        withRuntimeRevision(runtimeRevisions, syntheticExecution.executionId)
      }

      return {
        pipelineExecutions,
        pipelineNodeRuns,
        pipelineResults,
        syntheticExecutions,
        topologyKeys,
        topologyRevisions,
        runtimeRevisions,
      }
    }),
}))

type PipelineExecutionSelector = (state: ExecutionStoreState) => PipelineExecution | undefined
type NodeRuntimeSelector = (state: ExecutionStoreState) => SyntheticNodeState | PipelineNodeRun
type NodeRuntimeListSelector = (state: ExecutionStoreState) => ExecutionNodeRuntime[]
type PipelineResultSelector = (state: ExecutionStoreState) => PipelineResult[]
type ExecutionUiContextSelector = (state: ExecutionStoreState) => JsonObject
type NodeInspectorSnapshot = {
  execution?: PipelineExecution
  uiContext: JsonObject
  triggerPayload: JsonObject
  ruleId: string
  nodeRuntime: ExecutionNodeRuntime
  runtimeOutput?: JsonValue
  nodeResults: PipelineResult[]
  outputManifest: JsonValue
  error: string
}
type NodeInspectorSelector = (state: ExecutionStoreState) => NodeInspectorSnapshot

const nodeRuntimeSelectorCache = new Map<string, NodeRuntimeSelector>()
const nodeRuntimeListSelectorCache = new Map<string, NodeRuntimeListSelector>()
const pipelineResultSelectorCache = new Map<string, PipelineResultSelector>()
const executionUiContextSelectorCache = new Map<string, ExecutionUiContextSelector>()
const nodeInspectorSelectorCache = new Map<string, NodeInspectorSelector>()

function getExecutionRevisionKey(state: ExecutionStoreState, executionId: string): string {
  return `${state.topologyRevisions[executionId] ?? 0}:${state.runtimeRevisions[executionId] ?? 0}`
}

function asStableObject(value: JsonValue | undefined): JsonObject {
  const object = coerceObject(value)
  return Object.keys(object).length ? object : EMPTY_JSON_OBJECT
}

function hasMeaningfulValue(value: JsonValue | undefined): boolean {
  if (value === undefined || value === null || value === '') {
    return false
  }
  if (Array.isArray(value)) {
    return value.length > 0
  }
  if (typeof value === 'object') {
    return Object.keys(coerceObject(value)).length > 0
  }
  return true
}

function extractRuntimeOutput(nodeRuntime: ExecutionNodeRuntime): JsonValue | undefined {
  const runtimeRecord = nodeRuntime as ExecutionNodeRuntime & {
    output?: JsonValue | string
    runtime?: JsonValue | string
  }
  const directOutput =
    runtimeRecord.output === undefined ? undefined : parseJsonValue(runtimeRecord.output as JsonValue | string | undefined)
  if (hasMeaningfulValue(directOutput)) {
    return directOutput
  }

  const runtimePayload =
    runtimeRecord.runtime === undefined ? undefined : parseJsonValue(runtimeRecord.runtime as JsonValue | string | undefined)
  const runtimeObject = coerceObject(runtimePayload)
  const nestedOutput = runtimeObject.output
  return hasMeaningfulValue(nestedOutput) ? nestedOutput : undefined
}

function buildExecutionNodeRuntime(
  state: ExecutionStoreState,
  executionId: string,
  nodeId: string,
): SyntheticNodeState | PipelineNodeRun {
  const synthetic = state.syntheticExecutions[executionId]
  if (synthetic) {
    return (
      synthetic.nodeStates[nodeId] ?? {
        execution_id: executionId,
        node_id: nodeId,
        title: nodeId,
        template_id: 'unknown',
        ordinal: 0,
        role: 'task',
        ports: [],
        status: 'queued',
        summary: '',
        error: '',
        updated_at: synthetic.updatedAt,
      }
    )
  }

  const nodeRun = state.pipelineNodeRuns[`${executionId}:${nodeId}`]
  if (nodeRun) {
    return nodeRun
  }

  const execution = state.pipelineExecutions[executionId]
  return {
    execution_id: executionId,
    node_id: nodeId,
    template_id: 'unknown',
    ordinal: 0,
    status: execution?.current_node_id === nodeId && execution.status === 'running' ? 'running' : execution?.status ?? 'queued',
    summary: '',
    error: execution?.error ?? '',
    output_manifest: EMPTY_JSON_OBJECT,
    updated_at: execution?.updated_at ?? 0,
  }
}

function buildExecutionNodeRuntimes(state: ExecutionStoreState, executionId: string): ExecutionNodeRuntime[] {
  if (!executionId) {
    return EMPTY_NODE_RUNTIMES
  }

  const synthetic = state.syntheticExecutions[executionId]
  if (synthetic) {
    return sortNodeRuntimes(Object.values(synthetic.nodeStates))
  }

  const nodeRuns = Object.values(state.pipelineNodeRuns).filter((nodeRun) => nodeRun.execution_id === executionId)
  if (!nodeRuns.length) {
    return fallbackPipelineNodeRuntimes(state, executionId)
  }

  const knownNodeIds = new Set(nodeRuns.map((nodeRun) => nodeRun.node_id))
  const fallbackNodes = fallbackPipelineNodeRuntimes(state, executionId).filter((nodeRun) => !knownNodeIds.has(nodeRun.node_id))
  return sortNodeRuntimes([...nodeRuns, ...fallbackNodes])
}

function buildExecutionUiContext(state: ExecutionStoreState, executionId: string): JsonObject {
  const execution = state.pipelineExecutions[executionId]
  if (!execution) {
    return EMPTY_JSON_OBJECT
  }

  const blueprint = coerceBlueprint(execution.blueprint) as PipelineBlueprint
  return asStableObject(blueprint.ui_context)
}

export function selectPipelineExecution(executionId: string): PipelineExecutionSelector {
  return (state) => state.pipelineExecutions[executionId]
}

export function selectExecutionNodeRuntime(executionId: string, nodeId: string): NodeRuntimeSelector {
  const cacheKey = `${executionId}:${nodeId}`
  const cached = nodeRuntimeSelectorCache.get(cacheKey)
  if (cached) {
    return cached
  }

  let lastRevisionKey = ''
  let lastSnapshot: SyntheticNodeState | PipelineNodeRun | null = null

  const selector: NodeRuntimeSelector = (state) => {
    const revisionKey = getExecutionRevisionKey(state, executionId)
    if (lastSnapshot && revisionKey === lastRevisionKey) {
      return lastSnapshot
    }

    lastRevisionKey = revisionKey
    lastSnapshot = buildExecutionNodeRuntime(state, executionId, nodeId)
    return lastSnapshot
  }

  nodeRuntimeSelectorCache.set(cacheKey, selector)
  return selector
}

export function selectExecutionNodeRuntimes(executionId: string): NodeRuntimeListSelector {
  const cached = nodeRuntimeListSelectorCache.get(executionId)
  if (cached) {
    return cached
  }

  let lastRevisionKey = ''
  let lastSnapshot = EMPTY_NODE_RUNTIMES

  const selector: NodeRuntimeListSelector = (state) => {
    if (!executionId) {
      return EMPTY_NODE_RUNTIMES
    }

    const revisionKey = getExecutionRevisionKey(state, executionId)
    if (revisionKey === lastRevisionKey) {
      return lastSnapshot
    }

    lastRevisionKey = revisionKey
    lastSnapshot = buildExecutionNodeRuntimes(state, executionId)
    return lastSnapshot
  }

  nodeRuntimeListSelectorCache.set(executionId, selector)
  return selector
}

export function selectExecutionResults(executionId: string): PipelineResultSelector {
  const cached = pipelineResultSelectorCache.get(executionId)
  if (cached) {
    return cached
  }

  let lastRevisionKey = ''
  let lastSnapshot = EMPTY_PIPELINE_RESULTS

  const selector: PipelineResultSelector = (state) => {
    if (!executionId) {
      return EMPTY_PIPELINE_RESULTS
    }

    const revisionKey = getExecutionRevisionKey(state, executionId)
    if (revisionKey === lastRevisionKey) {
      return lastSnapshot
    }

    lastRevisionKey = revisionKey
    lastSnapshot = state.pipelineResults[executionId] ?? EMPTY_PIPELINE_RESULTS
    return lastSnapshot
  }

  pipelineResultSelectorCache.set(executionId, selector)
  return selector
}

export function selectExecutionUiContext(executionId: string): ExecutionUiContextSelector {
  const cached = executionUiContextSelectorCache.get(executionId)
  if (cached) {
    return cached
  }

  let lastRevisionKey = ''
  let lastSnapshot = EMPTY_JSON_OBJECT

  const selector: ExecutionUiContextSelector = (state) => {
    if (!executionId) {
      return EMPTY_JSON_OBJECT
    }

    const revisionKey = getExecutionRevisionKey(state, executionId)
    if (revisionKey === lastRevisionKey) {
      return lastSnapshot
    }

    lastRevisionKey = revisionKey
    lastSnapshot = buildExecutionUiContext(state, executionId)
    return lastSnapshot
  }

  executionUiContextSelectorCache.set(executionId, selector)
  return selector
}

export function selectNodeInspectorContext(executionId: string, nodeId: string): NodeInspectorSelector {
  const cacheKey = `${executionId}:${nodeId}`
  const cached = nodeInspectorSelectorCache.get(cacheKey)
  if (cached) {
    return cached
  }

  let lastRevisionKey = ''
  let lastSnapshot: NodeInspectorSnapshot | null = null

  const selector: NodeInspectorSelector = (state) => {
    const revisionKey = getExecutionRevisionKey(state, executionId)
    if (lastSnapshot && revisionKey === lastRevisionKey) {
      return lastSnapshot
    }

    const execution = state.pipelineExecutions[executionId]
    const uiContext = buildExecutionUiContext(state, executionId)
    const triggerPayload = asStableObject(uiContext.trigger_payload)
    const nodeRuntime = buildExecutionNodeRuntime(state, executionId, nodeId)
    const executionResults = state.pipelineResults[executionId] ?? EMPTY_PIPELINE_RESULTS
    const nodeResults = executionResults.length
      ? executionResults.filter((result) => result.node_id === nodeId)
      : EMPTY_PIPELINE_RESULTS
    const outputManifest =
      'output_manifest' in nodeRuntime ? (nodeRuntime.output_manifest ?? EMPTY_JSON_OBJECT) : EMPTY_JSON_OBJECT
    const runtimeOutput = extractRuntimeOutput(nodeRuntime)

    lastRevisionKey = revisionKey
    lastSnapshot = {
      execution,
      uiContext,
      triggerPayload,
      ruleId: String(uiContext.rule_id ?? ''),
      nodeRuntime,
      runtimeOutput,
      nodeResults,
      outputManifest,
      error: String(('error' in nodeRuntime ? nodeRuntime.error : '') || execution?.error || ''),
    }
    return lastSnapshot
  }

  nodeInspectorSelectorCache.set(cacheKey, selector)
  return selector
}
