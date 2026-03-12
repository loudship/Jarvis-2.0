import { selectActiveProjection, selectExecutionNodeRuntimes, useCanvasStore, useExecutionStore } from '../../store/matrixStore'

export function SwarmPulsePanel() {
  const activeProjection = useCanvasStore(selectActiveProjection)
  const activeNodeRuns = useExecutionStore(selectExecutionNodeRuntimes(activeProjection?.executionId ?? ''))

  return (
    <div className="rounded-[1.5rem] border border-cyan-300/12 bg-slate-950/82 p-5 shadow-[0_20px_60px_rgba(0,0,0,0.35)] backdrop-blur-xl">
      <div className="font-mono text-[0.68rem] uppercase tracking-[0.34em] text-cyan-300/72">Swarm Pulse</div>
      <div className="mt-3 space-y-3">
        {activeNodeRuns.slice(0, 4).map((nodeRun) => (
          <div key={`${nodeRun.execution_id}:${nodeRun.node_id}`} className="rounded-2xl border border-cyan-300/10 bg-black/45 px-4 py-3">
            <div className="flex items-center justify-between gap-3">
              <div className="text-sm font-semibold text-cyan-50">{nodeRun.node_id}</div>
              <div className="font-mono text-[0.65rem] uppercase tracking-[0.28em] text-cyan-300/64">{nodeRun.status}</div>
            </div>
            <div className="mt-2 text-sm text-cyan-100/68">{nodeRun.summary || 'Awaiting node output.'}</div>
          </div>
        ))}
        {!activeNodeRuns.length && (
          <div className="rounded-2xl border border-cyan-300/10 bg-black/45 px-4 py-3 text-sm text-cyan-100/66">
            No node state has been streamed yet.
          </div>
        )}
      </div>
    </div>
  )
}
