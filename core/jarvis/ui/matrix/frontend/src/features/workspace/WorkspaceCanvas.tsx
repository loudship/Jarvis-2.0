import { useEffect, useEffectEvent, useRef } from 'react'
import { ReactFlow, ReactFlowProvider, useReactFlow } from '@xyflow/react'

import { executionNodeTypes } from './ExecutionNode'
import { CanvasBackdrop } from './CanvasBackdrop'
import { useCanvasLayout } from './useCanvasLayout'
import { useCanvasStore, useHudStore } from '../../store/matrixStore'

function CanvasToolbar() {
  const { fitView, zoomIn, zoomOut } = useReactFlow()

  return (
    <div className="pointer-events-none absolute bottom-5 right-5 z-20 lg:bottom-6 lg:right-6">
      <div className="pointer-events-auto flex items-center gap-2 rounded-full border border-cyan-500/18 bg-black/36 px-2 py-2 shadow-[0_12px_30px_rgba(0,0,0,0.34)] backdrop-blur-md">
        {[
          { label: '-', onClick: () => zoomOut({ duration: 180 }) },
          { label: '+', onClick: () => zoomIn({ duration: 180 }) },
          { label: 'Fit', onClick: () => fitView({ duration: 320, maxZoom: 1.08, padding: 0.22 }) },
        ].map((button) => (
          <button
            key={button.label}
            type="button"
            onClick={button.onClick}
            className="rounded-full border border-cyan-300/12 bg-slate-950/70 px-3 py-2 font-mono text-[0.68rem] uppercase tracking-[0.28em] text-cyan-100/76 backdrop-blur-xl transition hover:border-cyan-300/35 hover:bg-cyan-400/8"
          >
            {button.label}
          </button>
        ))}
      </div>
    </div>
  )
}

function WorkspaceCanvasInner() {
  useCanvasLayout()
  const containerRef = useRef<HTMLDivElement | null>(null)
  const resizeFrameRef = useRef<number | null>(null)
  const resizeDebounceRef = useRef<number | null>(null)
  const lastContainerSizeRef = useRef({ width: 0, height: 0 })

  const selectNode = useCanvasStore((state) => state.selectNode)
  const applyViewportNodeChanges = useCanvasStore((state) => state.applyViewportNodeChanges)
  const connectViewportNodes = useCanvasStore((state) => state.connectViewportNodes)
  const nodes = useCanvasStore((state) => state.viewportNodes)
  const edges = useCanvasStore((state) => state.viewportEdges)
  const layoutRevision = useCanvasStore((state) => state.layoutRevision)
  const bringHudToFront = useHudStore((state) => state.bringToFront)
  const setHudOpen = useHudStore((state) => state.setOpen)
  const setHudMinimized = useHudStore((state) => state.setMinimized)
  const { fitView } = useReactFlow()
  const fitCanvasToView = useEffectEvent((duration = 420) => {
    fitView({ duration, maxZoom: 1.08, padding: 0.22 })
  })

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
    <div ref={containerRef} className="relative h-full w-full overflow-hidden bg-black">
      <CanvasBackdrop />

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
