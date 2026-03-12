import { useRef } from 'react'

import { WorkspaceCanvas } from '../features/workspace/WorkspaceCanvas'
import { CommandTerminal } from '../features/workspace/CommandTerminal'
import { HudLayer } from '../features/overlay/HudLayer'
import { useViewportCompactMode } from '../hooks/useViewportCompactMode'
import { useHudStore, useTransportStore } from '../store/matrixStore'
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

function joinClasses(...classNames: Array<string | false | null | undefined>): string {
  return classNames.filter(Boolean).join(' ')
}

export function App() {
  useUmbStream()
  useViewportCompactMode()

  const workspaceRef = useRef<HTMLDivElement | null>(null)

  const connectionState = useTransportStore((state) => state.connectionState)
  const bufferedEventCount = useTransportStore((state) => state.bufferedEventCount)
  const isCompactMode = useHudStore((state) => state.isCompactMode)

  return (
    <div className="h-screen overflow-hidden bg-black font-body text-cyan-100">
      <main className="h-full p-4">
        <section className="relative flex h-full overflow-hidden rounded-[2rem] border border-cyan-300/12 bg-[radial-gradient(circle_at_top_left,rgba(34,211,238,0.08),transparent_28%),radial-gradient(circle_at_bottom_right,rgba(139,92,246,0.08),transparent_22%),linear-gradient(180deg,rgba(2,6,23,0.96),rgba(2,8,15,0.98))]">
          <div className="relative flex min-h-0 flex-1 flex-col p-4">
            <header className="mb-4 flex items-start justify-between gap-4">
              <div>
                <div className="font-mono text-[0.68rem] uppercase tracking-[0.4em] text-cyan-300/72">Deep Space Horizon</div>
                <h1 className="mt-2 font-display text-3xl font-semibold tracking-[0.03em] text-cyan-50">Writing Workspace / Interactive Canvas</h1>
                <p className="mt-2 max-w-3xl text-sm leading-6 text-cyan-100/66">
                  The canvas stays primary. Telemetry, agent affect, and hardware reflexes remain layered as progressive disclosure on top of the same local surface.
                </p>
              </div>

              <div className="flex items-center gap-3">
                <div className="rounded-full border border-cyan-300/14 bg-slate-950/80 px-4 py-2 font-mono text-[0.7rem] uppercase tracking-[0.28em] text-cyan-200/76 backdrop-blur-xl">
                  {describeConnection(connectionState)}
                </div>
                <div className="rounded-full border border-cyan-300/10 bg-black/35 px-4 py-2 font-mono text-[0.7rem] uppercase tracking-[0.24em] text-cyan-300/66">
                  Backlog {bufferedEventCount}
                </div>
              </div>
            </header>

            <div
              ref={workspaceRef}
              className={joinClasses('relative min-h-0 flex-1', isCompactMode && 'flex items-stretch gap-4')}
            >
              <div className={joinClasses('flex min-h-0 flex-col gap-4', isCompactMode ? 'flex-1' : 'h-full w-full')}>
                <div className="min-h-0 flex-1">
                  <WorkspaceCanvas />
                </div>
                <CommandTerminal />
              </div>
              <HudLayer workspaceRef={workspaceRef} />
            </div>
          </div>
        </section>
      </main>
    </div>
  )
}
