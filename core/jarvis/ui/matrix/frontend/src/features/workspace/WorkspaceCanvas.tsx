import { memo, startTransition, useDeferredValue, useEffect, useMemo } from 'react'
import { ReactFlow, ReactFlowProvider, useReactFlow } from '@xyflow/react'
import { useShallow } from 'zustand/react/shallow'

import { executionNodeTypes } from './ExecutionNode'
import { CanvasBackdrop } from './CanvasBackdrop'
import { useCanvasLayout } from './useCanvasLayout'
import { selectActiveProjection, useCanvasStore } from '../../store/matrixStore'

const FIT_VIEW_OPTIONS = { duration: 320, maxZoom: 1.08, padding: 0.22 }

function CanvasToolbar() {
  const { fitView, zoomIn, zoomOut } = useReactFlow()

  return (
    <div className="absolute bottom-5 right-5 z-20 flex items-center gap-2">
      {[
        { label: '-', onClick: () => zoomOut({ duration: 180 }) },
        { label: '+', onClick: () => zoomIn({ duration: 180 }) },
        { label: 'Fit', onClick: () => fitView(FIT_VIEW_OPTIONS) },
      ].map((button) => (
        <button
          key={button.label}
          type="button"
          onClick={button.onClick}
          className="rounded-2xl border border-cyan-300/14 bg-slate-950/78 px-3 py-2 font-mono text-[0.68rem] uppercase tracking-[0.28em] text-cyan-100/76 backdrop-blur-xl transition-colors duration-200 ease-out hover:border-cyan-300/35 hover:bg-cyan-400/8"
        >
          {button.label}
        </button>
      ))}
    </div>
  )
}

function CanvasChrome() {
  const activeProjection = useCanvasStore(selectActiveProjection)
  const { orderedProjectionIds, projections, selectedProjectionId, layoutMode, layoutStatus, selectProjection, clearSelectedNode } =
    useCanvasStore(
      useShallow((state) => ({
        orderedProjectionIds: state.orderedProjectionIds,
        projections: state.projections,
        selectedProjectionId: state.selectedProjectionId,
        layoutMode: state.layoutMode,
        layoutStatus: state.layoutStatus,
        selectProjection: state.selectProjection,
        clearSelectedNode: state.clearSelectedNode,
      })),
    )

  const executionOptions = useMemo(
    () => orderedProjectionIds.map((projectionId) => projections[projectionId]).filter(Boolean),
    [orderedProjectionIds, projections],
  )

  return (
    <div className="absolute left-5 top-5 z-20 flex max-w-[calc(100%-8rem)] flex-wrap items-center gap-3">
      <div className="rounded-[1.25rem] border border-cyan-300/14 bg-slate-950/76 px-4 py-3 backdrop-blur-xl">
        <div className="font-mono text-[0.68rem] uppercase tracking-[0.34em] text-cyan-300/72">Interactive Canvas</div>
        <div className="mt-1 text-sm text-cyan-50/80">
          {activeProjection ? `${activeProjection.status} | ${activeProjection.family} | ${layoutMode}` : `Awaiting live pipeline activity | ${layoutStatus}`}
        </div>
      </div>

      <label className="flex items-center gap-3 rounded-[1.25rem] border border-cyan-300/14 bg-slate-950/76 px-4 py-3 text-sm text-cyan-100/82 backdrop-blur-xl">
        <span className="font-mono text-[0.68rem] uppercase tracking-[0.34em] text-cyan-300/72">Execution</span>
        <select
          value={selectedProjectionId}
          onChange={(event) => {
            startTransition(() => {
              selectProjection(event.target.value)
              clearSelectedNode()
            })
          }}
          className="rounded-xl border border-cyan-300/12 bg-black/60 px-3 py-2 text-sm text-cyan-50 outline-none transition-colors duration-200 ease-out hover:border-cyan-300/24"
        >
          <option value="">Latest active execution</option>
          {executionOptions.map((projection) => (
            <option key={projection.projectionId} value={projection.projectionId}>
              {projection.title} | {projection.status}
            </option>
          ))}
        </select>
      </label>
    </div>
  )
}

const CanvasViewport = memo(function CanvasViewport() {
  const { fitView } = useReactFlow()
  const { nodes, edges, layoutRevision, selectNode } = useCanvasStore(
    useShallow((state) => ({
      nodes: state.viewportNodes,
      edges: state.viewportEdges,
      layoutRevision: state.layoutRevision,
      selectNode: state.selectNode,
    })),
  )
  const deferredNodes = useDeferredValue(nodes)
  const deferredEdges = useDeferredValue(edges)

  useEffect(() => {
    if (!deferredNodes.length) {
      return
    }
    const frame = window.requestAnimationFrame(() => {
      fitView({ duration: 420, maxZoom: 1.08, padding: 0.22 })
    })
    return () => window.cancelAnimationFrame(frame)
  }, [deferredNodes.length, fitView, layoutRevision])

  return (
    <ReactFlow
      nodes={deferredNodes}
      edges={deferredEdges}
      fitView
      fitViewOptions={FIT_VIEW_OPTIONS}
      minZoom={0.18}
      maxZoom={1.75}
      onlyRenderVisibleElements
      nodeTypes={executionNodeTypes}
      className="h-full transform-gpu"
      onNodeClick={(_event, node) => {
        const executionId = String(node.data?.executionId ?? '')
        const nodeId = String(node.data?.nodeId ?? '')
        if (!executionId) {
          return
        }
        startTransition(() => {
          selectNode(executionId, nodeId || String(node.id))
        })
      }}
    />
  )
})

function WorkspaceCanvasInner() {
  useCanvasLayout()

  return (
    <div className="relative h-full overflow-hidden rounded-[1.75rem] border border-cyan-300/10 bg-black/70">
      <CanvasBackdrop />
      <CanvasChrome />
      <CanvasViewport />
      <CanvasToolbar />
    </div>
  )
}

export function WorkspaceCanvas() {
  return (
    <ReactFlowProvider>
      <WorkspaceCanvasInner />
    </ReactFlowProvider>
  )
}
