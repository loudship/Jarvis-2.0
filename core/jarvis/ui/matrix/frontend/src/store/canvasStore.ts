import { create } from 'zustand'

import { buildFallbackLayout, buildFlowGraph, defaultLaneOrder } from '../features/workspace/buildFlowGraph'
import { buildExecutionProjections, buildLayoutJobs } from '../features/workspace/executionProjection'
import type { ExecutionStoreState } from './executionStore'
import type { ExecutionProjection, LaneKey, LayoutJob, LayoutResult } from '../types/bridge'

type LayoutMode = 'elk' | 'fallback'
type LayoutStatus = 'idle' | 'pending' | 'ready' | 'degraded'

type CanvasState = {
  projections: Record<string, ExecutionProjection>
  orderedProjectionIds: string[]
  selectedProjectionId: string
  laneOrder: LaneKey[]
  layoutJobs: LayoutJob[]
  layoutRequestVersion: number
  layoutStatus: LayoutStatus
  layoutMode: LayoutMode
  layoutRevision: number
  viewportNodes: ReturnType<typeof buildFlowGraph>['nodes']
  viewportEdges: ReturnType<typeof buildFlowGraph>['edges']
  nodeLayouts: Record<string, Record<string, { x: number; y: number }>>
  syncFromExecutionState: (input: ExecutionStoreState) => void
  selectProjection: (projectionId: string) => void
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

export const useCanvasStore = create<CanvasState>((set) => ({
  projections: {},
  orderedProjectionIds: [],
  selectedProjectionId: '',
  laneOrder: defaultLaneOrder(),
  layoutJobs: [],
  layoutRequestVersion: 0,
  layoutStatus: 'idle',
  layoutMode: 'elk',
  layoutRevision: 0,
  viewportNodes: [],
  viewportEdges: [],
  nodeLayouts: {},
  syncFromExecutionState: (input) =>
    set((state) => {
      const projections = buildExecutionProjections(input)
      const topologyChanged = hasTopologyChanges(projections, state.projections)
      const orderedProjectionIds = topologyChanged ? stableProjectionOrder(projections, state.laneOrder) : state.orderedProjectionIds
      const selectedProjectionId = chooseSelection(
        topologyChanged ? orderedProjectionIds : state.orderedProjectionIds,
        projections,
        state.selectedProjectionId,
      )
      const layoutJobs = topologyChanged ? buildLayoutJobs(projections, state.nodeLayouts) : state.layoutJobs

      return {
        projections,
        orderedProjectionIds: topologyChanged ? orderedProjectionIds : state.orderedProjectionIds,
        selectedProjectionId,
        layoutJobs,
        layoutRequestVersion: topologyChanged ? state.layoutRequestVersion + 1 : state.layoutRequestVersion,
        layoutStatus: topologyChanged ? 'pending' : state.layoutStatus,
      }
    }),
  selectProjection: (selectedProjectionId) => set({ selectedProjectionId }),
  markLayoutPending: () => set({ layoutStatus: 'pending' }),
  applyLayoutResults: (results, mode = 'elk') =>
    set((state) => {
      const nodeLayouts = { ...state.nodeLayouts }
      for (const result of results) {
        nodeLayouts[result.projectionId] = result.positions
      }
      const { nodes, edges } = buildFlowGraph(state.projections, results)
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
      const nodeLayouts = { ...state.nodeLayouts }
      for (const result of results) {
        nodeLayouts[result.projectionId] = result.positions
      }
      const { nodes, edges } = buildFlowGraph(state.projections, results)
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
