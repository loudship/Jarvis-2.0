import { applyNodeChanges, type NodeChange } from '@xyflow/react'
import { create } from 'zustand'

import { buildFallbackLayout, buildFlowGraph, defaultLaneOrder } from '../features/workspace/buildFlowGraph'
import { buildExecutionProjections, buildLayoutJobs } from '../features/workspace/executionProjection'
import type { ExecutionStoreState } from './executionStore'
import type { ExecutionProjection, LaneKey, LayoutJob, LayoutResult } from '../types/bridge'

type LayoutMode = 'elk' | 'fallback'
type LayoutStatus = 'idle' | 'pending' | 'ready' | 'degraded'
export type SelectedCanvasNode = { executionId: string; nodeId: string }
type NodePositionOverride = { x: number; y: number }
type NodeSizeOverride = { width: number; height: number }
type NodePositionOverrides = Record<string, Record<string, NodePositionOverride>>
type NodeSizeOverrides = Record<string, Record<string, NodeSizeOverride>>
type ViewportNode = ReturnType<typeof buildFlowGraph>['nodes'][number]
type ViewportNodeChange = NodeChange<ViewportNode>

type CanvasState = {
  projections: Record<string, ExecutionProjection>
  orderedProjectionIds: string[]
  selectedProjectionId: string
  selectedNode: SelectedCanvasNode | null
  laneOrder: LaneKey[]
  layoutJobs: LayoutJob[]
  layoutRequestVersion: number
  layoutStatus: LayoutStatus
  layoutMode: LayoutMode
  layoutRevision: number
  viewportNodes: ReturnType<typeof buildFlowGraph>['nodes']
  viewportEdges: ReturnType<typeof buildFlowGraph>['edges']
  nodeLayouts: Record<string, Record<string, { x: number; y: number }>>
  nodePositionOverrides: NodePositionOverrides
  nodeSizeOverrides: NodeSizeOverrides
  syncFromExecutionState: (input: ExecutionStoreState) => void
  selectProjection: (projectionId: string) => void
  selectNode: (executionId: string, nodeId: string) => void
  clearSelectedNode: () => void
  applyViewportNodeChanges: (changes: ViewportNodeChange[]) => void
  markLayoutPending: () => void
  applyLayoutResults: (results: LayoutResult[], mode?: LayoutMode) => void
  applyFallbackLayout: () => void
  markLayoutDegraded: () => void
}

function chooseSelection(
  orderedProjectionIds: string[],
  projections: Record<string, ExecutionProjection>,
  previousProjectionId: string,
): string {
  if (previousProjectionId && projections[previousProjectionId]) {
    return previousProjectionId
  }
  return (
    orderedProjectionIds.find((projectionId) => {
      const projection = projections[projectionId]
      return projection && ['queued', 'running', 'starting'].includes(projection.status)
    }) ?? orderedProjectionIds[0] ?? ''
  )
}

function stableProjectionOrder(
  projections: Record<string, ExecutionProjection>,
  laneOrder: LaneKey[],
): string[] {
  return Object.values(projections)
    .sort((left, right) => {
      const laneDelta = laneOrder.indexOf(left.laneKey) - laneOrder.indexOf(right.laneKey)
      if (laneDelta !== 0) {
        return laneDelta
      }
      return right.updatedAt - left.updatedAt
    })
    .map((projection) => projection.projectionId)
}

function hasTopologyChanges(
  nextProjections: Record<string, ExecutionProjection>,
  previousProjections: Record<string, ExecutionProjection>,
): boolean {
  const nextIds = Object.keys(nextProjections)
  const previousIds = Object.keys(previousProjections)
  if (nextIds.length !== previousIds.length) {
    return true
  }
  return nextIds.some((projectionId) => {
    const previous = previousProjections[projectionId]
    const next = nextProjections[projectionId]
    return !previous || previous.topologyRevision !== next.topologyRevision
  })
}

function pruneProjectionNodeMap<T extends { x?: number; y?: number; width?: number; height?: number }>(
  map: Record<string, Record<string, T>>,
  projections: Record<string, ExecutionProjection>,
): Record<string, Record<string, T>> {
  return Object.fromEntries(
    Object.values(projections).map((projection) => {
      const currentEntries = map[projection.projectionId] ?? {}
      const validNodeIds = new Set(projection.nodeIds)
      const nextEntries = Object.fromEntries(
        Object.entries(currentEntries).filter(([nodeId]) => validNodeIds.has(nodeId)),
      ) as Record<string, T>
      return [projection.projectionId, nextEntries]
    }),
  )
}

function withProjectionEntry<T extends object>(
  map: Record<string, Record<string, T>>,
  projectionId: string,
  nodeId: string,
  value: T,
): Record<string, Record<string, T>> {
  return {
    ...map,
    [projectionId]: {
      ...(map[projectionId] ?? {}),
      [nodeId]: value,
    },
  }
}

function resolveEffectiveLayoutPositions(results: LayoutResult[], overrides: NodePositionOverrides): LayoutResult[] {
  return results.map((result) => {
    const projectionOverrides = overrides[result.projectionId] ?? {}
    if (!Object.keys(projectionOverrides).length) {
      return result
    }

    return {
      ...result,
      positions: {
        ...result.positions,
        ...projectionOverrides,
      },
    }
  })
}

export const useCanvasStore = create<CanvasState>((set) => ({
  projections: {},
  orderedProjectionIds: [],
  selectedProjectionId: '',
  selectedNode: null,
  laneOrder: defaultLaneOrder(),
  layoutJobs: [],
  layoutRequestVersion: 0,
  layoutStatus: 'idle',
  layoutMode: 'elk',
  layoutRevision: 0,
  viewportNodes: [],
  viewportEdges: [],
  nodeLayouts: {},
  nodePositionOverrides: {},
  nodeSizeOverrides: {},
  syncFromExecutionState: (input) =>
    set((state) => {
      const projections = buildExecutionProjections(input)
      const topologyChanged = hasTopologyChanges(projections, state.projections)
      const nodeLayouts = pruneProjectionNodeMap(state.nodeLayouts, projections)
      const nodePositionOverrides = pruneProjectionNodeMap(state.nodePositionOverrides, projections)
      const nodeSizeOverrides = pruneProjectionNodeMap(state.nodeSizeOverrides, projections)
      const orderedProjectionIds = topologyChanged ? stableProjectionOrder(projections, state.laneOrder) : state.orderedProjectionIds
      const selectedProjectionId = chooseSelection(
        topologyChanged ? orderedProjectionIds : state.orderedProjectionIds,
        projections,
        state.selectedProjectionId,
      )
      const selectedNode =
        state.selectedNode &&
        projections[state.selectedNode.executionId]?.nodes.some((node) => node.id === state.selectedNode?.nodeId)
          ? state.selectedNode
          : null
      const layoutJobs = topologyChanged ? buildLayoutJobs(projections, nodeLayouts, nodeSizeOverrides) : state.layoutJobs

      return {
        projections,
        orderedProjectionIds: topologyChanged ? orderedProjectionIds : state.orderedProjectionIds,
        selectedProjectionId,
        selectedNode,
        nodeLayouts,
        nodePositionOverrides,
        nodeSizeOverrides,
        layoutJobs,
        layoutRequestVersion: topologyChanged ? state.layoutRequestVersion + 1 : state.layoutRequestVersion,
        layoutStatus: topologyChanged ? 'pending' : state.layoutStatus,
      }
    }),
  selectProjection: (selectedProjectionId) =>
    set((state) => ({
      selectedProjectionId,
      selectedNode: state.selectedNode?.executionId === selectedProjectionId ? state.selectedNode : null,
    })),
  selectNode: (executionId, nodeId) =>
    set({
      selectedProjectionId: executionId,
      selectedNode: { executionId, nodeId },
    }),
  clearSelectedNode: () => set({ selectedNode: null }),
  applyViewportNodeChanges: (changes) =>
    set((state) => {
      if (!changes.length) {
        return state
      }

      const nextViewportNodes = applyNodeChanges<ViewportNode>(changes, state.viewportNodes)
      let nextLayouts = state.nodeLayouts
      let nextPositionOverrides = state.nodePositionOverrides
      let nextSizeOverrides = state.nodeSizeOverrides
      const nextNodeLookup = new Map(nextViewportNodes.map((node) => [node.id, node]))

      for (const change of changes) {
        if (!('id' in change)) {
          continue
        }

        const node = nextNodeLookup.get(change.id)
        const executionId = String(node?.data?.executionId ?? '')
        const nodeId = String(node?.data?.nodeId ?? '')
        if (!executionId || !nodeId) {
          continue
        }

        if (change.type === 'position' && node?.position) {
          const position = {
            x: Math.round(node.position.x),
            y: Math.round(node.position.y),
          }
          nextPositionOverrides = withProjectionEntry(nextPositionOverrides, executionId, nodeId, position)
          nextLayouts = withProjectionEntry(nextLayouts, executionId, nodeId, position)
        }

        if (change.type === 'dimensions' && change.dimensions) {
          const width = Math.round(change.dimensions.width)
          const height = Math.round(change.dimensions.height)
          if (width > 0 && height > 0) {
            nextSizeOverrides = withProjectionEntry(nextSizeOverrides, executionId, nodeId, { width, height })
          }
        }
      }

      return {
        viewportNodes: nextViewportNodes,
        nodeLayouts: nextLayouts,
        nodePositionOverrides: nextPositionOverrides,
        nodeSizeOverrides: nextSizeOverrides,
      }
    }),
  markLayoutPending: () => set({ layoutStatus: 'pending' }),
  applyLayoutResults: (results, mode = 'elk') =>
    set((state) => {
      const effectiveResults = resolveEffectiveLayoutPositions(results, state.nodePositionOverrides)
      const nodeLayouts = { ...state.nodeLayouts }
      for (const result of effectiveResults) {
        nodeLayouts[result.projectionId] = result.positions
      }
      const { nodes, edges } = buildFlowGraph(state.projections, effectiveResults, state.nodeSizeOverrides)
      return {
        nodeLayouts,
        viewportNodes: nodes,
        viewportEdges: edges,
        layoutStatus: 'ready',
        layoutMode: mode,
        layoutRevision: state.layoutRevision + 1,
      }
    }),
  applyFallbackLayout: () =>
    set((state) => {
      const results = buildFallbackLayout(state.layoutJobs, state.laneOrder)
      const effectiveResults = resolveEffectiveLayoutPositions(results, state.nodePositionOverrides)
      const nodeLayouts = { ...state.nodeLayouts }
      for (const result of effectiveResults) {
        nodeLayouts[result.projectionId] = result.positions
      }
      const { nodes, edges } = buildFlowGraph(state.projections, effectiveResults, state.nodeSizeOverrides)
      return {
        nodeLayouts,
        viewportNodes: nodes,
        viewportEdges: edges,
        layoutStatus: 'ready',
        layoutMode: 'fallback',
        layoutRevision: state.layoutRevision + 1,
      }
    }),
  markLayoutDegraded: () => set({ layoutStatus: 'degraded', layoutMode: 'fallback' }),
}))

export function selectActiveProjection(state: CanvasState): ExecutionProjection | undefined {
  return state.selectedProjectionId ? state.projections[state.selectedProjectionId] : undefined
}
