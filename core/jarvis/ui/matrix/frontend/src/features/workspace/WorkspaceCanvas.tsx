import { useEffect, useMemo } from 'react'
import { Background, Controls, MiniMap, ReactFlow, ReactFlowProvider, useReactFlow } from '@xyflow/react'

import { executionNodeTypes } from './ExecutionNode'
import { useCanvasLayout } from './useCanvasLayout'
import { selectActiveProjection, useCanvasStore } from '../../store/matrixStore'

function WorkspaceCanvasInner() {
  useCanvasLayout()

  const activeProjection = useCanvasStore(selectActiveProjection)
  const projections = useCanvasStore((state) => state.projections)
  const orderedProjectionIds = useCanvasStore((state) => state.orderedProjectionIds)
  const selectedProjectionId = useCanvasStore((state) => state.selectedProjectionId)
  const selectProjection = useCanvasStore((state) => state.selectProjection)
  const nodes = useCanvasStore((state) => state.viewportNodes)
  const edges = useCanvasStore((state) => state.viewportEdges)
  const layoutRevision = useCanvasStore((state) => state.layoutRevision)
  const layoutMode = useCanvasStore((state) => state.layoutMode)
  const layoutStatus = useCanvasStore((state) => state.layoutStatus)
  const { fitView } = useReactFlow()

  const executionOptions = useMemo(
    () => orderedProjectionIds.map((projectionId) => projections[projectionId]).filter(Boolean),
    [orderedProjectionIds, projections],
  )

  useEffect(() => {
    if (!nodes.length) {
      return
    }
    const frame = window.requestAnimationFrame(() => {
      fitView({ duration: 420, maxZoom: 1.1, padding: 0.22 })
    })
    return () => window.cancelAnimationFrame(frame)
  }, [fitView, layoutRevision, nodes.length])

  return (
    <div className="relative h-full overflow-hidden rounded-[1.75rem] border border-cyan-400/12 bg-black/40">
      <div className="pointer-events-none absolute inset-0 bg-grid-cyan opacity-30" />

      <div className="absolute left-5 top-5 z-10 flex items-center gap-3">
        <div className="panel-shell rounded-2xl px-4 py-3">
          <div className="font-mono text-[0.68rem] uppercase tracking-[0.34em] text-cyan-400/78">Interactive Canvas</div>
          <div className="mt-1 text-sm text-cyan-100/80">
            {activeProjection
              ? `${activeProjection.status} | ${activeProjection.family} | ${layoutMode}`
              : `Awaiting live pipeline activity | ${layoutStatus}`}
          </div>
        </div>

        <label className="panel-shell flex items-center gap-3 rounded-2xl px-4 py-3 text-sm text-cyan-100/82">
          <span className="font-mono text-[0.68rem] uppercase tracking-[0.34em] text-cyan-400/78">Execution</span>
          <select
            value={selectedProjectionId}
            onChange={(event) => selectProjection(event.target.value)}
            className="rounded-xl border border-cyan-400/18 bg-black/45 px-3 py-2 text-sm text-cyan-100 outline-none"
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

      <ReactFlow
        nodes={nodes}
        edges={edges}
        fitView
        minZoom={0.18}
        maxZoom={1.75}
        defaultEdgeOptions={{
          style: { stroke: 'rgba(77, 228, 255, 0.58)', strokeWidth: 1.4 },
        }}
        nodeTypes={executionNodeTypes}
        onNodeClick={(_event, node) => {
          const projectionId = String(node.data?.projectionId ?? '')
          if (projectionId) {
            selectProjection(projectionId)
          }
        }}
      >
        <Background gap={40} color="rgba(77, 228, 255, 0.08)" />
        <MiniMap
          pannable
          zoomable
          nodeColor={(node) => (String(node.data?.role ?? '') === 'trigger' ? 'rgba(154, 243, 255, 0.9)' : 'rgba(45, 212, 191, 0.52)')}
          maskColor="rgba(1, 5, 7, 0.7)"
        />
        <Controls showInteractive={false} />
      </ReactFlow>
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
