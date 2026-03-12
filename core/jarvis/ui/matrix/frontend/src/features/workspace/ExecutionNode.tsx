import { memo, useMemo } from 'react'
import { Handle, Position, type Node, type NodeProps } from '@xyflow/react'
import { useShallow } from 'zustand/react/shallow'

import { selectExecutionNodeRuntime, useCanvasStore, useExecutionStore } from '../../store/matrixStore'
import type { CanvasNodeRole, LaneKey, PipelinePort } from '../../types/bridge'
import { buildExecutionNodeViewModel } from './executionNodeViewModel'

export type ExecutionNodeData = {
  executionId: string
  nodeId: string
  title: string
  templateId: string
  ports: PipelinePort[]
  kind: CanvasNodeRole
  laneKey: LaneKey
  ordinal: number
}

type ExecutionFlowNode = Node<ExecutionNodeData, 'executionNode'>

function PortRail({ ports, side }: { ports: PipelinePort[]; side: 'left' | 'right' }) {
  if (!ports.length) {
    return null
  }

  return (
    <div
      className={[
        'pointer-events-none absolute inset-y-5 z-10 flex w-4 flex-col justify-evenly',
        side === 'left' ? '-left-2 items-start' : '-right-2 items-end',
      ].join(' ')}
    >
      {ports.map((port) => (
        <div key={`${side}:${port.id}`} className="relative pointer-events-auto">
          <Handle
            id={port.id}
            type={side === 'left' ? 'target' : 'source'}
            position={side === 'left' ? Position.Left : Position.Right}
            className={[
              '!relative !top-auto !left-auto !right-auto !h-3 !w-3 !border !shadow-none',
              '!border-cyan-100/65 !bg-slate-950',
              side === 'left' ? '!translate-x-[-0.15rem]' : '!translate-x-[0.15rem]',
            ].join(' ')}
          />
        </div>
      ))}
    </div>
  )
}

function PortColumn({
  label,
  align,
  ports,
}: {
  label: string
  align: 'left' | 'right'
  ports: PipelinePort[]
}) {
  return (
    <div>
      <div className="mb-2 font-mono text-[0.62rem] uppercase tracking-[0.28em] text-cyan-300/70">{label}</div>
      <div className="space-y-1.5">
        {ports.length ? (
          ports.map((port) => (
            <div
              key={`${label}:${port.id}`}
              className={[
                'truncate rounded-xl border border-cyan-300/10 bg-slate-950/75 px-2.5 py-1.5 text-[0.68rem] uppercase tracking-[0.16em] text-cyan-100/74',
                align === 'right' ? 'text-right' : '',
              ].join(' ')}
            >
              {port.name ?? port.id}
            </div>
          ))
        ) : (
          <div className="rounded-xl border border-cyan-300/8 bg-slate-950/55 px-2.5 py-1.5 text-[0.68rem] uppercase tracking-[0.16em] text-cyan-400/50">
            None
          </div>
        )}
      </div>
    </div>
  )
}

function ExecutionNodeComponent({ data, selected }: NodeProps<ExecutionFlowNode>) {
  const runtimeSelector = useMemo(
    () => selectExecutionNodeRuntime(data.executionId, data.nodeId),
    [data.executionId, data.nodeId],
  )
  const runtime = useExecutionStore(useShallow(runtimeSelector))
  const isExecutionSelected = useCanvasStore((state) => state.selectedProjectionId === data.executionId)
  const viewModel = buildExecutionNodeViewModel(data, runtime, isExecutionSelected, selected)

  return (
    <div className={viewModel.frameClassName}>
      <div className={`pointer-events-none absolute inset-x-0 top-0 h-24 opacity-90 ${viewModel.headerGlowClassName}`} />
      <div className="pointer-events-none absolute inset-x-4 top-0 h-px bg-cyan-100/18" />

      <PortRail ports={viewModel.inputs} side="left" />
      <PortRail ports={viewModel.outputs} side="right" />

      <div className="relative">
        <div className="mb-4 flex items-start justify-between gap-3">
          <div>
            <div className="font-mono text-[0.68rem] uppercase tracking-[0.34em] text-cyan-300/72">{viewModel.eyebrow}</div>
            <div className="mt-1 text-base font-semibold tracking-[0.03em] text-cyan-50">{viewModel.title}</div>
          </div>
          <div className={viewModel.statusClassName}>{viewModel.status}</div>
        </div>

        <div className="rounded-2xl border border-cyan-300/10 bg-slate-950/75 px-3 py-2">
          <div className="font-mono text-[0.62rem] uppercase tracking-[0.26em] text-cyan-400/66">{viewModel.templateId}</div>
          <div className="mt-2 text-[0.62rem] uppercase tracking-[0.24em] text-cyan-300/58">{viewModel.laneLabel}</div>
        </div>

        <div className={`mt-4 min-h-12 text-sm leading-6 ${viewModel.bodyToneClassName}`}>{viewModel.summary}</div>

        {viewModel.showPorts ? (
          <div className="mt-4 grid grid-cols-2 gap-3">
            <PortColumn label="Inputs" align="left" ports={viewModel.inputs} />
            <PortColumn label="Outputs" align="right" ports={viewModel.outputs} />
          </div>
        ) : (
          <div className="mt-4 rounded-2xl border border-cyan-300/8 bg-slate-950/60 px-3 py-2 font-mono text-[0.62rem] uppercase tracking-[0.26em] text-cyan-300/62">
            Trigger origin is visible on canvas before the action resolves.
          </div>
        )}
      </div>
    </div>
  )
}

export const ExecutionNode = memo(ExecutionNodeComponent)

export const executionNodeTypes = {
  executionNode: ExecutionNode,
}
