export type ConnectionState = 'connecting' | 'online' | 'offline'

export type JsonValue =
  | string
  | number
  | boolean
  | null
  | JsonObject
  | JsonValue[]

export interface JsonObject {
  [key: string]: JsonValue
}

export interface PipelinePort {
  id: string
  name?: string
  direction?: string
  port_type?: string
  required?: boolean
  multiple?: boolean
}

export interface PipelineBlueprintNode {
  id: string
  template_id: string
  title?: string
  config?: JsonObject
  position?: { x: number; y: number }
  size?: { width: number; height: number }
  ports?: PipelinePort[]
  runtime?: JsonObject
}

export interface PipelineBlueprintEdge {
  id: string
  source_node_id: string
  source_port_id: string
  target_node_id: string
  target_port_id: string
  port_type?: string
}

export interface PipelineBlueprint {
  execution_id?: string
  topological_order?: string[]
  nodes?: PipelineBlueprintNode[]
  edges?: PipelineBlueprintEdge[]
}

export interface PipelineExecution {
  execution_id: string
  graph_id: string
  ui_session_id: string
  heartbeat_key: string
  status: string
  current_node_id: string
  source: string
  blueprint: PipelineBlueprint | JsonObject
  error: string
  created_at?: number | null
  submitted_at?: number | null
  started_at?: number | null
  finished_at?: number | null
  updated_at?: number | null
}

export interface PipelineNodeRun {
  execution_id: string
  node_id: string
  template_id: string
  ordinal: number
  status: string
  summary: string
  error: string
  output_manifest?: JsonValue
  started_at?: number | null
  finished_at?: number | null
  updated_at?: number | null
}

export interface PipelineResult {
  id: number
  execution_id: string
  ui_session_id: string
  node_id: string
  output_port_id: string
  payload_type: string
  file_path: string
  summary: string
  metadata: JsonValue
  timestamp?: number | null
}

export interface SystemEvent {
  id: number
  event_type: string
  payload: JsonValue
  text_payload: string
  timestamp?: number | null
}

export interface JournalEvent {
  sequence_id: number
  stream: string
  event_type: string
  aggregate_id: string
  payload: JsonObject
  causation_id?: string | null
  correlation_id?: string | null
  created_at?: number
}

export interface BridgeBootstrapPayload {
  pipeline_executions: PipelineExecution[]
  pipeline_node_runs: PipelineNodeRun[]
  pipeline_results: PipelineResult[]
  system_events: SystemEvent[]
  journal_events: JournalEvent[]
  generated_at: number
}

export interface BridgeMessage<T = unknown> {
  type: string
  payload: T
}
