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

export interface NodeTemplateDefaultSize {
  width: number
  height: number
}

export interface NodeTemplateConfigOption {
  value: string
  label: string
}

export interface NodeTemplateConfigField {
  field_id: string
  label: string
  field_type: string
  default?: JsonValue
  minimum?: number | null
  maximum?: number | null
  step?: number | null
  options?: NodeTemplateConfigOption[]
  placeholder?: string
  help_text?: string
}

export interface NodeTemplateManifest {
  template_id: string
  title: string
  description?: string
  tags?: string[]
  accent?: string
  default_size?: NodeTemplateDefaultSize
  inputs?: PipelinePort[]
  outputs?: PipelinePort[]
  config_schema?: NodeTemplateConfigField[]
  config_defaults?: JsonObject
  runtime?: JsonObject
  recursive_compatible?: boolean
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
  schema_version?: string
  execution_id?: string
  graph_id?: string
  ui_session_id?: string
  heartbeat_key?: string
  submitted_at?: string
  topological_order?: string[]
  nodes?: PipelineBlueprintNode[]
  edges?: PipelineBlueprintEdge[]
  ui_context?: JsonObject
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
  output?: JsonValue
  runtime?: JsonValue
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
  hardware_snapshot?: BridgeTelemetryPayload
  available_rule_targets?: BridgeRuleTarget[]
  node_templates?: NodeTemplateManifest[]
  generated_at: number
}

export interface BridgeMessage<T = unknown> {
  type: string
  payload: T
}

export interface BridgeRuleTarget {
  rule_id: string
  title: string
  description: string
}

export interface BlueprintUpdatedNode extends PipelineBlueprintNode {
  changed_fields: string[]
}

export type UpdatedEdgeOperation =
  | {
      op: 'upsert'
      edge: PipelineBlueprintEdge
    }
  | {
      op: 'delete'
      edge_id: string
    }

export interface BlueprintDeltaManifest {
  created_nodes: PipelineBlueprintNode[]
  updated_nodes: BlueprintUpdatedNode[]
  deleted_nodes: string[]
  updated_edges: UpdatedEdgeOperation[]
}

export type BridgeCommandAction =
  | 'PAUSE_EXECUTION'
  | 'MANUAL_TRIGGER'
  | 'CANCEL_EXECUTION'
  | 'SUBMIT_BLUEPRINT'
  | 'UPDATE_BLUEPRINT'

export interface PauseExecutionCommand {
  command_id: string
  action: 'PAUSE_EXECUTION'
  execution_id: string
  node_id?: string
  source: 'matrix_frontend'
  reason: string
}

export interface ManualTriggerCommand {
  command_id: string
  action: 'MANUAL_TRIGGER'
  rule_id: string
  trigger_payload?: JsonObject
  source: 'matrix_frontend'
}

export interface SubmitBlueprintCommand {
  command_id: string
  action: 'SUBMIT_BLUEPRINT'
  execution_id: string
  graph_id: string
  ui_session_id: string
  heartbeat_key: string
  submitted_at: string
  topological_order: string[]
  nodes: PipelineBlueprintNode[]
  edges: PipelineBlueprintEdge[]
  ui_context: JsonObject
  source: 'matrix_frontend'
}

export interface CancelExecutionCommand {
  command_id: string
  action: 'CANCEL_EXECUTION'
  execution_id: string
  node_id?: string
  source: 'matrix_frontend'
  reason: string
}

export interface UpdateBlueprintCommand {
  command_id: string
  action: 'UPDATE_BLUEPRINT'
  graph_id: string
  source_execution_id: string
  ui_session_id: string
  delta_manifest: BlueprintDeltaManifest
  source: 'matrix_frontend'
}

export type BridgeCommand =
  | PauseExecutionCommand
  | ManualTriggerCommand
  | CancelExecutionCommand
  | SubmitBlueprintCommand
  | UpdateBlueprintCommand

export interface BridgeCommandAck {
  command_id: string
  action: BridgeCommandAction | ''
  accepted: boolean
  message: string
  timestamp: number
}

export interface BridgeTelemetryPayload {
  cpu_cores?: number[]
  cpu_active?: boolean[]
  cpu_ccd0_avg?: number
  cpu_ccd1_avg?: number
  system_ram_used_mb?: number
  system_ram_total_mb?: number
  gpu_vram_used_mb?: number
  gpu_vram_total_mb?: number
  gpu_safe_budget_mb?: number
  gpu_local_budget_mb?: number
  gpu_shared_used_mb?: number
  gpu_shared_budget_mb?: number
  jarvis_vram_mb?: number
  non_jarvis_vram_mb?: number
  watchdog_threshold_mb?: number
  timestamp?: number
}

export interface BridgeHeartbeatPayload {
  ui_session_id: string
  heartbeat_key: string
  execution_id?: string
  surface: string
  timestamp: number
}

export type LaneKey =
  | 'creative_development'
  | 'writing_lore'
  | 'visual_idle'
  | 'hardware_reflex'
  | 'system_manual'

export type ExecutionFamily = 'pipeline' | 'anticipatory_rule' | 'boot_sequence'

export type TriggerKind = 'foreground' | 'idle' | 'watchdog' | 'boot' | 'manual'

export type CanvasNodeRole = 'trigger' | 'task' | 'boot_step'

export interface ExecutionProjectionNode {
  id: string
  title: string
  templateId: string
  ports: PipelinePort[]
  role: CanvasNodeRole
  ordinal: number
}

export interface ExecutionProjectionEdge {
  id: string
  source: string
  target: string
  sourceHandle?: string
  targetHandle?: string
}

export interface ExecutionProjection {
  projectionId: string
  executionId: string
  aggregateId: string
  graphId: string
  title: string
  family: ExecutionFamily
  triggerKind: TriggerKind
  laneKey: LaneKey
  topologyRevision: number
  entryNodeIds: string[]
  nodeIds: string[]
  edgeIds: string[]
  activeNodeIds: string[]
  nodes: ExecutionProjectionNode[]
  edges: ExecutionProjectionEdge[]
  isSingleNode: boolean
  status: string
  source: string
  currentNodeId: string
  updatedAt: number
}

export interface LayoutJobNode {
  id: string
  role: CanvasNodeRole
  width: number
  height: number
}

export interface LayoutJobEdge {
  id: string
  source: string
  target: string
}

export interface LayoutJob {
  projectionId: string
  executionId: string
  topologyRevision: number
  family: ExecutionFamily
  laneKey: LaneKey
  updatedAt: number
  nodes: LayoutJobNode[]
  edges: LayoutJobEdge[]
  previousLayout?: Record<string, { x: number; y: number }>
}

export interface LayoutResult {
  projectionId: string
  executionId: string
  topologyRevision: number
  laneKey: LaneKey
  positions: Record<string, { x: number; y: number }>
  bounds: {
    x: number
    y: number
    width: number
    height: number
  }
}
