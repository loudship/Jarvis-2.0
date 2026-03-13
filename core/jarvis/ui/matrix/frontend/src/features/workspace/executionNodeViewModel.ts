import type { ExecutionNodeRuntime } from '../../store/executionStore'
import type { CanvasNodeRole, LaneKey, PipelinePort } from '../../types/bridge'
import type { ExecutionNodeData } from './ExecutionNode'

export type ExecutionNodeViewModel = {
  eyebrow: string
  laneLabel: string
  title: string
  templateId: string
  status: string
  summary: string
  inputs: PipelinePort[]
  outputs: PipelinePort[]
  showPorts: boolean
  frameClassName: string
  statusClassName: string
  headerGlowClassName: string
  bodyToneClassName: string
}

const LANE_LABELS: Record<LaneKey, string> = {
  creative_development: 'Creative Development',
  writing_lore: 'Writing & Lore',
  visual_idle: 'Visual / Idle',
  hardware_reflex: 'Hardware Reflex',
  system_manual: 'System / Manual',
}

const STATUS_TONES: Record<string, string> = {
  completed: 'border-cyan-200/46 bg-cyan-400/18 text-cyan-50 shadow-[0_0_18px_rgba(34,211,238,0.16)]',
  running: 'border-violet-300/55 bg-violet-400/14 text-violet-100',
  starting: 'border-violet-300/55 bg-violet-400/14 text-violet-100',
  failed: 'border-rose-300/35 bg-rose-400/14 text-rose-100',
  degraded: 'border-amber-200/35 bg-amber-300/12 text-amber-50',
  queued: 'border-cyan-400/18 bg-cyan-400/6 text-cyan-200',
  pending: 'border-cyan-400/18 bg-cyan-400/6 text-cyan-200',
  cancelled: 'border-rose-950/80 bg-rose-950/42 text-rose-100/84',
}

const KIND_FRAMES: Record<CanvasNodeRole, string> = {
  trigger: 'min-w-[14rem] border-cyan-300/15 bg-black/80',
  task: 'min-w-[18rem] border-cyan-300/14 bg-black/85',
  boot_step: 'min-w-[16rem] border-violet-300/18 bg-black/82',
}

const KIND_GLOWS: Record<CanvasNodeRole, string> = {
  trigger: 'from-cyan-400/12 via-cyan-300/8 to-transparent',
  task: 'from-cyan-400/10 via-violet-400/6 to-transparent',
  boot_step: 'from-violet-400/12 via-cyan-300/8 to-transparent',
}

function statusTone(status: string): string {
  return STATUS_TONES[status] ?? STATUS_TONES.queued
}

function splitPorts(ports: PipelinePort[]): { inputs: PipelinePort[]; outputs: PipelinePort[] } {
  return {
    inputs: ports.filter((port) => port.direction === 'input'),
    outputs: ports.filter((port) => port.direction === 'output'),
  }
}

function eyebrowFor(kind: CanvasNodeRole, ordinal: number): string {
  if (kind === 'trigger') {
    return 'Trigger'
  }
  if (kind === 'boot_step') {
    return 'Boot Step'
  }
  return `Node ${String(ordinal).padStart(2, '0')}`
}

function defaultSummary(kind: CanvasNodeRole): string {
  return kind === 'trigger' ? 'Awaiting orchestration trigger.' : 'Awaiting orchestration signal.'
}

export function buildExecutionNodeViewModel(
  data: ExecutionNodeData,
  runtime: ExecutionNodeRuntime,
  isExecutionSelected: boolean,
  isNodeSelected: boolean,
  isOptimisticRunning: boolean,
): ExecutionNodeViewModel {
  const status = String(runtime.status ?? 'queued').toLowerCase()
  const error = String(('error' in runtime ? runtime.error : '') || '')
  const summary = String(('summary' in runtime ? runtime.summary : '') || '')
  const grouped = splitPorts(data.ports ?? [])
  const activeGlow = ['running', 'starting'].includes(status) || isOptimisticRunning
    ? 'processing-glow ring-1 ring-cyan-300/42 shadow-[0_0_44px_rgba(34,211,238,0.2)]'
    : status === 'completed'
      ? 'ring-1 ring-cyan-300/24 shadow-[0_0_32px_rgba(34,211,238,0.14)]'
    : isNodeSelected
      ? 'ring-1 ring-cyan-300/40 shadow-[0_0_32px_rgba(34,211,238,0.16)]'
      : ''

  return {
    eyebrow: eyebrowFor(data.kind, data.ordinal),
    laneLabel: LANE_LABELS[data.laneKey],
    title: data.bypassed ? `${data.title} (Bypassed)` : data.title,
    templateId: data.templateId,
    status,
    summary: error || summary || defaultSummary(data.kind),
    inputs: grouped.inputs,
    outputs: grouped.outputs,
    showPorts: data.kind !== 'trigger',
    frameClassName: [
      'relative h-full overflow-hidden rounded-[1.35rem] border p-4 text-cyan-50 shadow-[0_28px_85px_rgba(0,0,0,0.5),0_0_0_1px_rgba(103,232,249,0.04)] transition-[width,height,box-shadow,border-color,transform,opacity] duration-300',
      KIND_FRAMES[data.kind],
      isExecutionSelected ? 'border-cyan-300/30' : '',
      data.bypassed ? 'opacity-50 saturate-75' : '',
      data.materializing ? 'node-materialize' : '',
      activeGlow,
    ].join(' '),
    statusClassName: `rounded-full border px-3 py-1 font-mono text-[0.65rem] uppercase tracking-[0.26em] ${statusTone(status)}`,
    headerGlowClassName: `bg-[linear-gradient(135deg,var(--tw-gradient-stops))] ${KIND_GLOWS[data.kind]}`,
    bodyToneClassName:
      status === 'failed'
        ? 'text-rose-100/82'
        : status === 'running' || status === 'starting' || isOptimisticRunning
          ? 'text-cyan-50/90'
          : data.bypassed
            ? 'text-cyan-100/56'
            : 'text-cyan-100/78',
  }
}
