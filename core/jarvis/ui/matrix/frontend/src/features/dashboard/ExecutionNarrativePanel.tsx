import { useMemo, type RefObject } from 'react'

import {
  selectActiveProjection,
  selectExecutionNodeRuntimes,
  selectExecutionResults,
  useCanvasStore,
  useExecutionStore,
} from '../../store/matrixStore'
import { HudWindow } from '../overlay/HudWindow'

type ExecutionNarrativePanelProps = {
  workspaceRef: RefObject<HTMLDivElement | null>
}

export function ExecutionNarrativePanel({ workspaceRef }: ExecutionNarrativePanelProps) {
  const activeProjection = useCanvasStore(selectActiveProjection)
  const activeNodeRuns = useExecutionStore(selectExecutionNodeRuntimes(activeProjection?.executionId ?? ''))
  const activeResults = useExecutionStore(selectExecutionResults(activeProjection?.executionId ?? ''))

  const completedCount = useMemo(
    () => activeNodeRuns.filter((nodeRun) => String(nodeRun.status).toLowerCase() === 'completed').length,
    [activeNodeRuns],
  )

  return (
    <HudWindow
      panelId="narrative"
      workspaceRef={workspaceRef}
      eyebrow="Execution Narrative"
      title={activeProjection ? activeProjection.title : 'No active execution selected'}
      subtitle={activeProjection ? activeProjection.executionId : 'Live result manifests will surface here once a pipeline is selected.'}
      bodyClassName="p-5"
    >
      <div className="flex min-h-full flex-col">
        <div className="flex items-center justify-between gap-4">
          <div className="max-w-2xl text-sm leading-6 text-cyan-100/68">
            Pipeline outputs and human-readable summaries stream into this panel as the Memory Bus emits node result manifests.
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
                <div className="mt-2 overflow-hidden break-words text-sm leading-6 text-cyan-100/78">{result.summary || result.file_path || 'Artifact emitted.'}</div>
              </article>
            ))
          ) : (
            <article className="rounded-2xl border border-cyan-300/10 bg-black/35 p-4 text-sm leading-6 text-cyan-100/68">
              Pipeline outputs will surface here as soon as the Memory Bus streams result manifests into the canvas state.
            </article>
          )}
        </div>
      </div>
    </HudWindow>
  )
}
