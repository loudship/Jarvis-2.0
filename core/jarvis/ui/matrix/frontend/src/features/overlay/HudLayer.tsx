import type { RefObject } from 'react'

import { ExecutionNarrativePanel } from '../dashboard/ExecutionNarrativePanel'
import { SwarmPulsePanel } from '../dashboard/SwarmPulsePanel'
import { useHudStore } from '../../store/matrixStore'
import { NodeInspector } from '../workspace/NodeInspector'
import { PromptWindow } from '../workspace/PromptWindow'
import { TelemetryDock, TelemetryQuickPills } from './TelemetryDock'
import { HudWindowManager } from './HudWindowManager'

type HudLayerProps = {
  workspaceRef: RefObject<HTMLDivElement | null>
}

export function HudLayer({ workspaceRef }: HudLayerProps) {
  const isCompactMode = useHudStore((state) => state.isCompactMode)

  if (isCompactMode) {
    return (
      <aside className="pointer-events-auto absolute bottom-28 right-4 top-24 z-40 flex w-[min(26rem,calc(100vw-2rem))] flex-col overflow-hidden rounded-[1.75rem] border border-cyan-300/12 bg-[linear-gradient(180deg,rgba(2,6,23,0.92),rgba(2,12,18,0.88))] shadow-[0_30px_80px_rgba(0,0,0,0.34)] backdrop-blur-2xl">
        <div className="border-b border-cyan-300/10 p-4">
          <div className="font-mono text-[0.62rem] uppercase tracking-[0.34em] text-cyan-300/66">Compact Mode Dock</div>
          <TelemetryQuickPills className="mt-3 justify-start" />
        </div>

        <div className="hud-scrollbar min-h-0 flex-1 overflow-y-auto p-4">
          <div className="flex flex-col gap-4">
            <TelemetryDock workspaceRef={workspaceRef} />
            <PromptWindow workspaceRef={workspaceRef} />
            <NodeInspector workspaceRef={workspaceRef} />
            <ExecutionNarrativePanel workspaceRef={workspaceRef} />
            <SwarmPulsePanel workspaceRef={workspaceRef} />
          </div>
        </div>

        <HudWindowManager />
      </aside>
    )
  }

  return (
    <>
      <TelemetryDock workspaceRef={workspaceRef} />
      <PromptWindow workspaceRef={workspaceRef} />
      <NodeInspector workspaceRef={workspaceRef} />
      <ExecutionNarrativePanel workspaceRef={workspaceRef} />
      <SwarmPulsePanel workspaceRef={workspaceRef} />
      <HudWindowManager />
    </>
  )
}
