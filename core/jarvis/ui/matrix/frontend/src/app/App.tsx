import { useMemo, useState } from 'react'

import { useUmbStream } from '../hooks/useUmbStream'
import {
  selectActiveProjection,
  selectExecutionNodeRuntimes,
  selectExecutionResults,
  useCanvasStore,
  useExecutionStore,
  useOverlayStore,
  useTransportStore,
} from '../store/matrixStore'
import type { JsonObject, JsonValue } from '../types/bridge'
import { WorkspaceCanvas } from '../features/workspace/WorkspaceCanvas'

function describeConnection(state: string): string {
  if (state === 'online') {
    return 'UMB Stream Live'
  }
  if (state === 'connecting') {
    return 'Linking To Memory Bus'
  }
  return 'UMB Link Offline'
}

function simplifyValue(value: JsonValue): string {
  if (value === null || value === undefined) {
    return 'n/a'
  }
  if (Array.isArray(value)) {
    return value.slice(0, 3).map(simplifyValue).join(', ')
  }
  if (typeof value === 'object') {
    return JSON.stringify(value)
  }
  return String(value)
}

function listObjectEntries(value: JsonValue, limit: number = 6): Array<[string, string]> {
  if (!value || typeof value !== 'object' || Array.isArray(value)) {
    return []
  }
  return Object.entries(value as JsonObject)
    .slice(0, limit)
    .map(([key, entry]) => [key, simplifyValue(entry)])
}

function DrawerSection({
  title,
  eyebrow,
  entries,
}: {
  title: string
  eyebrow: string
  entries: Array<[string, string]>
}) {
  return (
    <section className="rounded-2xl border border-cyan-400/12 bg-black/24 p-4">
      <div className="font-mono text-[0.65rem] uppercase tracking-[0.34em] text-cyan-400/72">{eyebrow}</div>
      <div className="mt-2 text-sm font-semibold text-cyan-50">{title}</div>
      <div className="mt-4 space-y-2">
        {entries.length ? (
          entries.map(([label, value]) => (
            <div key={label} className="flex items-start justify-between gap-4 rounded-xl border border-cyan-400/8 bg-black/20 px-3 py-2">
              <div className="font-mono text-[0.65rem] uppercase tracking-[0.24em] text-cyan-400/70">{label}</div>
              <div className="max-w-[12rem] text-right text-sm text-cyan-100/84">{value}</div>
            </div>
          ))
        ) : (
          <div className="rounded-xl border border-cyan-400/8 bg-black/20 px-3 py-3 text-sm text-cyan-300/72">
            No live signals yet.
          </div>
        )}
      </div>
    </section>
  )
}

export function App() {
  useUmbStream()

  const [showTelemetry, setShowTelemetry] = useState(false)
  const [showSignals, setShowSignals] = useState(false)

  const connectionState = useTransportStore((state) => state.connectionState)
  const activeProjection = useCanvasStore(selectActiveProjection)
  const activeNodeRuns = useExecutionStore(selectExecutionNodeRuntimes(activeProjection?.executionId ?? ''))
  const activeResults = useExecutionStore(selectExecutionResults(activeProjection?.executionId ?? ''))
  const hardware = useOverlayStore((state) => state.hardware)
  const emotionalState = useOverlayStore((state) => state.emotionalState)
  const systemEvents = useOverlayStore((state) => state.systemEvents.slice(-10).reverse())

  const completedCount = useMemo(
    () => activeNodeRuns.filter((nodeRun) => String(nodeRun.status).toLowerCase() === 'completed').length,
    [activeNodeRuns],
  )
  const telemetryOpen = showTelemetry || showSignals

  return (
    <div className="h-screen overflow-hidden bg-black text-cyan-100">
      <main className="h-full p-4">
        <section className="panel-shell relative flex h-full overflow-hidden rounded-[2rem] border border-cyan-400/14">
          <div className="absolute inset-0 bg-[radial-gradient(circle_at_top_left,rgba(77,228,255,0.08),transparent_28%),radial-gradient(circle_at_bottom_right,rgba(45,212,191,0.08),transparent_22%)]" />

          <div className="relative flex min-h-0 flex-1 flex-col p-4">
            <header className="mb-4 flex items-start justify-between gap-4">
              <div>
                <div className="font-mono text-[0.68rem] uppercase tracking-[0.4em] text-cyan-400/76">Deep Space Horizon</div>
                <h1 className="mt-2 text-3xl font-semibold tracking-[0.03em] text-cyan-50">Writing Workspace / Interactive Canvas</h1>
                <p className="mt-2 max-w-3xl text-sm leading-6 text-cyan-200/70">
                  The canvas remains primary. Runtime telemetry, swarm orchestration, and affective state stay tucked behind progressive disclosure instead of fracturing into routes.
                </p>
              </div>

              <div className="flex items-center gap-3">
                <div className="panel-shell rounded-full px-4 py-2 font-mono text-[0.7rem] uppercase tracking-[0.28em] text-cyan-300/78">
                  {describeConnection(connectionState)}
                </div>
                <button
                  type="button"
                  onClick={() => setShowTelemetry((value) => !value)}
                  className="rounded-full border border-cyan-400/18 bg-black/35 px-4 py-2 font-mono text-[0.7rem] uppercase tracking-[0.28em] text-cyan-100 transition hover:border-cyan-300/40 hover:bg-cyan-400/8"
                >
                  Telemetry
                </button>
                <button
                  type="button"
                  onClick={() => setShowSignals((value) => !value)}
                  className="rounded-full border border-cyan-400/18 bg-black/35 px-4 py-2 font-mono text-[0.7rem] uppercase tracking-[0.28em] text-cyan-100 transition hover:border-cyan-300/40 hover:bg-cyan-400/8"
                >
                  Signals
                </button>
              </div>
            </header>

            <div className="relative min-h-0 flex-1">
              <WorkspaceCanvas />

              <div className="pointer-events-none absolute inset-x-4 bottom-4 z-10 grid gap-4 xl:grid-cols-[minmax(0,1fr)_20rem]">
                <div className="panel-shell pointer-events-auto rounded-[1.5rem] p-5">
                  <div className="flex items-center justify-between gap-4">
                    <div>
                      <div className="font-mono text-[0.68rem] uppercase tracking-[0.34em] text-cyan-400/76">Execution Narrative</div>
                      <div className="mt-2 text-lg font-semibold text-cyan-50">
                        {activeProjection ? activeProjection.title : 'No active execution selected'}
                      </div>
                      {activeProjection && (
                        <div className="mt-2 font-mono text-[0.68rem] uppercase tracking-[0.24em] text-cyan-400/72">
                          {activeProjection.executionId}
                        </div>
                      )}
                    </div>
                    <div className="rounded-2xl border border-cyan-400/14 bg-black/30 px-4 py-3 text-right">
                      <div className="font-mono text-[0.68rem] uppercase tracking-[0.28em] text-cyan-400/72">Progress</div>
                      <div className="mt-1 text-xl font-semibold text-cyan-50">
                        {completedCount}/{activeNodeRuns.length || 0}
                      </div>
                    </div>
                  </div>

                  <div className="mt-4 grid gap-3 md:grid-cols-2 xl:grid-cols-3">
                    {activeResults.length ? (
                      activeResults.slice(-6).reverse().map((result) => (
                        <article key={`${result.execution_id}:${result.id}`} className="rounded-2xl border border-cyan-400/12 bg-black/26 p-4">
                          <div className="font-mono text-[0.65rem] uppercase tracking-[0.28em] text-cyan-400/72">
                            {result.node_id} | {result.payload_type}
                          </div>
                          <div className="mt-2 text-sm leading-6 text-cyan-100/82">{result.summary || result.file_path || 'Artifact emitted.'}</div>
                        </article>
                      ))
                    ) : (
                      <article className="rounded-2xl border border-cyan-400/12 bg-black/18 p-4 text-sm leading-6 text-cyan-300/70">
                        Pipeline outputs will surface here as soon as the UMB journal streams result manifests into the canvas state.
                      </article>
                    )}
                  </div>
                </div>

                <div className="panel-shell pointer-events-auto rounded-[1.5rem] p-5">
                  <div className="font-mono text-[0.68rem] uppercase tracking-[0.34em] text-cyan-400/76">Swarm Pulse</div>
                  <div className="mt-3 space-y-3">
                    {activeNodeRuns.slice(0, 4).map((nodeRun) => (
                      <div key={`${nodeRun.execution_id}:${nodeRun.node_id}`} className="rounded-2xl border border-cyan-400/10 bg-black/20 px-4 py-3">
                        <div className="flex items-center justify-between gap-3">
                          <div className="text-sm font-semibold text-cyan-50">{nodeRun.node_id}</div>
                          <div className="font-mono text-[0.65rem] uppercase tracking-[0.28em] text-cyan-400/72">{nodeRun.status}</div>
                        </div>
                        <div className="mt-2 text-sm text-cyan-200/70">{nodeRun.summary || 'Awaiting node output.'}</div>
                      </div>
                    ))}
                    {!activeNodeRuns.length && (
                      <div className="rounded-2xl border border-cyan-400/10 bg-black/20 px-4 py-3 text-sm text-cyan-300/70">
                        No node state has been streamed yet.
                      </div>
                    )}
                  </div>
                </div>
              </div>
            </div>
          </div>

          {telemetryOpen && (
            <aside className="drawer-shell relative z-20 flex h-full w-[26rem] shrink-0 flex-col overflow-y-auto p-5">
              <div className="mb-4 flex items-center justify-between">
                <div>
                  <div className="font-mono text-[0.68rem] uppercase tracking-[0.34em] text-cyan-400/76">Overlay Drawer</div>
                  <div className="mt-1 text-lg font-semibold text-cyan-50">Progressive Disclosure</div>
                </div>
                <button
                  type="button"
                  onClick={() => {
                    setShowTelemetry(false)
                    setShowSignals(false)
                  }}
                  className="rounded-full border border-cyan-400/16 bg-black/28 px-4 py-2 font-mono text-[0.68rem] uppercase tracking-[0.28em] text-cyan-100"
                >
                  Close
                </button>
              </div>

              <div className="space-y-4">
                {showTelemetry && (
                  <>
                    <DrawerSection title="RTX 5070 Budget Envelope" eyebrow="VRAM" entries={listObjectEntries(hardware.vram)} />
                    <DrawerSection title="9950X Execution Envelope" eyebrow="CPU" entries={listObjectEntries(hardware.cpu)} />
                  </>
                )}

                {showSignals && (
                  <>
                    <DrawerSection title="Affective State Snapshot" eyebrow="Agent State" entries={listObjectEntries(emotionalState)} />
                    <section className="rounded-2xl border border-cyan-400/12 bg-black/24 p-4">
                      <div className="font-mono text-[0.65rem] uppercase tracking-[0.34em] text-cyan-400/72">System Events</div>
                      <div className="mt-4 space-y-3">
                        {systemEvents.length ? (
                          systemEvents.map((event) => (
                            <div key={`${event.event_type}:${event.id}`} className="rounded-xl border border-cyan-400/8 bg-black/20 px-3 py-3">
                              <div className="font-mono text-[0.65rem] uppercase tracking-[0.26em] text-cyan-400/72">{event.event_type}</div>
                              <div className="mt-2 text-sm leading-6 text-cyan-100/80">
                                {event.text_payload || simplifyValue(event.payload)}
                              </div>
                            </div>
                          ))
                        ) : (
                          <div className="rounded-xl border border-cyan-400/8 bg-black/20 px-3 py-3 text-sm text-cyan-300/72">
                            No recent system events were streamed.
                          </div>
                        )}
                      </div>
                    </section>
                  </>
                )}
              </div>
            </aside>
          )}
        </section>
      </main>
    </div>
  )
}
