import type { RefObject } from 'react'

import { selectActiveProjection, selectExecutionNodeRuntimes, useCanvasStore, useExecutionStore } from '../../store/matrixStore'
import { HudWindow } from '../overlay/HudWindow'

type SwarmPulsePanelProps = {
  workspaceRef: RefObject<HTMLDivElement | null>
}

export function SwarmPulsePanel({ workspaceRef }: SwarmPulsePanelProps) {
  const activeProjection = useCanvasStore(selectActiveProjection)
  const activeNodeRuns = useExecutionStore(selectExecutionNodeRuntimes(activeProjection?.executionId ?? ''))

  return (
    <HudWindow
      panelId="swarm"
      workspaceRef={workspaceRef}
      eyebrow="Swarm Pulse"
      title={activeProjection ? activeProjection.title : 'Swarm status offline'}
      subtitle={activeProjection ? `Tracking ${activeNodeRuns.length} node runtimes` : 'No active execution has been selected yet.'}
      bodyClassName="p-5"
    >
      <div className="space-y-3">
        {activeNodeRuns.slice(0, 6).map((nodeRun) => (
          <div key={`${nodeRun.execution_id}:${nodeRun.node_id}`} className="rounded-2xl border border-cyan-300/10 bg-black/45 px-4 py-3">
            <div className="flex items-center justify-between gap-3">
              <div className="text-sm font-semibold text-cyan-50">{nodeRun.node_id}</div>
              <div className="font-mono text-[0.65rem] uppercase tracking-[0.28em] text-cyan-300/64">{nodeRun.status}</div>
            </div>
            <div className="mt-2 overflow-hidden break-words text-sm text-cyan-100/68">{nodeRun.summary || 'Awaiting node output.'}</div>
          </div>
        ))}
        {!activeNodeRuns.length && (
          <div className="rounded-2xl border border-cyan-300/10 bg-black/45 px-4 py-3 text-sm text-cyan-100/66">
            No node state has been streamed yet.
          </div>
        )}
      </div>
    </HudWindow>
  )
}
