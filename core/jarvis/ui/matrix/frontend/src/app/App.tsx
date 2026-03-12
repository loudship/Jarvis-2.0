import { useRef } from 'react'

import { WorkspaceCanvas } from '../features/workspace/WorkspaceCanvas'
import { CommandTerminal } from '../features/workspace/CommandTerminal'
import { HudLayer } from '../features/overlay/HudLayer'
import { useViewportCompactMode } from '../hooks/useViewportCompactMode'
import { useTransportStore } from '../store/matrixStore'
import { useUmbStream } from '../hooks/useUmbStream'

function describeConnection(state: string): string {
  if (state === 'online') {
    return 'UMB Stream Live'
  }
  if (state === 'connecting') {
    return 'Linking To Memory Bus'
  }
  return 'UMB Link Offline'
}

export function App() {
  useUmbStream()
  useViewportCompactMode()

  const workspaceRef = useRef<HTMLDivElement | null>(null)

  const connectionState = useTransportStore((state) => state.connectionState)
  const bufferedEventCount = useTransportStore((state) => state.bufferedEventCount)

  return (
    <div className="relative h-screen w-screen overflow-hidden bg-black font-body text-cyan-100">
      <div ref={workspaceRef} className="absolute inset-0">
        <WorkspaceCanvas />
        <HudLayer workspaceRef={workspaceRef} />
      </div>

      <div className="pointer-events-none absolute inset-0 z-40">
        <div className="absolute left-5 top-5 max-w-[min(34rem,calc(100vw-2.5rem))] lg:left-6 lg:top-6">
          <div className="font-mono text-[0.68rem] uppercase tracking-[0.4em] text-cyan-300/72">Deep Space Horizon</div>
          <h1 className="mt-2 font-display text-[1.65rem] font-semibold tracking-[0.03em] text-cyan-50 lg:text-3xl">
            Writing Workspace / Interactive Canvas
          </h1>
          <p className="mt-2 max-w-2xl text-sm leading-6 text-cyan-100/60">
            The grid is the room now. Telemetry, agent affect, and reflex hardware stay suspended above the same live surface.
          </p>
        </div>

        <div className="absolute right-5 top-5 flex flex-wrap justify-end gap-3 lg:right-6 lg:top-6">
          <div className="rounded-full border border-cyan-300/14 bg-slate-950/72 px-4 py-2 font-mono text-[0.7rem] uppercase tracking-[0.28em] text-cyan-200/76 backdrop-blur-xl">
            {describeConnection(connectionState)}
          </div>
          <div className="rounded-full border border-cyan-300/10 bg-black/32 px-4 py-2 font-mono text-[0.7rem] uppercase tracking-[0.24em] text-cyan-300/66 backdrop-blur-xl">
            Backlog {bufferedEventCount}
          </div>
        </div>

        <div className="absolute bottom-4 left-1/2 w-full max-w-[min(100vw-1rem,82rem)] -translate-x-1/2 px-2 lg:bottom-8 lg:max-w-[min(100vw-2rem,88rem)] lg:px-4">
          <div className="pointer-events-auto mx-auto w-full">
            <CommandTerminal />
          </div>
        </div>
      </div>
    </div>
  )
}
