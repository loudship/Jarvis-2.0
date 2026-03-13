import { applyNodeChanges, type Connection, type NodeChange } from '@xyflow/react'
import { produce } from 'immer'
import { create } from 'zustand'
import { persist } from 'zustand/middleware'

import { buildFallbackLayout, buildFlowGraph, defaultLaneOrder } from '../features/workspace/buildFlowGraph'
import { DEFAULT_SOURCE_HANDLE_IDS, DEFAULT_TARGET_HANDLE_IDS } from '../features/workspace/connectionAnchors'
import {
  arePortTypesCompatible,
  buildEditableBlueprintState,
  buildEdgeId,
  buildViewportNodeId,
  cloneBlueprint,
  cloneNodeDraft,
  computeBlueprintDelta,
  createNodeFromTemplate,
  isBlueprintDirty,
  resolvePortType,
  topologicalOrderForBlueprint,
  type EditableBlueprintState,
  type ManualEdgeOverride,
} from '../features/workspace/editableBlueprint'
import { buildExecutionProjections, buildLayoutJobs } from '../features/workspace/executionProjection'
import type { ExecutionStoreState } from './executionStore'
import type {
  BlueprintDeltaManifest,
  ExecutionProjection,
  LaneKey,
  LayoutJob,
  LayoutResult,
  NodeTemplateManifest,
  PipelineBlueprint,
  PipelineBlueprintEdge,
  PipelineBlueprintNode,
} from '../types/bridge'

type LayoutMode = 'elk' | 'fallback'
type LayoutStatus = 'idle' | 'pending' | 'ready' | 'degraded'
export type SelectedCanvasNode = { executionId: string; nodeId: string }
type NodePositionOverride = { x: number; y: number }
type NodeSizeOverride = { width: number; height: number }
type NodePositionOverrides = Record<string, Record<string, NodePositionOverride>>
type NodeSizeOverrides = Record<string, Record<string, NodeSizeOverride>>
type ManualEdgeOverrides = Record<string, Record<string, ManualEdgeOverride>>
type OptimisticExecutionNodeIds = Record<string, string[]>
type ViewportNode = ReturnType<typeof buildFlowGraph>['nodes'][number]
type ViewportNodeChange = NodeChange<ViewportNode>
type EditableBlueprints = Record<string, EditableBlueprintState>
type MaterializingNodes = Record<string, Record<string, true>>
type ConnectionPreview = {
  executionId: string
  nodeId: string
  handleId: string
  portType: string
}
type ConnectViewportResult = {
  accepted: boolean
  reason: string
}
type PersistedCanvasLayoutState = Pick<
  CanvasState,
  'nodeLayouts' | 'nodePositionOverrides' | 'nodeSizeOverrides' | 'manualEdgeOverrides'
>
type ValidatedConnection = {
  projectionId: string
  sourceNodeId: string
  targetNodeId: string
  sourceHandle?: string
  targetHandle?: string
  portType: string
  edgeId: string
}

type CanvasState = {
  projections: Record<string, ExecutionProjection>
  orderedProjectionIds: string[]
  selectedProjectionId: string
  selectedNode: SelectedCanvasNode | null
  renamingNode: SelectedCanvasNode | null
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
  editableBlueprints: EditableBlueprints
  materializingNodes: MaterializingNodes
  nodeTemplates: Record<string, NodeTemplateManifest>
  optimisticExecutionNodeIds: OptimisticExecutionNodeIds
  activeConnection: ConnectionPreview | null
  syncFromExecutionState: (input: ExecutionStoreState) => void
  selectProjection: (projectionId: string) => void
  selectNode: (executionId: string, nodeId: string) => void
  clearSelectedNode: () => void
  applyViewportNodeChanges: (changes: ViewportNodeChange[]) => void
  validateConnection: (connection: Connection) => boolean
  connectViewportNodes: (connection: Connection) => ConnectViewportResult
  spawnNodeFromTemplate: (projectionId: string, template: NodeTemplateManifest, position: { x: number; y: number }) => void
  cloneNode: (executionId: string, nodeId: string) => void
  deleteNode: (executionId: string, nodeId: string) => void
  toggleNodeBypass: (executionId: string, nodeId: string) => void
  beginNodeRename: (executionId: string, nodeId: string) => void
  renameNode: (executionId: string, nodeId: string, title: string) => void
  cancelNodeRename: () => void
  beginConnectionPreview: (preview: ConnectionPreview) => void
  clearConnectionPreview: () => void
  computeSelectedBlueprintDelta: () => {
    graphId: string
    sourceExecutionId: string
    deltaManifest: BlueprintDeltaManifest
  } | null
  getSelectedDraftBlueprint: () => PipelineBlueprint | null
  isSelectedBlueprintDirty: () => boolean
  requestProjectionLayout: (projectionId: string) => void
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

function isPipelineProjectionEditable(projection: ExecutionProjection | undefined): boolean {
  return Boolean(projection && projection.family === 'pipeline')
}

function projectionNodeIds(
  projection: ExecutionProjection | undefined,
  editableBlueprints: EditableBlueprints,
): Set<string> {
  if (!projection) {
    return new Set()
  }
  const validNodeIds = new Set(projection.nodeIds)
  const editable = editableBlueprints[projection.projectionId]
  for (const node of editable?.draft.nodes ?? []) {
    validNodeIds.add(node.id)
  }
  return validNodeIds
}

function pruneProjectionNodeMap<T>(
  map: Record<string, Record<string, T>>,
  projections: Record<string, ExecutionProjection>,
  editableBlueprints: EditableBlueprints,
): Record<string, Record<string, T>> {
  return Object.fromEntries(
    Object.values(projections).flatMap((projection) => {
      const currentEntries = map[projection.projectionId] ?? {}
      const validNodeIds = projectionNodeIds(projection, editableBlueprints)
      const nextEntries = Object.fromEntries(
        Object.entries(currentEntries).filter(([nodeId]) => validNodeIds.has(nodeId)),
      ) as Record<string, T>
      return Object.keys(nextEntries).length ? [[projection.projectionId, nextEntries]] : []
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
  editableBlueprints: EditableBlueprints,
): LayoutResult[] {
  const viewportNodeLookup = new Map(viewportNodes.map((node) => [node.id, node.position]))

  return Object.values(projections).map((projection) => {
    const editable = editableBlueprints[projection.projectionId]
    const editableNodeLookup = new Map((editable?.draft.nodes ?? []).map((node) => [node.id, node]))
    const projectionNodes =
      projection.family === 'pipeline' && editable
        ? [
            ...projection.nodes.filter((node) => node.role === 'trigger'),
            ...(editable.draft.nodes ?? []).map((node, index) => ({
              id: node.id,
              title: String(node.title ?? node.id),
              templateId: String(node.template_id),
              ports: node.ports ?? [],
              role: 'task' as const,
              ordinal: index + 1,
            })),
          ]
        : projection.nodes

    const positions = Object.fromEntries(
      projectionNodes.map((node, index) => {
        const viewportNodeId = buildViewportNodeId(projection.projectionId, node.id)
        const editableNode = editableNodeLookup.get(node.id)
        return [
          node.id,
          nodeLayouts[projection.projectionId]?.[node.id] ??
            viewportNodeLookup.get(viewportNodeId) ??
            editableNode?.position ?? {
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

function mergeLayoutResults(
  projections: Record<string, ExecutionProjection>,
  nodeLayouts: Record<string, Record<string, { x: number; y: number }>>,
  viewportNodes: ViewportNode[],
  editableBlueprints: EditableBlueprints,
  incomingResults: LayoutResult[],
): LayoutResult[] {
  const currentResults = buildCurrentLayoutResults(projections, nodeLayouts, viewportNodes, editableBlueprints)
  const incomingByProjection = new Map(incomingResults.map((result) => [result.projectionId, result]))
  return currentResults.map((result) => {
    const incoming = incomingByProjection.get(result.projectionId)
    if (!incoming) {
      return result
    }
    return {
      ...result,
      ...incoming,
      positions: {
        ...result.positions,
        ...incoming.positions,
      },
    }
  })
}

function stringifyComparable(value: unknown): string {
  return JSON.stringify(value ?? null)
}

function buildEditableProjectionMap(
  projections: Record<string, ExecutionProjection>,
  executions: ExecutionStoreState['pipelineExecutions'],
  positionOverrides: NodePositionOverrides,
  sizeOverrides: NodeSizeOverrides,
  manualEdgeOverrides: ManualEdgeOverrides,
  previousEditableBlueprints: EditableBlueprints,
): EditableBlueprints {
  return Object.fromEntries(
    Object.values(projections).flatMap((projection) => {
      if (!isPipelineProjectionEditable(projection)) {
        return []
      }

      const execution = executions[projection.executionId]
      if (!execution) {
        return []
      }

      const incoming = buildEditableBlueprintState(
        execution,
        projection,
        positionOverrides[projection.projectionId] ?? {},
        sizeOverrides[projection.projectionId] ?? {},
        manualEdgeOverrides[projection.projectionId] ?? {},
      )
      const previous = previousEditableBlueprints[projection.projectionId]
      if (!previous || previous.graphId !== incoming.graphId) {
        return [[projection.projectionId, incoming]]
      }

      if (stringifyComparable(previous.draft) === stringifyComparable(incoming.committed)) {
        return [[projection.projectionId, incoming]]
      }

      if (previous.topologyRevision === incoming.topologyRevision && isBlueprintDirty(previous)) {
        return [
          [
            projection.projectionId,
            {
              ...previous,
              projectionId: projection.projectionId,
              executionId: execution.execution_id,
              graphId: incoming.graphId,
              topologyRevision: incoming.topologyRevision,
            },
          ],
        ]
      }

      return [[projection.projectionId, incoming]]
    }),
  )
}

function pruneManualEdgeOverrides(
  map: ManualEdgeOverrides,
  projections: Record<string, ExecutionProjection>,
  previousProjections: Record<string, ExecutionProjection>,
  editableBlueprints: EditableBlueprints,
): ManualEdgeOverrides {
  return Object.fromEntries(
    Object.values(projections).flatMap((projection) => {
      const editable = editableBlueprints[projection.projectionId]
      const previousProjection = previousProjections[projection.projectionId]
      if (!editable && (!previousProjection || previousProjection.topologyRevision !== projection.topologyRevision)) {
        return []
      }

      const currentEntries = map[projection.projectionId] ?? {}
      const validNodeIds = editable ? new Set((editable.draft.nodes ?? []).map((node) => node.id)) : new Set(projection.nodeIds)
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
    | 'editableBlueprints'
    | 'selectedProjectionId'
    | 'materializingNodes'
  >,
) {
  const currentResults = buildCurrentLayoutResults(
    state.projections,
    state.nodeLayouts,
    state.viewportNodes,
    state.editableBlueprints,
  )
  return buildFlowGraph(
    state.projections,
    currentResults,
    state.nodeSizeOverrides,
    state.manualEdgeOverrides,
    state.optimisticExecutionNodeIds,
    state.editableBlueprints,
    state.selectedProjectionId,
    state.materializingNodes,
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
  selectedProjectionId: string,
): boolean {
  const nodeLookup = new Map(viewportNodes.map((node) => [node.id, node]))

  return changes.some((change) => {
    if (!('id' in change)) {
      return false
    }

    const node = nodeLookup.get(change.id)
    const executionId = String(node?.data?.executionId ?? '')
    const nodeId = String(node?.data?.nodeId ?? '')
    if (!executionId || !nodeId || executionId !== selectedProjectionId) {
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

          return [[
            edgeId,
            {
              id,
              source,
              target,
              sourceHandle: typeof rawEdgeValue.sourceHandle === 'string' ? rawEdgeValue.sourceHandle : undefined,
              targetHandle: typeof rawEdgeValue.targetHandle === 'string' ? rawEdgeValue.targetHandle : undefined,
            } satisfies ManualEdgeOverride,
          ]]
        }),
      ) as Record<string, ManualEdgeOverride>

      return Object.keys(nextProjectionEntries).length ? [[projectionId, nextProjectionEntries]] : []
    }),
  ) as ManualEdgeOverrides
}

function createNodeId(prefix: string): string {
  return globalThis.crypto?.randomUUID?.() ?? `${prefix}-${Date.now()}-${Math.random().toString(16).slice(2, 10)}`
}

function ensureProjectionShadow<T>(
  map: Record<string, Record<string, T>>,
  projectionId: string,
): Record<string, T> {
  return map[projectionId] ?? {}
}

function findDraftNode(editable: EditableBlueprintState | undefined, nodeId: string): PipelineBlueprintNode | undefined {
  return (editable?.draft.nodes ?? []).find((node) => node.id === nodeId)
}

function selectedEditableBlueprint(state: Pick<CanvasState, 'selectedProjectionId' | 'editableBlueprints'>): EditableBlueprintState | undefined {
  return state.selectedProjectionId ? state.editableBlueprints[state.selectedProjectionId] : undefined
}

function reflowDraftTopology(
  editable: EditableBlueprintState,
  nodeTemplates: Record<string, NodeTemplateManifest>,
): void {
  const blueprint = cloneBlueprint(editable.draft)
  editable.draft.topological_order = topologicalOrderForBlueprint(blueprint, nodeTemplates)
}

function resolveConnectionCandidate(state: CanvasState, connection: Connection): {
  accepted: boolean
  reason: string
  candidate?: ValidatedConnection
} {
  if (!connection.source || !connection.target || connection.source === connection.target) {
    return { accepted: false, reason: 'Connections require two distinct nodes.' }
  }

  const sourceNode = state.viewportNodes.find((node) => node.id === connection.source)
  const targetNode = state.viewportNodes.find((node) => node.id === connection.target)
  if (!sourceNode || !targetNode) {
    return { accepted: false, reason: 'Connection endpoint was not found.' }
  }

  const projectionId = String(sourceNode.data?.executionId ?? '')
  const targetProjectionId = String(targetNode.data?.executionId ?? '')
  if (!projectionId || projectionId !== targetProjectionId) {
    return { accepted: false, reason: 'Connections must stay within a single execution graph.' }
  }

  if (projectionId !== state.selectedProjectionId) {
    return { accepted: false, reason: 'Only the selected pipeline view can be rewired.' }
  }

  const projection = state.projections[projectionId]
  if (!isPipelineProjectionEditable(projection)) {
    return { accepted: false, reason: 'Only executable pipeline projections accept manual wiring.' }
  }

  const sourceNodeId = String(sourceNode.data?.nodeId ?? '')
  const targetNodeId = String(targetNode.data?.nodeId ?? '')
  if (!sourceNodeId || !targetNodeId || sourceNodeId === targetNodeId) {
    return { accepted: false, reason: 'Connections require two distinct workflow nodes.' }
  }

  const sourceProjectionNode = projection.nodes.find((node) => node.id === sourceNodeId)
  const targetProjectionNode = projection.nodes.find((node) => node.id === targetNodeId)
  if (sourceProjectionNode?.role === 'trigger' || targetProjectionNode?.role === 'trigger') {
    return { accepted: false, reason: 'Trigger nodes remain non-connectable UI anchors.' }
  }

  const editable = state.editableBlueprints[projectionId]
  if (!editable) {
    return { accepted: false, reason: 'Blueprint draft state is unavailable for this projection.' }
  }

  const sourceHandle = normalizeConnectionHandle(connection.sourceHandle, sourceNode, 'output')
  const targetHandle = normalizeConnectionHandle(connection.targetHandle, targetNode, 'input')
  const draftSourceNode = findDraftNode(editable, sourceNodeId)
  const draftTargetNode = findDraftNode(editable, targetNodeId)
  if (!draftSourceNode || !draftTargetNode) {
    return { accepted: false, reason: 'Projection nodes could not be resolved.' }
  }

  const sourcePortType = resolvePortType(draftSourceNode, sourceHandle, undefined, undefined)
  const targetPortType = resolvePortType(undefined, undefined, draftTargetNode, targetHandle)
  if (!arePortTypesCompatible(sourcePortType, targetPortType)) {
    return { accepted: false, reason: 'Port types are incompatible.' }
  }

  const edgeId = buildEdgeId(sourceNodeId, sourceHandle, targetNodeId, targetHandle)
  if ((editable.draft.edges ?? []).some((edge) => edge.id === edgeId)) {
    return { accepted: false, reason: 'That connection already exists.' }
  }

  const candidateBlueprint = cloneBlueprint(editable.draft)
  const candidateEdge: PipelineBlueprintEdge = {
    id: edgeId,
    source_node_id: sourceNodeId,
    source_port_id: String(sourceHandle ?? ''),
    target_node_id: targetNodeId,
    target_port_id: String(targetHandle ?? ''),
    port_type: sourcePortType || targetPortType || 'any',
  }
  candidateBlueprint.edges = [...(candidateBlueprint.edges ?? []), candidateEdge]

  try {
    candidateBlueprint.topological_order = topologicalOrderForBlueprint(candidateBlueprint, state.nodeTemplates)
  } catch (error) {
    return {
      accepted: false,
      reason: error instanceof Error ? error.message : 'Manual wiring created a cycle in the execution graph.',
    }
  }

  return {
    accepted: true,
    reason: '',
    candidate: {
      projectionId,
      sourceNodeId,
      targetNodeId,
      sourceHandle,
      targetHandle,
      portType: candidateEdge.port_type || 'any',
      edgeId,
    },
  }
}

export const useCanvasStore = create<CanvasState>()(
  persist(
    (set, get) => ({
      projections: {},
      orderedProjectionIds: [],
      selectedProjectionId: '',
      selectedNode: null,
      renamingNode: null,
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
      editableBlueprints: {},
      materializingNodes: {},
      nodeTemplates: {},
      optimisticExecutionNodeIds: {},
      activeConnection: null,
      syncFromExecutionState: (input) =>
        set((state) => {
          const projections = buildExecutionProjections(input)
          const topologyChanged = hasTopologyChanges(projections, state.projections)
          const preliminaryEditableBlueprints = buildEditableProjectionMap(
            projections,
            input.pipelineExecutions,
            state.nodePositionOverrides,
            state.nodeSizeOverrides,
            state.manualEdgeOverrides,
            state.editableBlueprints,
          )
          const nodeLayouts = pruneProjectionNodeMap(state.nodeLayouts, projections, preliminaryEditableBlueprints)
          const nodePositionOverrides = pruneProjectionNodeMap(
            state.nodePositionOverrides,
            projections,
            preliminaryEditableBlueprints,
          )
          const nodeSizeOverrides = pruneProjectionNodeMap(
            state.nodeSizeOverrides,
            projections,
            preliminaryEditableBlueprints,
          )
          const manualEdgeOverrides = pruneManualEdgeOverrides(
            state.manualEdgeOverrides,
            projections,
            state.projections,
            preliminaryEditableBlueprints,
          )
          const editableBlueprints = buildEditableProjectionMap(
            projections,
            input.pipelineExecutions,
            nodePositionOverrides,
            nodeSizeOverrides,
            manualEdgeOverrides,
            state.editableBlueprints,
          )
          const materializingNodes = pruneProjectionNodeMap(state.materializingNodes, projections, editableBlueprints)
          const optimisticExecutionNodeIds = pruneOptimisticExecutions(state.optimisticExecutionNodeIds, projections)
          const orderedProjectionIds = stableProjectionOrder(projections, state.laneOrder)
          const selectedProjectionId = chooseSelection(orderedProjectionIds, projections, state.selectedProjectionId)
          const selectedNode =
            state.selectedNode &&
            projectionNodeIds(projections[state.selectedNode.executionId], editableBlueprints).has(state.selectedNode.nodeId)
              ? state.selectedNode
              : null
          const renamingNode =
            state.renamingNode &&
            projectionNodeIds(projections[state.renamingNode.executionId], editableBlueprints).has(state.renamingNode.nodeId)
              ? state.renamingNode
              : null
          const layoutJobs = topologyChanged
            ? buildLayoutJobs(projections, nodeLayouts, nodeSizeOverrides, editableBlueprints)
            : state.layoutJobs
          const nextState: Partial<CanvasState> = {
            projections,
            orderedProjectionIds,
            selectedProjectionId,
            selectedNode,
            renamingNode,
            nodeLayouts,
            nodePositionOverrides,
            nodeSizeOverrides,
            manualEdgeOverrides,
            editableBlueprints,
            materializingNodes,
            nodeTemplates: input.nodeTemplates,
            optimisticExecutionNodeIds,
            layoutJobs,
            layoutRequestVersion: topologyChanged ? state.layoutRequestVersion + 1 : state.layoutRequestVersion,
            layoutStatus: topologyChanged ? 'pending' : state.layoutStatus,
          }

          if (!topologyChanged && state.layoutStatus !== 'idle') {
            const { nodes, edges } = buildFlowGraph(
              projections,
              buildCurrentLayoutResults(projections, nodeLayouts, state.viewportNodes, editableBlueprints),
              nodeSizeOverrides,
              manualEdgeOverrides,
              optimisticExecutionNodeIds,
              editableBlueprints,
              selectedProjectionId,
              materializingNodes,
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
          renamingNode: state.renamingNode?.executionId === selectedProjectionId ? state.renamingNode : null,
        })),
      selectNode: (executionId, nodeId) =>
        set({
          selectedProjectionId: executionId,
          selectedNode: { executionId, nodeId },
        }),
      clearSelectedNode: () => set({ selectedNode: null, renamingNode: null }),
      applyViewportNodeChanges: (changes) =>
        set((state) => {
          if (
            !changes.length ||
            !hasMeaningfulViewportNodeChange(
              changes,
              state.viewportNodes,
              state.nodePositionOverrides,
              state.nodeSizeOverrides,
              state.selectedProjectionId,
            )
          ) {
            return state
          }

          return produce(state, (draft) => {
            const nextViewportNodes = applyNodeChanges<ViewportNode>(changes, draft.viewportNodes)
            draft.viewportNodes = nextViewportNodes
            const nextNodeLookup = new Map(nextViewportNodes.map((node) => [node.id, node]))

            for (const change of changes) {
              if (!('id' in change)) {
                continue
              }

              const node = nextNodeLookup.get(change.id)
              const projectionId = String(node?.data?.executionId ?? '')
              const nodeId = String(node?.data?.nodeId ?? '')
              if (!projectionId || !nodeId || projectionId !== draft.selectedProjectionId) {
                continue
              }

              const editable = draft.editableBlueprints[projectionId]
              const draftNode = (editable?.draft.nodes ?? []).find((item) => item.id === nodeId)

              if (change.type === 'position' && node?.position) {
                const position = {
                  x: Math.round(node.position.x),
                  y: Math.round(node.position.y),
                }
                draft.nodePositionOverrides[projectionId] = {
                  ...ensureProjectionShadow(draft.nodePositionOverrides, projectionId),
                  [nodeId]: position,
                }
                draft.nodeLayouts[projectionId] = {
                  ...ensureProjectionShadow(draft.nodeLayouts, projectionId),
                  [nodeId]: position,
                }
                if (draftNode) {
                  draftNode.position = position
                }
              }

              if (change.type === 'dimensions' && change.dimensions) {
                const width = Math.round(change.dimensions.width)
                const height = Math.round(change.dimensions.height)
                if (width > 0 && height > 0) {
                  draft.nodeSizeOverrides[projectionId] = {
                    ...ensureProjectionShadow(draft.nodeSizeOverrides, projectionId),
                    [nodeId]: { width, height },
                  }
                  if (draftNode) {
                    draftNode.size = { width, height }
                  }
                }
              }
            }
          })
        }),
      validateConnection: (connection) => resolveConnectionCandidate(get(), connection).accepted,
      connectViewportNodes: (connection) => {
        const validation = resolveConnectionCandidate(get(), connection)
        if (!validation.accepted || !validation.candidate) {
          return {
            accepted: false,
            reason: validation.reason || 'Connection was ignored.',
          }
        }

        set((state) => {
          const { projectionId, sourceNodeId, targetNodeId, sourceHandle, targetHandle, portType, edgeId } =
            validation.candidate!
          const editable = state.editableBlueprints[projectionId]
          if (!editable) {
            return state
          }

          const nextEditable: EditableBlueprintState = {
            ...editable,
            draft: cloneBlueprint(editable.draft),
          }
          nextEditable.draft.edges = [
            ...(nextEditable.draft.edges ?? []).filter((edge) => edge.id !== edgeId),
            {
              id: edgeId,
              source_node_id: sourceNodeId,
              source_port_id: String(sourceHandle ?? ''),
              target_node_id: targetNodeId,
              target_port_id: String(targetHandle ?? ''),
              port_type: portType,
            },
          ]
          reflowDraftTopology(nextEditable, state.nodeTemplates)

          const nextState: CanvasState = {
            ...state,
            editableBlueprints: {
              ...state.editableBlueprints,
              [projectionId]: nextEditable,
            },
            manualEdgeOverrides: {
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
            },
            activeConnection: null,
          }
          const nextGraph = rebuildViewportGraph(nextState)
          return {
            ...nextState,
            viewportNodes: nextGraph.nodes,
            viewportEdges: nextGraph.edges,
          }
        })

        return { accepted: true, reason: '' }
      },
      spawnNodeFromTemplate: (projectionId, template, position) =>
        set((state) => {
          if (projectionId !== state.selectedProjectionId) {
            return state
          }
          const projection = state.projections[projectionId]
          if (!isPipelineProjectionEditable(projection)) {
            return state
          }
          const editable = state.editableBlueprints[projectionId]
          if (!editable) {
            return state
          }

          const nodeId = createNodeId('node')
          const node = createNodeFromTemplate(template, nodeId, position)
          const nextEditable: EditableBlueprintState = {
            ...editable,
            draft: cloneBlueprint(editable.draft),
          }
          nextEditable.draft.nodes = [...(nextEditable.draft.nodes ?? []), node]
          reflowDraftTopology(nextEditable, state.nodeTemplates)
          const nextState: CanvasState = {
            ...state,
            editableBlueprints: {
              ...state.editableBlueprints,
              [projectionId]: nextEditable,
            },
            nodeLayouts: withProjectionEntry(state.nodeLayouts, projectionId, nodeId, {
              x: Math.round(position.x),
              y: Math.round(position.y),
            }),
            nodePositionOverrides: withProjectionEntry(state.nodePositionOverrides, projectionId, nodeId, {
              x: Math.round(position.x),
              y: Math.round(position.y),
            }),
            materializingNodes: {
              ...state.materializingNodes,
              [projectionId]: {
                ...(state.materializingNodes[projectionId] ?? {}),
                [nodeId]: true,
              },
            },
            selectedNode: { executionId: projectionId, nodeId },
          }
          const nextGraph = rebuildViewportGraph(nextState)
          return {
            ...nextState,
            viewportNodes: nextGraph.nodes,
            viewportEdges: nextGraph.edges,
          }
        }),
      cloneNode: (executionId, nodeId) =>
        set((state) => {
          if (executionId !== state.selectedProjectionId) {
            return state
          }
          const projection = state.projections[executionId]
          if (!isPipelineProjectionEditable(projection)) {
            return state
          }
          const editable = state.editableBlueprints[executionId]
          const sourceNode = findDraftNode(editable, nodeId)
          if (!editable || !sourceNode) {
            return state
          }

          const nextNodeId = createNodeId('node')
          const cloned = cloneNodeDraft(sourceNode, nextNodeId)
          const nextEditable: EditableBlueprintState = {
            ...editable,
            draft: cloneBlueprint(editable.draft),
          }
          nextEditable.draft.nodes = [...(nextEditable.draft.nodes ?? []), cloned]
          reflowDraftTopology(nextEditable, state.nodeTemplates)
          const nextState: CanvasState = {
            ...state,
            editableBlueprints: {
              ...state.editableBlueprints,
              [executionId]: nextEditable,
            },
            nodeLayouts: withProjectionEntry(state.nodeLayouts, executionId, nextNodeId, {
              x: Math.round(Number(cloned.position?.x ?? 0)),
              y: Math.round(Number(cloned.position?.y ?? 0)),
            }),
            nodePositionOverrides: withProjectionEntry(state.nodePositionOverrides, executionId, nextNodeId, {
              x: Math.round(Number(cloned.position?.x ?? 0)),
              y: Math.round(Number(cloned.position?.y ?? 0)),
            }),
            nodeSizeOverrides: cloned.size
              ? withProjectionEntry(state.nodeSizeOverrides, executionId, nextNodeId, {
                  width: Math.round(Number(cloned.size.width ?? 0)),
                  height: Math.round(Number(cloned.size.height ?? 0)),
                })
              : state.nodeSizeOverrides,
            materializingNodes: {
              ...state.materializingNodes,
              [executionId]: {
                ...(state.materializingNodes[executionId] ?? {}),
                [nextNodeId]: true,
              },
            },
            selectedNode: { executionId, nodeId: nextNodeId },
          }
          const nextGraph = rebuildViewportGraph(nextState)
          return {
            ...nextState,
            viewportNodes: nextGraph.nodes,
            viewportEdges: nextGraph.edges,
          }
        }),
      deleteNode: (executionId, nodeId) =>
        set((state) => {
          if (executionId !== state.selectedProjectionId) {
            return state
          }
          const editable = state.editableBlueprints[executionId]
          if (!(editable?.draft.nodes ?? []).some((node) => node.id === nodeId)) {
            return state
          }

          const nextEditable: EditableBlueprintState = {
            ...editable,
            draft: cloneBlueprint(editable.draft),
          }
          nextEditable.draft.nodes = (nextEditable.draft.nodes ?? []).filter((node) => node.id !== nodeId)
          nextEditable.draft.edges = (nextEditable.draft.edges ?? []).filter(
            (edge) => edge.source_node_id !== nodeId && edge.target_node_id !== nodeId,
          )
          reflowDraftTopology(nextEditable, state.nodeTemplates)

          const nextManualProjectionEdges = Object.fromEntries(
            Object.entries(state.manualEdgeOverrides[executionId] ?? {}).filter(
              ([, edge]) => edge.source !== nodeId && edge.target !== nodeId,
            ),
          ) as Record<string, ManualEdgeOverride>
          const nextManualEdgeOverrides = { ...state.manualEdgeOverrides }
          if (Object.keys(nextManualProjectionEdges).length) {
            nextManualEdgeOverrides[executionId] = nextManualProjectionEdges
          } else {
            delete nextManualEdgeOverrides[executionId]
          }

          const nextState: CanvasState = {
            ...state,
            editableBlueprints: {
              ...state.editableBlueprints,
              [executionId]: nextEditable,
            },
            nodeLayouts: Object.fromEntries(
              Object.entries(state.nodeLayouts).map(([projectionId, entries]) => [
                projectionId,
                projectionId === executionId
                  ? Object.fromEntries(Object.entries(entries ?? {}).filter(([entryNodeId]) => entryNodeId !== nodeId))
                  : entries,
              ]),
            ) as CanvasState['nodeLayouts'],
            nodePositionOverrides: Object.fromEntries(
              Object.entries(state.nodePositionOverrides).map(([projectionId, entries]) => [
                projectionId,
                projectionId === executionId
                  ? Object.fromEntries(Object.entries(entries ?? {}).filter(([entryNodeId]) => entryNodeId !== nodeId))
                  : entries,
              ]),
            ) as CanvasState['nodePositionOverrides'],
            nodeSizeOverrides: Object.fromEntries(
              Object.entries(state.nodeSizeOverrides).map(([projectionId, entries]) => [
                projectionId,
                projectionId === executionId
                  ? Object.fromEntries(Object.entries(entries ?? {}).filter(([entryNodeId]) => entryNodeId !== nodeId))
                  : entries,
              ]),
            ) as CanvasState['nodeSizeOverrides'],
            materializingNodes: Object.fromEntries(
              Object.entries(state.materializingNodes).map(([projectionId, entries]) => [
                projectionId,
                projectionId === executionId
                  ? Object.fromEntries(Object.entries(entries ?? {}).filter(([entryNodeId]) => entryNodeId !== nodeId))
                  : entries,
              ]),
            ) as CanvasState['materializingNodes'],
            manualEdgeOverrides: nextManualEdgeOverrides,
            selectedNode:
              state.selectedNode?.executionId === executionId && state.selectedNode.nodeId === nodeId
                ? null
                : state.selectedNode,
            renamingNode:
              state.renamingNode?.executionId === executionId && state.renamingNode.nodeId === nodeId
                ? null
                : state.renamingNode,
            activeConnection:
              state.activeConnection?.executionId === executionId && state.activeConnection.nodeId === nodeId
                ? null
                : state.activeConnection,
          }
          const nextGraph = rebuildViewportGraph(nextState)
          return {
            ...nextState,
            viewportNodes: nextGraph.nodes,
            viewportEdges: nextGraph.edges,
          }
        }),
      toggleNodeBypass: (executionId, nodeId) =>
        set((state) => {
          if (executionId !== state.selectedProjectionId) {
            return state
          }
          const editable = state.editableBlueprints[executionId]
          if (!(editable?.draft.nodes ?? []).some((node) => node.id === nodeId)) {
            return state
          }

          const nextEditable: EditableBlueprintState = {
            ...editable,
            draft: cloneBlueprint(editable.draft),
          }
          nextEditable.draft.nodes = (nextEditable.draft.nodes ?? []).map((node) =>
            node.id === nodeId
              ? {
                  ...node,
                  runtime: {
                    ...(node.runtime ?? {}),
                    bypassed: !Boolean(node.runtime?.bypassed),
                  },
                }
              : node,
          )
          const nextState: CanvasState = {
            ...state,
            editableBlueprints: {
              ...state.editableBlueprints,
              [executionId]: nextEditable,
            },
          }
          const nextGraph = rebuildViewportGraph(nextState)
          return {
            ...nextState,
            viewportNodes: nextGraph.nodes,
            viewportEdges: nextGraph.edges,
          }
        }),
      beginNodeRename: (executionId, nodeId) =>
        set((state) => {
          if (executionId !== state.selectedProjectionId) {
            return state
          }
          return {
            renamingNode: { executionId, nodeId },
            selectedNode: { executionId, nodeId },
          }
        }),
      renameNode: (executionId, nodeId, title) =>
        set((state) => {
          if (executionId !== state.selectedProjectionId) {
            return state
          }
          const editable = state.editableBlueprints[executionId]
          if (!(editable?.draft.nodes ?? []).some((node) => node.id === nodeId)) {
            return state
          }

          const nextTitle = title.trim()
          const nextEditable: EditableBlueprintState = {
            ...editable,
            draft: cloneBlueprint(editable.draft),
          }
          nextEditable.draft.nodes = (nextEditable.draft.nodes ?? []).map((node) =>
            node.id === nodeId
              ? {
                  ...node,
                  title: nextTitle || node.title || node.id,
                }
              : node,
          )
          const nextState: CanvasState = {
            ...state,
            editableBlueprints: {
              ...state.editableBlueprints,
              [executionId]: nextEditable,
            },
            renamingNode: null,
          }
          const nextGraph = rebuildViewportGraph(nextState)
          return {
            ...nextState,
            viewportNodes: nextGraph.nodes,
            viewportEdges: nextGraph.edges,
          }
        }),
      cancelNodeRename: () => set({ renamingNode: null }),
      beginConnectionPreview: (preview) =>
        set((state) =>
          preview.executionId !== state.selectedProjectionId
            ? state
            : {
                activeConnection: preview,
              },
        ),
      clearConnectionPreview: () => set({ activeConnection: null }),
      computeSelectedBlueprintDelta: () => {
        const editable = selectedEditableBlueprint(get())
        if (!editable) {
          return null
        }
        return {
          graphId: editable.graphId,
          sourceExecutionId: editable.executionId,
          deltaManifest: computeBlueprintDelta(editable),
        }
      },
      getSelectedDraftBlueprint: () => {
        const editable = selectedEditableBlueprint(get())
        return editable ? cloneBlueprint(editable.draft) : null
      },
      isSelectedBlueprintDirty: () => {
        const editable = selectedEditableBlueprint(get())
        return editable ? isBlueprintDirty(editable) : false
      },
      requestProjectionLayout: (projectionId) =>
        set((state) => {
          const projection = state.projections[projectionId]
          if (!projection) {
            return state
          }
          return {
            selectedProjectionId: projectionId,
            layoutJobs: buildLayoutJobs(
              {
                [projectionId]: projection,
              },
              state.nodeLayouts,
              state.nodeSizeOverrides,
              state.editableBlueprints,
            ),
            layoutRequestVersion: state.layoutRequestVersion + 1,
            layoutStatus: 'pending',
          }
        }),
      startOptimisticExecution: (projectionId, nodeIds) =>
        set((state) => {
          const nextOptimisticExecutionNodeIds = {
            ...state.optimisticExecutionNodeIds,
            [projectionId]: [...new Set(nodeIds.filter(Boolean))],
          }
          const nextGraph = buildFlowGraph(
            state.projections,
            buildCurrentLayoutResults(state.projections, state.nodeLayouts, state.viewportNodes, state.editableBlueprints),
            state.nodeSizeOverrides,
            state.manualEdgeOverrides,
            nextOptimisticExecutionNodeIds,
            state.editableBlueprints,
            state.selectedProjectionId,
            state.materializingNodes,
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
            buildCurrentLayoutResults(state.projections, state.nodeLayouts, state.viewportNodes, state.editableBlueprints),
            state.nodeSizeOverrides,
            state.manualEdgeOverrides,
            nextOptimisticExecutionNodeIds,
            state.editableBlueprints,
            state.selectedProjectionId,
            state.materializingNodes,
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
          const mergedResults = mergeLayoutResults(
            state.projections,
            state.nodeLayouts,
            state.viewportNodes,
            state.editableBlueprints,
            results,
          )
          const effectiveResults = resolveEffectiveLayoutPositions(mergedResults, state.nodePositionOverrides)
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
            state.editableBlueprints,
            state.selectedProjectionId,
            state.materializingNodes,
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
          const partialResults = buildFallbackLayout(state.layoutJobs, state.laneOrder)
          const mergedResults = mergeLayoutResults(
            state.projections,
            state.nodeLayouts,
            state.viewportNodes,
            state.editableBlueprints,
            partialResults,
          )
          const effectiveResults = resolveEffectiveLayoutPositions(mergedResults, state.nodePositionOverrides)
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
            state.editableBlueprints,
            state.selectedProjectionId,
            state.materializingNodes,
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
