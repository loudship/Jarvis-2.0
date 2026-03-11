import { startTransition, useDeferredValue, useEffect, useMemo } from 'react'
import {
  Background,
  Controls,
  MiniMap,
  ReactFlow,
  ReactFlowProvider,
  useEdgesState,
  useNodesState,
  useReactFlow,
} from '@xyflow/react'

import { selectActiveExecution, selectActiveNodeRuns, useMatrixStore } from '../../store/matrixStore'
import { executionNodeTypes } from './ExecutionNode'
import { buildFlowGraph } from './buildFlowGraph'

function WorkspaceCanvasInner() {
  const executions = useMatrixStore((state) =>
    Object.values(state.pipelineExecutions).sort((left, right) => Number(right.updated_at ?? 0) - Number(left.updated_at ?? 0)),
  )
  const activeExecution = useMatrixStore(selectActiveExecution)
  const activeNodeRuns = useMatrixStore(selectActiveNodeRuns)
  const selectExecution = useMatrixStore((state) => state.selectExecution)
  const [nodes, setNodes, onNodesChange] = useNodesState([])
  const [edges, setEdges, onEdgesChange] = useEdgesState([])
  const { fitView } = useReactFlow()

  const deferredExecution = useDeferredValue(activeExecution)
  const deferredNodeRuns = useDeferredValue(activeNodeRuns)

  const flowGraph = useMemo(
    () => buildFlowGraph(deferredExecution, deferredNodeRuns),
    [deferredExecution, deferredNodeRuns],
  )

  useEffect(() => {
    startTransition(() => {
      setNodes(flowGraph.nodes)
      setEdges(flowGraph.edges)
    })
  }, [flowGraph.edges, flowGraph.nodes, setEdges, setNodes])

  useEffect(() => {
    if (!flowGraph.nodes.length) {
      return
    }
    const frame = window.requestAnimationFrame(() => {
      fitView({ duration: 420, maxZoom: 1.2, padding: 0.2 })
    })
    return () => window.cancelAnimationFrame(frame)
  }, [fitView, flowGraph.nodes.length, activeExecution?.execution_id])

  return (
    <div className="relative h-full overflow-hidden rounded-[1.75rem] border border-cyan-400/12 bg-black/40">
      <div className="pointer-events-none absolute inset-0 bg-grid-cyan opacity-30" />

      <div className="absolute left-5 top-5 z-10 flex items-center gap-3">
        <div className="panel-shell rounded-2xl px-4 py-3">
          <div className="font-mono text-[0.68rem] uppercase tracking-[0.34em] text-cyan-400/78">Interactive Canvas</div>
          <div className="mt-1 text-sm text-cyan-100/80">
            {activeExecution ? `${activeExecution.status} | ${activeExecution.graph_id}` : 'Awaiting live pipeline activity'}
          </div>
        </div>

        <label className="panel-shell flex items-center gap-3 rounded-2xl px-4 py-3 text-sm text-cyan-100/82">
          <span className="font-mono text-[0.68rem] uppercase tracking-[0.34em] text-cyan-400/78">Execution</span>
          <select
            value={activeExecution?.execution_id ?? ''}
            onChange={(event) => selectExecution(event.target.value)}
            className="rounded-xl border border-cyan-400/18 bg-black/45 px-3 py-2 text-sm text-cyan-100 outline-none"
          >
            <option value="">Latest active execution</option>
            {executions.map((execution) => (
              <option key={execution.execution_id} value={execution.execution_id}>
                {execution.execution_id} | {execution.status}
              </option>
            ))}
          </select>
        </label>
      </div>

      <ReactFlow
        nodes={nodes}
        edges={edges}
        onNodesChange={onNodesChange}
        onEdgesChange={onEdgesChange}
        fitView
        minZoom={0.25}
        maxZoom={1.75}
        defaultEdgeOptions={{
          style: { stroke: 'rgba(77, 228, 255, 0.58)', strokeWidth: 1.4 },
        }}
        nodeTypes={executionNodeTypes}
      >
        <Background gap={40} color="rgba(77, 228, 255, 0.08)" />
        <MiniMap
          pannable
          zoomable
          nodeColor={(node) => (node.data?.isActive ? 'rgba(77, 228, 255, 0.9)' : 'rgba(45, 212, 191, 0.48)')}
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
