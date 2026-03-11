import { Handle, Position, type Node, type NodeProps } from '@xyflow/react'

import { selectExecutionNodeRuntime, useCanvasStore, useExecutionStore } from '../../store/matrixStore'
import type { CanvasNodeRole, LaneKey, PipelinePort } from '../../types/bridge'

export type ExecutionNodeData = {
  projectionId: string
  executionId: string
  nodeId: string
  title: string
  templateId: string
  ports: PipelinePort[]
  role: CanvasNodeRole
  laneKey: LaneKey
  ordinal: number
}

type ExecutionFlowNode = Node<ExecutionNodeData, 'executionNode'>

const STATUS_STYLES: Record<string, string> = {
  completed: 'border-cyan-300/35 bg-cyan-400/10 text-cyan-200',
  running: 'border-cyan-300/45 bg-cyan-300/14 text-cyan-100 shadow-[0_0_24px_rgba(77,228,255,0.28)]',
  starting: 'border-cyan-300/45 bg-cyan-300/14 text-cyan-100 shadow-[0_0_24px_rgba(77,228,255,0.28)]',
  failed: 'border-cyan-200/20 bg-cyan-950/30 text-cyan-100',
  degraded: 'border-cyan-200/20 bg-cyan-950/30 text-cyan-100',
  queued: 'border-cyan-400/20 bg-cyan-500/5 text-cyan-300',
  pending: 'border-cyan-400/20 bg-cyan-500/5 text-cyan-300',
  cancelled: 'border-cyan-400/12 bg-black/40 text-cyan-400/65',
}

const LANE_LABELS: Record<LaneKey, string> = {
  creative_development: 'Creative Development',
  writing_lore: 'Writing & Lore',
  visual_idle: 'Visual / Idle',
  hardware_reflex: 'Hardware Reflex',
  system_manual: 'System / Manual',
}

function resolveStatusStyle(status: string): string {
  return STATUS_STYLES[status] ?? STATUS_STYLES.queued
}

function groupPorts(ports: PipelinePort[]): { inputs: PipelinePort[]; outputs: PipelinePort[] } {
  return {
    inputs: ports.filter((port) => port.direction === 'input'),
    outputs: ports.filter((port) => port.direction === 'output'),
  }
}

function renderHandles(ports: PipelinePort[], side: 'left' | 'right') {
  const position = side === 'left' ? Position.Left : Position.Right
  return ports.map((port, index) => (
    <Handle
      key={`${side}:${port.id}`}
      id={port.id}
      type={side === 'left' ? 'target' : 'source'}
      position={position}
      style={{
        top: `${((index + 1) / (ports.length + 1)) * 100}%`,
        width: 10,
        height: 10,
        border: '1px solid rgba(154, 243, 255, 0.62)',
        background: 'rgba(1, 5, 7, 0.96)',
      }}
    />
  ))
}

export function ExecutionNode({ data, selected }: NodeProps<ExecutionFlowNode>) {
  const runtime = useExecutionStore(selectExecutionNodeRuntime(data.executionId, data.nodeId))
  const isProjectionSelected = useCanvasStore((state) => state.selectedProjectionId === data.projectionId)
  const ports = data.ports ?? []
  const { inputs, outputs } = groupPorts(ports)
  const status = String(runtime.status ?? 'queued').toLowerCase()
  const statusStyle = resolveStatusStyle(status)
  const borderClass = isProjectionSelected ? 'border-cyan-300/40' : 'border-cyan-400/16'
  const runtimeSummary = String(('summary' in runtime ? runtime.summary : '') || '')
  const runtimeError = String(('error' in runtime ? runtime.error : '') || '')
  const isTrigger = data.role === 'trigger'
  const isBootStep = data.role === 'boot_step'

  return (
    <div
      className={[
        isTrigger ? 'min-w-[14rem]' : 'min-w-[18rem]',
        'rounded-2xl border bg-[linear-gradient(180deg,rgba(1,5,7,0.94),rgba(3,16,21,0.86))] p-4 text-cyan-100 shadow-[0_16px_48px_rgba(0,0,0,0.5)]',
        borderClass,
        selected ? 'ring-1 ring-cyan-300/55' : '',
      ].join(' ')}
    >
      {renderHandles(inputs, 'left')}
      {renderHandles(outputs, 'right')}

      <div className="mb-3 flex items-start justify-between gap-3">
        <div>
          <div className="font-mono text-[0.68rem] uppercase tracking-[0.34em] text-cyan-400/70">
            {isTrigger ? 'Trigger' : isBootStep ? 'Boot Step' : `Node ${String(data.ordinal).padStart(2, '0')}`}
          </div>
          <div className="mt-1 text-base font-semibold tracking-[0.03em] text-cyan-50">{data.title}</div>
        </div>
        <div className={`rounded-full border px-3 py-1 text-[0.65rem] font-semibold uppercase tracking-[0.28em] ${statusStyle}`}>
          {status}
        </div>
      </div>

      <div className="rounded-xl border border-cyan-400/10 bg-black/30 px-3 py-2 font-mono text-[0.68rem] uppercase tracking-[0.24em] text-cyan-400/72">
        {data.templateId}
      </div>

      <div className="mt-3 text-[0.68rem] uppercase tracking-[0.22em] text-cyan-400/66">{LANE_LABELS[data.laneKey]}</div>

      <div className="mt-3 min-h-12 text-sm leading-6 text-cyan-200/86">
        {runtimeError || runtimeSummary || (isTrigger ? 'Awaiting orchestration trigger.' : 'Awaiting orchestration signal.')}
      </div>

      {!isTrigger && (
        <div className="mt-4 grid grid-cols-2 gap-3 text-[0.68rem] uppercase tracking-[0.22em] text-cyan-400/72">
          <div>
            <div className="mb-2 text-cyan-300/72">Inputs</div>
            <div className="space-y-1">
              {inputs.length ? (
                inputs.map((port) => (
                  <div key={`in:${port.id}`} className="truncate rounded-lg border border-cyan-400/10 bg-black/20 px-2 py-1">
                    {port.name ?? port.id}
                  </div>
                ))
              ) : (
                <div className="rounded-lg border border-cyan-400/10 bg-black/10 px-2 py-1 text-cyan-500/70">None</div>
              )}
            </div>
          </div>

          <div>
            <div className="mb-2 text-cyan-300/72">Outputs</div>
            <div className="space-y-1">
              {outputs.length ? (
                outputs.map((port) => (
                  <div key={`out:${port.id}`} className="truncate rounded-lg border border-cyan-400/10 bg-black/20 px-2 py-1 text-right">
                    {port.name ?? port.id}
                  </div>
                ))
              ) : (
                <div className="rounded-lg border border-cyan-400/10 bg-black/10 px-2 py-1 text-cyan-500/70">None</div>
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  )
}

export const executionNodeTypes = {
  executionNode: ExecutionNode,
}
