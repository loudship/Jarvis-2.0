import { useMemo } from 'react'

import {
  selectActiveProjection,
  selectExecutionNodeRuntimes,
  selectExecutionResults,
  useCanvasStore,
  useExecutionStore,
} from '../../store/matrixStore'

export function ExecutionNarrativePanel() {
  const activeProjection = useCanvasStore(selectActiveProjection)
  const activeNodeRuns = useExecutionStore(selectExecutionNodeRuntimes(activeProjection?.executionId ?? ''))
  const activeResults = useExecutionStore(selectExecutionResults(activeProjection?.executionId ?? ''))

  const completedCount = useMemo(
    () => activeNodeRuns.filter((nodeRun) => String(nodeRun.status).toLowerCase() === 'completed').length,
    [activeNodeRuns],
  )

  return (
    <div className="rounded-[1.5rem] border border-cyan-300/12 bg-slate-950/82 p-5 shadow-[0_20px_60px_rgba(0,0,0,0.35)] backdrop-blur-xl">
      <div className="flex items-center justify-between gap-4">
        <div>
          <div className="font-mono text-[0.68rem] uppercase tracking-[0.34em] text-cyan-300/72">Execution Narrative</div>
          <div className="mt-2 text-lg font-semibold text-cyan-50">
            {activeProjection ? activeProjection.title : 'No active execution selected'}
          </div>
          {activeProjection && (
            <div className="mt-2 font-mono text-[0.68rem] uppercase tracking-[0.24em] text-cyan-300/62">{activeProjection.executionId}</div>
          )}
        </div>
        <div className="rounded-2xl border border-cyan-300/12 bg-black/50 px-4 py-3 text-right">
          <div className="font-mono text-[0.68rem] uppercase tracking-[0.28em] text-cyan-300/64">Progress</div>
          <div className="mt-1 text-xl font-semibold text-cyan-50">
            {completedCount}/{activeNodeRuns.length || 0}
          </div>
        </div>
      </div>

      <div className="mt-4 grid gap-3 md:grid-cols-2 xl:grid-cols-3">
        {activeResults.length ? (
          activeResults.slice(-6).reverse().map((result) => (
            <article key={`${result.execution_id}:${result.id}`} className="rounded-2xl border border-cyan-300/10 bg-black/45 p-4">
              <div className="font-mono text-[0.65rem] uppercase tracking-[0.26em] text-cyan-300/64">
                {result.node_id} | {result.payload_type}
              </div>
              <div className="mt-2 text-sm leading-6 text-cyan-100/78">{result.summary || result.file_path || 'Artifact emitted.'}</div>
            </article>
          ))
        ) : (
          <article className="rounded-2xl border border-cyan-300/10 bg-black/35 p-4 text-sm leading-6 text-cyan-100/68">
            Pipeline outputs will surface here as soon as the Memory Bus streams result manifests into the canvas state.
          </article>
        )}
      </div>
    </div>
  )
}
