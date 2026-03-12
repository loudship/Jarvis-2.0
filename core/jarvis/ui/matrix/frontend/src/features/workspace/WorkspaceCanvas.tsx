import { useEffect, useEffectEvent, useMemo, useRef } from 'react'
import { ReactFlow, ReactFlowProvider, useReactFlow } from '@xyflow/react'

import { executionNodeTypes } from './ExecutionNode'
import { CanvasBackdrop } from './CanvasBackdrop'
import { useCanvasLayout } from './useCanvasLayout'
import { selectActiveProjection, useCanvasStore, useHudStore } from '../../store/matrixStore'

function CanvasToolbar() {
  const { fitView, zoomIn, zoomOut } = useReactFlow()

  return (
    <div className="absolute bottom-5 right-5 z-20 flex items-center gap-2">
      {[
        { label: '-', onClick: () => zoomOut({ duration: 180 }) },
        { label: '+', onClick: () => zoomIn({ duration: 180 }) },
        { label: 'Fit', onClick: () => fitView({ duration: 320, maxZoom: 1.08, padding: 0.22 }) },
      ].map((button) => (
        <button
          key={button.label}
          type="button"
          onClick={button.onClick}
          className="rounded-2xl border border-cyan-300/14 bg-slate-950/78 px-3 py-2 font-mono text-[0.68rem] uppercase tracking-[0.28em] text-cyan-100/76 backdrop-blur-xl transition hover:border-cyan-300/35 hover:bg-cyan-400/8"
        >
          {button.label}
        </button>
      ))}
    </div>
  )
}

function WorkspaceCanvasInner() {
  useCanvasLayout()
  const containerRef = useRef<HTMLDivElement | null>(null)
  const resizeFrameRef = useRef<number | null>(null)
  const resizeDebounceRef = useRef<number | null>(null)
  const lastContainerSizeRef = useRef({ width: 0, height: 0 })

  const activeProjection = useCanvasStore(selectActiveProjection)
  const projections = useCanvasStore((state) => state.projections)
  const orderedProjectionIds = useCanvasStore((state) => state.orderedProjectionIds)
  const selectedProjectionId = useCanvasStore((state) => state.selectedProjectionId)
  const selectProjection = useCanvasStore((state) => state.selectProjection)
  const selectNode = useCanvasStore((state) => state.selectNode)
  const clearSelectedNode = useCanvasStore((state) => state.clearSelectedNode)
  const applyViewportNodeChanges = useCanvasStore((state) => state.applyViewportNodeChanges)
  const connectViewportNodes = useCanvasStore((state) => state.connectViewportNodes)
  const nodes = useCanvasStore((state) => state.viewportNodes)
  const edges = useCanvasStore((state) => state.viewportEdges)
  const layoutRevision = useCanvasStore((state) => state.layoutRevision)
  const layoutMode = useCanvasStore((state) => state.layoutMode)
  const layoutStatus = useCanvasStore((state) => state.layoutStatus)
  const bringHudToFront = useHudStore((state) => state.bringToFront)
  const setHudOpen = useHudStore((state) => state.setOpen)
  const setHudMinimized = useHudStore((state) => state.setMinimized)
  const { fitView } = useReactFlow()
  const fitCanvasToView = useEffectEvent((duration = 420) => {
    fitView({ duration, maxZoom: 1.08, padding: 0.22 })
  })

  const executionOptions = useMemo(
    () => orderedProjectionIds.map((projectionId) => projections[projectionId]).filter(Boolean),
    [orderedProjectionIds, projections],
  )

  useEffect(() => {
    if (!nodes.length) {
      return
    }
    const frame = window.requestAnimationFrame(() => {
      fitCanvasToView()
    })
    return () => window.cancelAnimationFrame(frame)
  }, [layoutRevision, nodes.length])

  useEffect(() => {
    const containerElement = containerRef.current
    if (!containerElement || !nodes.length) {
      return
    }

    lastContainerSizeRef.current = {
      width: Math.round(containerElement.clientWidth),
      height: Math.round(containerElement.clientHeight),
    }

    const observer = new ResizeObserver((entries) => {
      const entry = entries[0]
      if (!entry) {
        return
      }

      const width = Math.round(entry.contentRect.width)
      const height = Math.round(entry.contentRect.height)
      if (!width || !height) {
        return
      }

      const lastSize = lastContainerSizeRef.current
      if (width === lastSize.width && height === lastSize.height) {
        return
      }

      lastContainerSizeRef.current = { width, height }

      if (resizeDebounceRef.current) {
        window.clearTimeout(resizeDebounceRef.current)
      }

      resizeDebounceRef.current = window.setTimeout(() => {
        resizeDebounceRef.current = null

        if (resizeFrameRef.current) {
          window.cancelAnimationFrame(resizeFrameRef.current)
        }

        resizeFrameRef.current = window.requestAnimationFrame(() => {
          resizeFrameRef.current = null
          fitCanvasToView(500)
        })
      }, 150)
    })

    observer.observe(containerElement)

    return () => {
      observer.disconnect()

      if (resizeDebounceRef.current) {
        window.clearTimeout(resizeDebounceRef.current)
        resizeDebounceRef.current = null
      }

      if (resizeFrameRef.current) {
        window.cancelAnimationFrame(resizeFrameRef.current)
        resizeFrameRef.current = null
      }
    }
  }, [nodes.length])

  return (
    <div ref={containerRef} className="relative h-full overflow-hidden rounded-[1.75rem] border border-cyan-300/10 bg-black/70">
      <CanvasBackdrop />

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
              selectProjection(event.target.value)
              clearSelectedNode()
            }}
            className="rounded-xl border border-cyan-300/12 bg-black/60 px-3 py-2 text-sm text-cyan-50 outline-none transition hover:border-cyan-300/24"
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
        nodesDraggable
        minZoom={0.18}
        maxZoom={1.75}
        nodeTypes={executionNodeTypes}
        onConnect={connectViewportNodes}
        onNodesChange={applyViewportNodeChanges}
        onNodeClick={(_event, node) => {
          const executionId = String(node.data?.executionId ?? '')
          const nodeId = String(node.data?.nodeId ?? '')
          if (executionId) {
            selectNode(executionId, nodeId || String(node.id))
            setHudOpen('inspector', true)
            setHudMinimized('inspector', false)
            bringHudToFront('inspector')
          }
        }}
      />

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
