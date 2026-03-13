import { useEffect, useEffectEvent, useRef, useState, type MouseEvent as ReactMouseEvent } from 'react'
import { ReactFlow, ReactFlowProvider, useReactFlow } from '@xyflow/react'

import { executionNodeTypes } from './ExecutionNode'
import { FabricatorMenu } from './FabricatorMenu'
import { RadialActionMenu } from './RadialActionMenu'
import { CanvasBackdrop } from './CanvasBackdrop'
import { useCanvasLayout } from './useCanvasLayout'
import { useCanvasStore, useHudStore } from '../../store/matrixStore'
import type { NodeTemplateManifest } from '../../types/bridge'

type FabricatorState = { x: number; y: number; projectionId: string }
type RadialState = { x: number; y: number; executionId: string; nodeId: string; bypassed: boolean }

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
  const lastPointerRef = useRef({ x: window.innerWidth / 2, y: window.innerHeight / 2 })
  const [fabricatorState, setFabricatorState] = useState<FabricatorState | null>(null)
  const [radialState, setRadialState] = useState<RadialState | null>(null)

  const selectProjection = useCanvasStore((state) => state.selectProjection)
  const selectNode = useCanvasStore((state) => state.selectNode)
  const applyViewportNodeChanges = useCanvasStore((state) => state.applyViewportNodeChanges)
  const connectViewportNodes = useCanvasStore((state) => state.connectViewportNodes)
  const validateConnection = useCanvasStore((state) => state.validateConnection)
  const beginConnectionPreview = useCanvasStore((state) => state.beginConnectionPreview)
  const clearConnectionPreview = useCanvasStore((state) => state.clearConnectionPreview)
  const spawnNodeFromTemplate = useCanvasStore((state) => state.spawnNodeFromTemplate)
  const cloneNode = useCanvasStore((state) => state.cloneNode)
  const deleteNode = useCanvasStore((state) => state.deleteNode)
  const toggleNodeBypass = useCanvasStore((state) => state.toggleNodeBypass)
  const beginNodeRename = useCanvasStore((state) => state.beginNodeRename)
  const nodes = useCanvasStore((state) => state.viewportNodes)
  const edges = useCanvasStore((state) => state.viewportEdges)
  const projections = useCanvasStore((state) => state.projections)
  const selectedProjectionId = useCanvasStore((state) => state.selectedProjectionId)
  const layoutJobs = useCanvasStore((state) => state.layoutJobs)
  const layoutRevision = useCanvasStore((state) => state.layoutRevision)
  const nodeTemplates = useCanvasStore((state) => state.nodeTemplates)
  const bringHudToFront = useHudStore((state) => state.bringToFront)
  const setHudOpen = useHudStore((state) => state.setOpen)
  const setHudMinimized = useHudStore((state) => state.setMinimized)
  const { fitView, screenToFlowPosition } = useReactFlow()

  const closeMenus = useEffectEvent(() => {
    setFabricatorState(null)
    setRadialState(null)
  })

  const fitCanvasToView = useEffectEvent((duration = 420) => {
    const targetProjectionId = layoutJobs.length === 1 ? layoutJobs[0]?.projectionId : ''
    if (targetProjectionId) {
      const targetNodes = nodes.filter((node) => String(node.data?.executionId ?? '') === targetProjectionId)
      if (targetNodes.length) {
        fitView({
          duration,
          maxZoom: 1.08,
          padding: 0.22,
          nodes: targetNodes.map((node) => ({ id: node.id })),
        })
        return
      }
    }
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
  }, [fitCanvasToView, layoutRevision, nodes.length])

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
  }, [fitCanvasToView, nodes.length])

  useEffect(() => {
    const handleKeyDown = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement | null
      const tagName = String(target?.tagName ?? '').toLowerCase()
      const isTypingSurface =
        tagName === 'input' || tagName === 'textarea' || Boolean(target?.isContentEditable)

      if (event.key === 'Escape') {
        closeMenus()
        clearConnectionPreview()
        return
      }

      if (isTypingSurface || !(event.ctrlKey || event.metaKey) || event.key.toLowerCase() !== 'k') {
        return
      }

      const projection = projections[selectedProjectionId]
      if (!projection || projection.family !== 'pipeline') {
        return
      }

      event.preventDefault()
      setRadialState(null)
      setFabricatorState({
        x: lastPointerRef.current.x,
        y: lastPointerRef.current.y,
        projectionId: selectedProjectionId,
      })
    }

    window.addEventListener('keydown', handleKeyDown)
    return () => window.removeEventListener('keydown', handleKeyDown)
  }, [clearConnectionPreview, closeMenus, projections, selectedProjectionId])

  const templateList = Object.values(nodeTemplates)

  const handleTemplateSelect = (template: NodeTemplateManifest) => {
    if (!fabricatorState) {
      return
    }
    const position = screenToFlowPosition({
      x: fabricatorState.x,
      y: fabricatorState.y,
    })
    spawnNodeFromTemplate(fabricatorState.projectionId, template, position)
    setFabricatorState(null)
  }

  const projectionIsEditable = Boolean(selectedProjectionId && projections[selectedProjectionId]?.family === 'pipeline')

  return (
    <div
      ref={containerRef}
      className="relative h-full w-full overflow-hidden bg-black"
      onDoubleClick={(event: ReactMouseEvent<HTMLDivElement>) => {
        const target = event.target as HTMLElement | null
        if (!projectionIsEditable || !target?.closest('.react-flow__pane')) {
          return
        }
        setRadialState(null)
        setFabricatorState({
          x: event.clientX,
          y: event.clientY,
          projectionId: selectedProjectionId,
        })
      }}
      onPointerMove={(event) => {
        lastPointerRef.current = {
          x: event.clientX,
          y: event.clientY,
        }
      }}
    >
      <CanvasBackdrop />

      <ReactFlow
        nodes={nodes}
        edges={edges}
        fitView
        nodesDraggable
        minZoom={0.18}
        maxZoom={1.75}
        nodeTypes={executionNodeTypes}
        isValidConnection={(edgeOrConnection) =>
          validateConnection({
            source: String(edgeOrConnection.source ?? ''),
            target: String(edgeOrConnection.target ?? ''),
            sourceHandle: edgeOrConnection.sourceHandle === undefined ? null : edgeOrConnection.sourceHandle,
            targetHandle: edgeOrConnection.targetHandle === undefined ? null : edgeOrConnection.targetHandle,
          })
        }
        onConnect={connectViewportNodes}
        onConnectEnd={() => clearConnectionPreview()}
        onConnectStart={(_event, params) => {
          const node = nodes.find((candidate) => candidate.id === params.nodeId)
          const executionId = String(node?.data?.executionId ?? '')
          const nodeId = String(node?.data?.nodeId ?? '')
          if (!executionId || !nodeId || params.handleType !== 'source') {
            return
          }
          selectProjection(executionId)
          const ports = Array.isArray(node?.data?.ports) ? node.data.ports : []
          const handleId =
            params.handleId && !params.handleId.startsWith('rf__')
              ? params.handleId
              : ports.find((port) => port.direction === 'output')?.id ?? ''
          const portType =
            ports.find((port) => port.direction === 'output' && port.id === handleId)?.port_type ?? 'any'
          beginConnectionPreview({
            executionId,
            nodeId,
            handleId,
            portType: String(portType || 'any'),
          })
        }}
        onNodesChange={applyViewportNodeChanges}
        onNodeClick={(_event, node) => {
          const executionId = String(node.data?.executionId ?? '')
          const nodeId = String(node.data?.nodeId ?? '')
          if (executionId) {
            closeMenus()
            selectNode(executionId, nodeId || String(node.id))
            setHudOpen('inspector', true)
            setHudMinimized('inspector', false)
            bringHudToFront('inspector')
          }
        }}
        onNodeContextMenu={(event, node) => {
          event.preventDefault()
          const executionId = String(node.data?.executionId ?? '')
          const nodeId = String(node.data?.nodeId ?? '')
          if (!executionId || !nodeId || projections[executionId]?.family !== 'pipeline') {
            return
          }
          selectProjection(executionId)
          selectNode(executionId, nodeId)
          setFabricatorState(null)
          setRadialState({
            x: event.clientX,
            y: event.clientY,
            executionId,
            nodeId,
            bypassed: Boolean(node.data?.bypassed),
          })
        }}
        onPaneClick={() => {
          closeMenus()
          clearConnectionPreview()
        }}
      />

      {fabricatorState || radialState ? (
        <div
          className="absolute inset-0 z-30"
          onClick={() => closeMenus()}
          onContextMenu={(event: ReactMouseEvent<HTMLDivElement>) => {
            event.preventDefault()
            closeMenus()
          }}
        >
          {fabricatorState ? (
            <div onClick={(event) => event.stopPropagation()}>
              <FabricatorMenu
                anchor={fabricatorState}
                templates={templateList}
                onClose={() => setFabricatorState(null)}
                onSelect={handleTemplateSelect}
              />
            </div>
          ) : null}
          {radialState ? (
            <div onClick={(event) => event.stopPropagation()}>
              <RadialActionMenu
                anchor={radialState}
                bypassed={radialState.bypassed}
                onAction={(action) => {
                  if (action === 'purge') {
                    deleteNode(radialState.executionId, radialState.nodeId)
                  }
                  if (action === 'clone') {
                    cloneNode(radialState.executionId, radialState.nodeId)
                  }
                  if (action === 'bypass') {
                    toggleNodeBypass(radialState.executionId, radialState.nodeId)
                  }
                  if (action === 'rename') {
                    beginNodeRename(radialState.executionId, radialState.nodeId)
                  }
                  setRadialState(null)
                }}
              />
            </div>
          ) : null}
        </div>
      ) : null}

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
