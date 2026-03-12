import { Handle, NodeResizer, Position, type Node, type NodeProps } from '@xyflow/react'

import { selectExecutionNodeRuntime, useCanvasStore, useExecutionStore } from '../../store/matrixStore'
import type { CanvasNodeRole, LaneKey, PipelinePort } from '../../types/bridge'
import { DEFAULT_SOURCE_HANDLE_IDS, DEFAULT_TARGET_HANDLE_IDS } from './connectionAnchors'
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
  if (!ports.length) {
    return null
  }

  return (
    <div>
      <div className="mb-2 font-mono text-[0.62rem] uppercase tracking-[0.28em] text-cyan-300/70">{label}</div>
      <div className="space-y-1.5">
        {ports.map((port) => (
          <div
            key={`${label}:${port.id}`}
            className={[
              'overflow-hidden break-words rounded-xl border border-cyan-300/10 bg-slate-950/75 px-2.5 py-1.5 text-[0.68rem] uppercase tracking-[0.16em] text-cyan-100/74',
              align === 'right' ? 'text-right' : '',
            ].join(' ')}
          >
            {port.name ?? port.id}
          </div>
        ))}
      </div>
    </div>
  )
}

function DirectionalAnchorHandles({ visible }: { visible: boolean }) {
  if (!visible) {
    return null
  }

  return (
    <>
      <Handle
        id={DEFAULT_TARGET_HANDLE_IDS[0]}
        type="target"
        position={Position.Left}
        className="!left-2 !top-1/2 !h-3.5 !w-3.5 !-translate-x-1/2 !-translate-y-1/2 !border-2 !border-cyan-100/75 !bg-slate-950 !shadow-[0_0_14px_rgba(34,211,238,0.26)]"
      />
      <Handle
        id={DEFAULT_TARGET_HANDLE_IDS[1]}
        type="target"
        position={Position.Top}
        className="!left-1/2 !top-2 !h-3.5 !w-3.5 !-translate-x-1/2 !-translate-y-1/2 !border-2 !border-cyan-100/75 !bg-slate-950 !shadow-[0_0_14px_rgba(34,211,238,0.26)]"
      />
      <Handle
        id={DEFAULT_SOURCE_HANDLE_IDS[0]}
        type="source"
        position={Position.Right}
        className="!right-2 !top-1/2 !h-3.5 !w-3.5 !translate-x-1/2 !-translate-y-1/2 !border-2 !border-cyan-100/75 !bg-slate-950 !shadow-[0_0_14px_rgba(34,211,238,0.26)]"
      />
      <Handle
        id={DEFAULT_SOURCE_HANDLE_IDS[1]}
        type="source"
        position={Position.Bottom}
        className="!left-1/2 !bottom-2 !h-3.5 !w-3.5 !-translate-x-1/2 !translate-y-1/2 !border-2 !border-cyan-100/75 !bg-slate-950 !shadow-[0_0_14px_rgba(34,211,238,0.26)]"
      />
    </>
  )
}

export function ExecutionNode({ data, selected }: NodeProps<ExecutionFlowNode>) {
  const runtime = useExecutionStore(selectExecutionNodeRuntime(data.executionId, data.nodeId))
  const isExecutionSelected = useCanvasStore((state) => state.selectedProjectionId === data.executionId)
  const isOptimisticRunning = useCanvasStore((state) =>
    Boolean(state.optimisticExecutionNodeIds[data.executionId]?.includes(data.nodeId)),
  )
  const viewModel = buildExecutionNodeViewModel(
    data,
    runtime,
    isExecutionSelected,
    selected,
    isOptimisticRunning,
  )
  const minimumSize =
    data.kind === 'trigger'
      ? { minWidth: 220, minHeight: 132 }
      : data.kind === 'boot_step'
        ? { minWidth: 244, minHeight: 156 }
        : { minWidth: 304, minHeight: 196 }
  const visiblePortColumns = [
    viewModel.inputs.length ? <PortColumn key="inputs" label="Inputs" align="left" ports={viewModel.inputs} /> : null,
    viewModel.outputs.length ? <PortColumn key="outputs" label="Outputs" align="right" ports={viewModel.outputs} /> : null,
  ].filter(Boolean)

  return (
    <div className={viewModel.frameClassName}>
      <DirectionalAnchorHandles visible={data.kind !== 'trigger'} />
      <NodeResizer
        isVisible={selected}
        minWidth={minimumSize.minWidth}
        minHeight={minimumSize.minHeight}
        lineClassName="node-resizer-line"
        handleClassName="node-resizer-handle"
      />
      <div className={`pointer-events-none absolute inset-x-0 top-0 h-24 opacity-90 ${viewModel.headerGlowClassName}`} />
      <div className="pointer-events-none absolute inset-x-4 top-0 h-px bg-cyan-100/18" />

      <PortRail ports={viewModel.inputs} side="left" />
      <PortRail ports={viewModel.outputs} side="right" />

      <div className="relative flex h-full flex-col">
        <div className="node-drag-handle mb-4 flex w-full items-start justify-between gap-3 rounded-2xl bg-slate-950/34 px-3 py-3">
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

        <div className={`mt-4 min-h-12 overflow-hidden break-words text-sm leading-6 transition-[max-height,color] duration-300 ${viewModel.bodyToneClassName}`}>
          {viewModel.summary}
        </div>

        {viewModel.showPorts ? (
          visiblePortColumns.length ? (
            <div className={`mt-4 grid gap-3 ${visiblePortColumns.length > 1 ? 'grid-cols-2' : 'grid-cols-1'}`}>
              {visiblePortColumns}
            </div>
          ) : null
        ) : (
          <div className="mt-4 rounded-2xl border border-cyan-300/8 bg-slate-950/60 px-3 py-2 font-mono text-[0.62rem] uppercase tracking-[0.26em] text-cyan-300/62">
            Trigger origin is visible on canvas before the action resolves.
          </div>
        )}
      </div>
    </div>
  )
}

export const executionNodeTypes = {
  executionNode: ExecutionNode,
}
