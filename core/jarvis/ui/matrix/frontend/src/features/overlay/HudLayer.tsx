import type { RefObject } from 'react'

import { ExecutionNarrativePanel } from '../dashboard/ExecutionNarrativePanel'
import { SwarmPulsePanel } from '../dashboard/SwarmPulsePanel'
import { NodeInspector } from '../workspace/NodeInspector'
import { TelemetryDock } from './TelemetryDock'
import { HudWindowManager } from './HudWindowManager'

type HudLayerProps = {
  workspaceRef: RefObject<HTMLDivElement | null>
}

export function HudLayer({ workspaceRef }: HudLayerProps) {
  return (
    <>
      <TelemetryDock workspaceRef={workspaceRef} />
      <NodeInspector workspaceRef={workspaceRef} />
      <ExecutionNarrativePanel workspaceRef={workspaceRef} />
      <SwarmPulsePanel workspaceRef={workspaceRef} />
      <HudWindowManager />
    </>
  )
}
