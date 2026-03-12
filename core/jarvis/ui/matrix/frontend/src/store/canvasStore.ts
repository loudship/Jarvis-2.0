import { addEdge, applyNodeChanges, type Connection, type NodeChange } from '@xyflow/react'
import { create } from 'zustand'
import { persist } from 'zustand/middleware'

import { buildFallbackLayout, buildFlowGraph, defaultLaneOrder } from '../features/workspace/buildFlowGraph'
import { DEFAULT_SOURCE_HANDLE_IDS, DEFAULT_TARGET_HANDLE_IDS } from '../features/workspace/connectionAnchors'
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
type ManualEdgeOverride = ExecutionProjection['edges'][number]
type ManualEdgeOverrides = Record<string, Record<string, ManualEdgeOverride>>
type OptimisticExecutionNodeIds = Record<string, string[]>
type ViewportNode = ReturnType<typeof buildFlowGraph>['nodes'][number]
type ViewportNodeChange = NodeChange<ViewportNode>
type ConnectViewportResult = {
  accepted: boolean
  reason: string
}
type PersistedCanvasLayoutState = Pick<
  CanvasState,
  'nodeLayouts' | 'nodePositionOverrides' | 'nodeSizeOverrides' | 'manualEdgeOverrides'
>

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
  manualEdgeOverrides: ManualEdgeOverrides
  optimisticExecutionNodeIds: OptimisticExecutionNodeIds
  syncFromExecutionState: (input: ExecutionStoreState) => void
  selectProjection: (projectionId: string) => void
  selectNode: (executionId: string, nodeId: string) => void
  clearSelectedNode: () => void
  applyViewportNodeChanges: (changes: ViewportNodeChange[]) => void
  connectViewportNodes: (connection: Connection) => ConnectViewportResult
  startOptimisticExecution: (projectionId: string, nodeIds: string[]) => void
  clearOptimisticExecution: (projectionId: string) => void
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

function buildCurrentLayoutResults(
  projections: Record<string, ExecutionProjection>,
  nodeLayouts: Record<string, Record<string, { x: number; y: number }>>,
  viewportNodes: ViewportNode[],
): LayoutResult[] {
  const viewportNodeLookup = new Map(viewportNodes.map((node) => [node.id, node.position]))

  return Object.values(projections).map((projection) => {
    const positions = Object.fromEntries(
      projection.nodes.map((node, index) => {
        const viewportNodeId = `${projection.projectionId}:${node.id}`
        return [
          node.id,
          nodeLayouts[projection.projectionId]?.[node.id] ??
            viewportNodeLookup.get(viewportNodeId) ?? {
              x: 120 + index * 360,
              y: 120,
            },
        ]
      }),
    )

    return {
      projectionId: projection.projectionId,
      executionId: projection.executionId,
      topologyRevision: projection.topologyRevision,
      laneKey: projection.laneKey,
      positions,
      bounds: {
        x: 0,
        y: 0,
        width: 0,
        height: 0,
      },
    }
  })
}

function pruneManualEdgeOverrides(
  map: ManualEdgeOverrides,
  projections: Record<string, ExecutionProjection>,
  previousProjections: Record<string, ExecutionProjection>,
): ManualEdgeOverrides {
  return Object.fromEntries(
    Object.values(projections).flatMap((projection) => {
      const previousProjection = previousProjections[projection.projectionId]
      if (!previousProjection || previousProjection.topologyRevision !== projection.topologyRevision) {
        return []
      }

      const currentEntries = map[projection.projectionId] ?? {}
      const validNodeIds = new Set(projection.nodeIds)
      const nextEntries = Object.fromEntries(
        Object.entries(currentEntries).filter(([, edge]) => validNodeIds.has(edge.source) && validNodeIds.has(edge.target)),
      ) as Record<string, ManualEdgeOverride>
      return Object.keys(nextEntries).length ? [[projection.projectionId, nextEntries]] : []
    }),
  )
}

function pruneOptimisticExecutions(
  map: OptimisticExecutionNodeIds,
  projections: Record<string, ExecutionProjection>,
): OptimisticExecutionNodeIds {
  return Object.fromEntries(
    Object.entries(map).flatMap(([projectionId, nodeIds]) => {
      const projection = projections[projectionId]
      if (!projection) {
        return [[projectionId, nodeIds]]
      }

      const status = String(projection.status ?? '').toLowerCase()
      if (['succeeded', 'completed', 'failed', 'cancelled', 'degraded'].includes(status)) {
        return []
      }

      const validNodeIds = nodeIds.filter((nodeId) => projection.nodeIds.includes(nodeId))
      const fallbackNodeIds = validNodeIds.length
        ? validNodeIds
        : projection.entryNodeIds.filter((nodeId) => projection.nodeIds.includes(nodeId))
      return fallbackNodeIds.length ? [[projectionId, fallbackNodeIds]] : []
    }),
  )
}

function rebuildViewportGraph(
  state: Pick<
    CanvasState,
    | 'projections'
    | 'nodeLayouts'
    | 'viewportNodes'
    | 'nodeSizeOverrides'
    | 'manualEdgeOverrides'
    | 'optimisticExecutionNodeIds'
  >,
) {
  const currentResults = buildCurrentLayoutResults(state.projections, state.nodeLayouts, state.viewportNodes)
  return buildFlowGraph(
    state.projections,
    currentResults,
    state.nodeSizeOverrides,
    state.manualEdgeOverrides,
    state.optimisticExecutionNodeIds,
  )
}

const INPUT_PRIORITY = ['prompt', 'draft', 'query', 'topic', 'payload']

function resolvePreferredPortId(node: ViewportNode | undefined, direction: 'input' | 'output'): string {
  const ports = Array.isArray(node?.data?.ports) ? node.data.ports : []
  const filtered = ports.filter((port) => port.direction === direction)
  if (!filtered.length) {
    return ''
  }

  if (direction === 'input') {
    for (const portId of INPUT_PRIORITY) {
      const match = filtered.find((port) => port.id === portId)
      if (match) {
        return match.id
      }
    }
    const typedMatch = filtered.find((port) => ['text', 'any'].includes(String(port.port_type ?? '').toLowerCase()))
    return typedMatch?.id ?? filtered[0].id
  }

  const typedMatch = filtered.find((port) => ['text', 'json', 'any'].includes(String(port.port_type ?? '').toLowerCase()))
  return typedMatch?.id ?? filtered[0].id
}

function normalizeConnectionHandle(
  handleId: string | null | undefined,
  node: ViewportNode | undefined,
  direction: 'input' | 'output',
): string | undefined {
  if (!handleId) {
    return resolvePreferredPortId(node, direction) || undefined
  }

  if (
    (direction === 'output' && DEFAULT_SOURCE_HANDLE_IDS.some((anchorId) => anchorId === handleId)) ||
    (direction === 'input' && DEFAULT_TARGET_HANDLE_IDS.some((anchorId) => anchorId === handleId))
  ) {
    return resolvePreferredPortId(node, direction) || undefined
  }

  return handleId
}

function hasMeaningfulViewportNodeChange(
  changes: ViewportNodeChange[],
  viewportNodes: ViewportNode[],
  nodePositionOverrides: NodePositionOverrides,
  nodeSizeOverrides: NodeSizeOverrides,
): boolean {
  const nodeLookup = new Map(viewportNodes.map((node) => [node.id, node]))

  return changes.some((change) => {
    if (!('id' in change)) {
      return false
    }

    const node = nodeLookup.get(change.id)
    const executionId = String(node?.data?.executionId ?? '')
    const nodeId = String(node?.data?.nodeId ?? '')
    if (!executionId || !nodeId) {
      return false
    }

    if (change.type === 'position' && node?.position) {
      const currentPosition = nodePositionOverrides[executionId]?.[nodeId] ?? node.position
      const nextPosition = change.position ?? node.position
      return (
        Math.round(currentPosition.x) !== Math.round(nextPosition.x) ||
        Math.round(currentPosition.y) !== Math.round(nextPosition.y)
      )
    }

    if (change.type === 'dimensions' && change.dimensions && node) {
      const currentWidth = Math.round(nodeSizeOverrides[executionId]?.[nodeId]?.width ?? node.width ?? 0)
      const currentHeight = Math.round(nodeSizeOverrides[executionId]?.[nodeId]?.height ?? node.height ?? 0)
      return (
        currentWidth !== Math.round(change.dimensions.width) ||
        currentHeight !== Math.round(change.dimensions.height)
      )
    }

    return false
  })
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return Boolean(value) && typeof value === 'object' && !Array.isArray(value)
}

function toRoundedNumber(value: unknown): number | null {
  const parsed = Number(value)
  return Number.isFinite(parsed) ? Math.round(parsed) : null
}

function sanitizePositionMap(input: unknown): Record<string, Record<string, { x: number; y: number }>> {
  if (!isRecord(input)) {
    return {}
  }

  return Object.fromEntries(
    Object.entries(input).flatMap(([projectionId, rawProjectionEntries]) => {
      if (!isRecord(rawProjectionEntries)) {
        return []
      }

      const nextProjectionEntries = Object.fromEntries(
        Object.entries(rawProjectionEntries).flatMap(([nodeId, rawNodeValue]) => {
          if (!isRecord(rawNodeValue)) {
            return []
          }

          const x = toRoundedNumber(rawNodeValue.x)
          const y = toRoundedNumber(rawNodeValue.y)
          if (x === null || y === null) {
            return []
          }

          return [[nodeId, { x, y }]]
        }),
      ) as Record<string, { x: number; y: number }>

      return Object.keys(nextProjectionEntries).length ? [[projectionId, nextProjectionEntries]] : []
    }),
  ) as Record<string, Record<string, { x: number; y: number }>>
}

function sanitizeSizeMap(input: unknown): Record<string, Record<string, { width: number; height: number }>> {
  if (!isRecord(input)) {
    return {}
  }

  return Object.fromEntries(
    Object.entries(input).flatMap(([projectionId, rawProjectionEntries]) => {
      if (!isRecord(rawProjectionEntries)) {
        return []
      }

      const nextProjectionEntries = Object.fromEntries(
        Object.entries(rawProjectionEntries).flatMap(([nodeId, rawNodeValue]) => {
          if (!isRecord(rawNodeValue)) {
            return []
          }

          const width = toRoundedNumber(rawNodeValue.width)
          const height = toRoundedNumber(rawNodeValue.height)
          if (width === null || height === null || width <= 0 || height <= 0) {
            return []
          }

          return [[nodeId, { width, height }]]
        }),
      ) as Record<string, { width: number; height: number }>

      return Object.keys(nextProjectionEntries).length ? [[projectionId, nextProjectionEntries]] : []
    }),
  ) as Record<string, Record<string, { width: number; height: number }>>
}

function sanitizeManualEdgeOverrideMap(input: unknown): ManualEdgeOverrides {
  if (!isRecord(input)) {
    return {}
  }

  return Object.fromEntries(
    Object.entries(input).flatMap(([projectionId, rawProjectionEntries]) => {
      if (!isRecord(rawProjectionEntries)) {
        return []
      }

      const nextProjectionEntries = Object.fromEntries(
        Object.entries(rawProjectionEntries).flatMap(([edgeId, rawEdgeValue]) => {
          if (!isRecord(rawEdgeValue)) {
            return []
          }

          const id = String(rawEdgeValue.id ?? edgeId).trim()
          const source = String(rawEdgeValue.source ?? '').trim()
          const target = String(rawEdgeValue.target ?? '').trim()
          if (!id || !source || !target) {
            return []
          }

          return [[edgeId, {
            id,
            source,
            target,
            sourceHandle: typeof rawEdgeValue.sourceHandle === 'string' ? rawEdgeValue.sourceHandle : undefined,
            targetHandle: typeof rawEdgeValue.targetHandle === 'string' ? rawEdgeValue.targetHandle : undefined,
          } satisfies ManualEdgeOverride]]
        }),
      ) as Record<string, ManualEdgeOverride>

      return Object.keys(nextProjectionEntries).length ? [[projectionId, nextProjectionEntries]] : []
    }),
  ) as ManualEdgeOverrides
}

export const useCanvasStore = create<CanvasState>()(
  persist(
    (set) => ({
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
      manualEdgeOverrides: {},
      optimisticExecutionNodeIds: {},
      syncFromExecutionState: (input) =>
        set((state) => {
          const projections = buildExecutionProjections(input)
          const topologyChanged = hasTopologyChanges(projections, state.projections)
          const nodeLayouts = pruneProjectionNodeMap(state.nodeLayouts, projections)
          const nodePositionOverrides = pruneProjectionNodeMap(state.nodePositionOverrides, projections)
          const nodeSizeOverrides = pruneProjectionNodeMap(state.nodeSizeOverrides, projections)
          const manualEdgeOverrides = pruneManualEdgeOverrides(state.manualEdgeOverrides, projections, state.projections)
          const optimisticExecutionNodeIds = pruneOptimisticExecutions(state.optimisticExecutionNodeIds, projections)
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
          const nextState: Partial<CanvasState> = {
            projections,
            orderedProjectionIds: topologyChanged ? orderedProjectionIds : state.orderedProjectionIds,
            selectedProjectionId,
            selectedNode,
            nodeLayouts,
            nodePositionOverrides,
            nodeSizeOverrides,
            manualEdgeOverrides,
            optimisticExecutionNodeIds,
            layoutJobs,
            layoutRequestVersion: topologyChanged ? state.layoutRequestVersion + 1 : state.layoutRequestVersion,
            layoutStatus: topologyChanged ? 'pending' : state.layoutStatus,
          }

          if (!topologyChanged && state.layoutStatus !== 'idle') {
            const { nodes, edges } = buildFlowGraph(
              projections,
              buildCurrentLayoutResults(projections, nodeLayouts, state.viewportNodes),
              nodeSizeOverrides,
              manualEdgeOverrides,
              optimisticExecutionNodeIds,
            )
            nextState.viewportNodes = nodes
            nextState.viewportEdges = edges
          }

          return nextState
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
          if (
            !changes.length ||
            !hasMeaningfulViewportNodeChange(
              changes,
              state.viewportNodes,
              state.nodePositionOverrides,
              state.nodeSizeOverrides,
            )
          ) {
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
      connectViewportNodes: (connection) => {
        let result: ConnectViewportResult = {
          accepted: false,
          reason: 'Connection was ignored.',
        }

        set((state) => {
          if (!connection.source || !connection.target || connection.source === connection.target) {
            result = { accepted: false, reason: 'Connections require two distinct nodes.' }
            return state
          }

          const sourceNode = state.viewportNodes.find((node) => node.id === connection.source)
          const targetNode = state.viewportNodes.find((node) => node.id === connection.target)
          if (!sourceNode || !targetNode) {
            result = { accepted: false, reason: 'Connection endpoint was not found.' }
            return state
          }

          const projectionId = String(sourceNode.data?.executionId ?? '')
          const targetProjectionId = String(targetNode.data?.executionId ?? '')
          if (!projectionId || projectionId !== targetProjectionId) {
            result = { accepted: false, reason: 'Connections must stay within a single execution graph.' }
            return state
          }

          const projection = state.projections[projectionId]
          if (!projection || projection.family !== 'pipeline') {
            result = { accepted: false, reason: 'Only executable pipeline projections accept manual wiring.' }
            return state
          }

          const sourceNodeId = String(sourceNode.data?.nodeId ?? '')
          const targetNodeId = String(targetNode.data?.nodeId ?? '')
          const sourceProjectionNode = projection.nodes.find((node) => node.id === sourceNodeId)
          const targetProjectionNode = projection.nodes.find((node) => node.id === targetNodeId)
          if (!sourceProjectionNode || !targetProjectionNode) {
            result = { accepted: false, reason: 'Projection nodes could not be resolved.' }
            return state
          }

          if (sourceProjectionNode.role === 'trigger' || targetProjectionNode.role === 'trigger') {
            result = { accepted: false, reason: 'Trigger nodes remain non-connectable UI anchors.' }
            return state
          }

          const sourceHandle = normalizeConnectionHandle(connection.sourceHandle, sourceNode, 'output')
          const targetHandle = normalizeConnectionHandle(connection.targetHandle, targetNode, 'input')
          const candidateViewportEdges = addEdge(
            {
              source: connection.source,
              target: connection.target,
              sourceHandle: sourceHandle ?? null,
              targetHandle: targetHandle ?? null,
            },
            state.viewportEdges,
          )
          if (candidateViewportEdges.length === state.viewportEdges.length) {
            result = { accepted: false, reason: 'That connection already exists.' }
            return state
          }

          const edgeId = `${sourceNodeId}:${sourceHandle ?? ''}->${targetNodeId}:${targetHandle ?? ''}`
          const nextManualEdgeOverrides = {
            ...state.manualEdgeOverrides,
            [projectionId]: {
              ...(state.manualEdgeOverrides[projectionId] ?? {}),
              [edgeId]: {
                id: edgeId,
                source: sourceNodeId,
                target: targetNodeId,
                sourceHandle,
                targetHandle,
              },
            },
          }
          const nextGraph = buildFlowGraph(
            state.projections,
            buildCurrentLayoutResults(state.projections, state.nodeLayouts, state.viewportNodes),
            state.nodeSizeOverrides,
            nextManualEdgeOverrides,
            state.optimisticExecutionNodeIds,
          )
          result = { accepted: true, reason: '' }
          return {
            manualEdgeOverrides: nextManualEdgeOverrides,
            viewportNodes: nextGraph.nodes,
            viewportEdges: nextGraph.edges,
          }
        })

        return result
      },
      startOptimisticExecution: (projectionId, nodeIds) =>
        set((state) => {
          const nextOptimisticExecutionNodeIds = {
            ...state.optimisticExecutionNodeIds,
            [projectionId]: [...new Set(nodeIds.filter(Boolean))],
          }
          const nextGraph = buildFlowGraph(
            state.projections,
            buildCurrentLayoutResults(state.projections, state.nodeLayouts, state.viewportNodes),
            state.nodeSizeOverrides,
            state.manualEdgeOverrides,
            nextOptimisticExecutionNodeIds,
          )
          return {
            optimisticExecutionNodeIds: nextOptimisticExecutionNodeIds,
            viewportNodes: nextGraph.nodes,
            viewportEdges: nextGraph.edges,
          }
        }),
      clearOptimisticExecution: (projectionId) =>
        set((state) => {
          if (!state.optimisticExecutionNodeIds[projectionId]) {
            return state
          }
          const nextOptimisticExecutionNodeIds = { ...state.optimisticExecutionNodeIds }
          delete nextOptimisticExecutionNodeIds[projectionId]
          const nextGraph = buildFlowGraph(
            state.projections,
            buildCurrentLayoutResults(state.projections, state.nodeLayouts, state.viewportNodes),
            state.nodeSizeOverrides,
            state.manualEdgeOverrides,
            nextOptimisticExecutionNodeIds,
          )
          return {
            optimisticExecutionNodeIds: nextOptimisticExecutionNodeIds,
            viewportNodes: nextGraph.nodes,
            viewportEdges: nextGraph.edges,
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
          const { nodes, edges } = buildFlowGraph(
            state.projections,
            effectiveResults,
            state.nodeSizeOverrides,
            state.manualEdgeOverrides,
            state.optimisticExecutionNodeIds,
          )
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
          const { nodes, edges } = buildFlowGraph(
            state.projections,
            effectiveResults,
            state.nodeSizeOverrides,
            state.manualEdgeOverrides,
            state.optimisticExecutionNodeIds,
          )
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
    }),
    {
      name: 'matrix-canvas-layout',
      partialize: (state): PersistedCanvasLayoutState => ({
        nodeLayouts: state.nodeLayouts,
        nodePositionOverrides: state.nodePositionOverrides,
        nodeSizeOverrides: state.nodeSizeOverrides,
        manualEdgeOverrides: state.manualEdgeOverrides,
      }),
      merge: (persistedState, currentState) => {
        const incoming = persistedState as Partial<PersistedCanvasLayoutState> | undefined
        return {
          ...currentState,
          nodeLayouts: sanitizePositionMap(incoming?.nodeLayouts),
          nodePositionOverrides: sanitizePositionMap(incoming?.nodePositionOverrides),
          nodeSizeOverrides: sanitizeSizeMap(incoming?.nodeSizeOverrides),
          manualEdgeOverrides: sanitizeManualEdgeOverrideMap(incoming?.manualEdgeOverrides),
        }
      },
    },
  ),
)

export function selectActiveProjection(state: CanvasState): ExecutionProjection | undefined {
  return state.selectedProjectionId ? state.projections[state.selectedProjectionId] : undefined
}
