import { create } from 'zustand'

import type {
  BridgeBootstrapPayload,
  ConnectionState,
  JournalEvent,
  JsonObject,
  JsonValue,
  PipelineBlueprint,
  PipelineExecution,
  PipelineNodeRun,
  PipelineResult,
  SystemEvent,
} from '../types/bridge'

type HardwareSnapshot = {
  cpu: JsonValue
  vram: JsonValue
}

type MatrixState = {
  connectionState: ConnectionState
  activeExecutionId: string
  pipelineExecutions: Record<string, PipelineExecution>
  pipelineNodeRuns: Record<string, PipelineNodeRun>
  pipelineResults: Record<string, PipelineResult[]>
  systemEvents: SystemEvent[]
  journalEvents: JournalEvent[]
  hardware: HardwareSnapshot
  emotionalState: JsonObject
  setConnectionState: (state: ConnectionState) => void
  selectExecution: (executionId: string) => void
  ingestBootstrap: (payload: BridgeBootstrapPayload) => void
  ingestJournalEvent: (event: JournalEvent) => void
}

const MAX_JOURNAL_EVENTS = 180
const MAX_SYSTEM_EVENTS = 120

function parseJsonValue(value: JsonValue | string | undefined | null): JsonValue {
  if (value === undefined || value === null || value === '') {
    return {}
  }
  if (typeof value !== 'string') {
    return value
  }
  try {
    return JSON.parse(value) as JsonValue
  } catch {
    return value
  }
}

function coerceObject(value: JsonValue | undefined): JsonObject {
  return value && typeof value === 'object' && !Array.isArray(value) ? (value as JsonObject) : {}
}

function coerceBlueprint(
  value: PipelineExecution['blueprint'] | string | undefined,
  fallback: PipelineExecution['blueprint'] | undefined = {},
): PipelineBlueprint | JsonObject {
  const parsed = parseJsonValue((value as JsonValue | string | undefined) ?? (fallback as JsonValue | undefined))
  return coerceObject(parsed)
}

function normalizeExecution(item: PipelineExecution): PipelineExecution {
  return {
    ...item,
    blueprint: coerceBlueprint(item.blueprint),
  }
}

function normalizeNodeRun(item: PipelineNodeRun): PipelineNodeRun {
  return {
    ...item,
    output_manifest: parseJsonValue(item.output_manifest as JsonValue | string | undefined),
  }
}

function normalizePipelineResult(item: PipelineResult): PipelineResult {
  return {
    ...item,
    metadata: parseJsonValue(item.metadata as JsonValue | string | undefined),
  }
}

function extractLatestPayload(
  events: Array<Pick<SystemEvent, 'event_type' | 'payload'> | Pick<JournalEvent, 'event_type' | 'payload'>>,
  eventTypes: string[],
): JsonValue {
  for (let index = events.length - 1; index >= 0; index -= 1) {
    const candidate = events[index]
    if (eventTypes.includes(candidate.event_type)) {
      return candidate.payload
    }
  }
  return {}
}

function chooseActiveExecution(executions: Record<string, PipelineExecution>, previousExecutionId: string): string {
  if (previousExecutionId && executions[previousExecutionId]) {
    return previousExecutionId
  }

  const ranked = Object.values(executions).sort((left, right) => Number(right.updated_at ?? 0) - Number(left.updated_at ?? 0))
  return ranked.find((execution) => ['queued', 'running'].includes(execution.status))?.execution_id ?? ranked[0]?.execution_id ?? ''
}

function appendSystemEvent(events: SystemEvent[], event: SystemEvent): SystemEvent[] {
  return [...events, event].slice(-MAX_SYSTEM_EVENTS)
}

function appendJournalEvent(events: JournalEvent[], event: JournalEvent): JournalEvent[] {
  return [...events, event].slice(-MAX_JOURNAL_EVENTS)
}

export const useMatrixStore = create<MatrixState>((set) => ({
  connectionState: 'connecting',
  activeExecutionId: '',
  pipelineExecutions: {},
  pipelineNodeRuns: {},
  pipelineResults: {},
  systemEvents: [],
  journalEvents: [],
  hardware: {
    cpu: {},
    vram: {},
  },
  emotionalState: {},
  setConnectionState: (connectionState) => set({ connectionState }),
  selectExecution: (activeExecutionId) => set({ activeExecutionId }),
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
      const eventFeed = [...payload.system_events, ...payload.journal_events]
      const hardware = {
        cpu: extractLatestPayload(eventFeed, ['telemetry.cpu.sampled', 'os.qos.applied']),
        vram: extractLatestPayload(eventFeed, ['VRAM_ARBITER_ALERT', 'glm.wddm.sampled']),
      }
      const latestEmotion = coerceObject(extractLatestPayload(eventFeed, ['AGENT_STATE_CHANGE']))

      return {
        pipelineExecutions,
        pipelineNodeRuns,
        pipelineResults,
        systemEvents: payload.system_events,
        journalEvents: payload.journal_events,
        hardware,
        emotionalState: Object.keys(latestEmotion).length ? latestEmotion : state.emotionalState,
        activeExecutionId: chooseActiveExecution(pipelineExecutions, state.activeExecutionId),
      }
    }),
  ingestJournalEvent: (event) =>
    set((state) => {
      const pipelineExecutions = { ...state.pipelineExecutions }
      const pipelineNodeRuns = { ...state.pipelineNodeRuns }
      const pipelineResults = { ...state.pipelineResults }
      let systemEvents = appendSystemEvent(state.systemEvents, {
        id: Number(event.sequence_id),
        event_type: event.event_type,
        payload: event.payload,
        text_payload: '',
        timestamp: Number(event.created_at ?? Date.now()),
      })
      let hardware = state.hardware
      let emotionalState = state.emotionalState

      if (event.event_type === 'pipeline.execution.updated') {
        const executionId = String(event.payload.execution_id ?? '')
        if (executionId) {
          const existing = pipelineExecutions[executionId]
          pipelineExecutions[executionId] = {
            ...existing,
            execution_id: executionId,
            graph_id: String(event.payload.graph_id ?? existing?.graph_id ?? executionId),
            ui_session_id: String(event.payload.ui_session_id ?? existing?.ui_session_id ?? ''),
            heartbeat_key: String(event.payload.heartbeat_key ?? existing?.heartbeat_key ?? ''),
            status: String(event.payload.status ?? existing?.status ?? 'queued'),
            current_node_id: String(event.payload.current_node_id ?? existing?.current_node_id ?? ''),
            source: String(event.payload.source ?? existing?.source ?? ''),
            blueprint: coerceBlueprint(
              (event.payload.blueprint as JsonValue | undefined) ??
                (event.payload.blueprint_json as string | undefined) ??
                (existing?.blueprint as JsonValue | undefined),
              existing?.blueprint,
            ),
            error: String(event.payload.error ?? existing?.error ?? ''),
            created_at: Number(event.payload.created_at ?? existing?.created_at ?? 0) || existing?.created_at,
            submitted_at: Number(event.payload.submitted_at ?? existing?.submitted_at ?? 0) || existing?.submitted_at,
            started_at: Number(event.payload.started_at ?? existing?.started_at ?? 0) || existing?.started_at,
            finished_at: Number(event.payload.finished_at ?? existing?.finished_at ?? 0) || existing?.finished_at,
            updated_at: Number(event.payload.updated_at ?? event.created_at ?? existing?.updated_at ?? 0),
          }
          systemEvents = state.systemEvents
        }
      }

      if (event.event_type === 'pipeline.node.updated') {
        const executionId = String(event.payload.execution_id ?? '')
        const nodeId = String(event.payload.node_id ?? '')
        if (executionId && nodeId) {
          pipelineNodeRuns[`${executionId}:${nodeId}`] = {
            execution_id: executionId,
            node_id: nodeId,
            template_id: String(event.payload.template_id ?? ''),
            ordinal: Number(event.payload.ordinal ?? 0),
            status: String(event.payload.status ?? 'unknown'),
            summary: String(event.payload.summary ?? ''),
            error: String(event.payload.error ?? ''),
            output_manifest: parseJsonValue(event.payload.output_manifest_json as JsonValue | string | undefined),
            started_at: Number(event.payload.started_at ?? 0) || null,
            finished_at: Number(event.payload.finished_at ?? 0) || null,
            updated_at: Number(event.payload.updated_at ?? event.created_at ?? 0),
          }
          systemEvents = state.systemEvents
        }
      }

      if (event.event_type === 'pipeline.result.appended') {
        const executionId = String(event.payload.execution_id ?? '')
        if (executionId) {
          const entry: PipelineResult = {
            id: Number(event.sequence_id),
            execution_id: executionId,
            ui_session_id: String(event.payload.ui_session_id ?? ''),
            node_id: String(event.payload.node_id ?? ''),
            output_port_id: String(event.payload.output_port_id ?? 'output'),
            payload_type: String(event.payload.payload_type ?? 'text'),
            file_path: String(event.payload.file_path ?? ''),
            summary: String(event.payload.summary ?? ''),
            metadata: parseJsonValue(event.payload.metadata_json as JsonValue | string | undefined),
            timestamp: Number(event.payload.timestamp ?? event.created_at ?? 0),
          }
          pipelineResults[executionId] = [...(pipelineResults[executionId] ?? []), entry]
          systemEvents = state.systemEvents
        }
      }

      if (event.event_type === 'VRAM_ARBITER_ALERT' || event.event_type === 'glm.wddm.sampled') {
        hardware = { ...hardware, vram: event.payload }
      }
      if (event.event_type === 'telemetry.cpu.sampled' || event.event_type === 'os.qos.applied') {
        hardware = { ...hardware, cpu: event.payload }
      }
      if (event.event_type === 'AGENT_STATE_CHANGE') {
        emotionalState = coerceObject(event.payload)
      }

      return {
        pipelineExecutions,
        pipelineNodeRuns,
        pipelineResults,
        systemEvents,
        journalEvents: appendJournalEvent(state.journalEvents, event),
        hardware,
        emotionalState,
        activeExecutionId: chooseActiveExecution(pipelineExecutions, state.activeExecutionId),
      }
    }),
}))

export function selectActiveExecution(state: MatrixState): PipelineExecution | undefined {
  return state.activeExecutionId ? state.pipelineExecutions[state.activeExecutionId] : undefined
}

export function selectActiveNodeRuns(state: MatrixState): PipelineNodeRun[] {
  const activeExecutionId = state.activeExecutionId
  if (!activeExecutionId) {
    return []
  }

  return Object.values(state.pipelineNodeRuns)
    .filter((item) => item.execution_id === activeExecutionId)
    .sort((left, right) => left.ordinal - right.ordinal)
}
