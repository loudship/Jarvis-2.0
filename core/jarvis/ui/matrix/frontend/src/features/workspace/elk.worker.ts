import ELK from 'elkjs/lib/elk.bundled.js'

import type { LaneKey, LayoutJob, LayoutResult } from '../../types/bridge'

type LayoutWorkerRequest = {
  type: 'layout.batch'
  requestId: number
  jobs: LayoutJob[]
  laneOrder: LaneKey[]
}

type LayoutWorkerResponse =
  | {
      type: 'layout.result'
      requestId: number
      results: LayoutResult[]
    }
  | {
      type: 'layout.error'
      requestId: number
      error: string
    }

const elk = new ELK()
const LANE_VERTICAL_GAP = 240
const CLUSTER_HORIZONTAL_GAP = 180

async function layoutExecution(job: LayoutJob): Promise<LayoutResult> {
  const graph = await elk.layout({
    id: job.projectionId,
    layoutOptions: {
      'elk.algorithm': 'layered',
      'elk.direction': 'RIGHT',
      'elk.spacing.nodeNode': '84',
      'elk.layered.spacing.nodeNodeBetweenLayers': '160',
      'elk.padding': '[top=32,left=32,bottom=32,right=32]',
    },
    children: job.nodes.map((node) => ({
      id: node.id,
      width: node.width,
      height: node.height,
    })),
    edges: job.edges.map((edge) => ({
      id: edge.id,
      sources: [edge.source],
      targets: [edge.target],
    })),
  })

  const positions = Object.fromEntries(
    (graph.children ?? []).map((child) => [
      child.id,
      {
        x: Number(child.x ?? 0),
        y: Number(child.y ?? 0),
      },
    ]),
  )

  return {
    projectionId: job.projectionId,
    executionId: job.executionId,
    topologyRevision: job.topologyRevision,
    laneKey: job.laneKey,
    positions,
    bounds: {
      x: 0,
      y: 0,
      width: Number((graph as { width?: number }).width ?? 320),
      height: Number((graph as { height?: number }).height ?? 240),
    },
  }
}

function stackLaneLayouts(results: LayoutResult[], jobs: LayoutJob[], laneOrder: LaneKey[]): LayoutResult[] {
  const jobByProjectionId = new Map(jobs.map((job) => [job.projectionId, job]))
  const grouped = new Map<LaneKey, LayoutResult[]>()
  for (const result of results) {
    const bucket = grouped.get(result.laneKey) ?? []
    bucket.push(result)
    grouped.set(result.laneKey, bucket)
  }

  let laneY = 120
  const positioned: LayoutResult[] = []

  for (const laneKey of laneOrder) {
    const laneResults = (grouped.get(laneKey) ?? []).sort((left, right) => {
      const leftJob = jobByProjectionId.get(left.projectionId)
      const rightJob = jobByProjectionId.get(right.projectionId)
      return Number(rightJob?.updatedAt ?? 0) - Number(leftJob?.updatedAt ?? 0)
    })
    if (!laneResults.length) {
      continue
    }

    let clusterX = 120
    let laneHeight = 0

    for (const result of laneResults) {
      const offsetPositions = Object.fromEntries(
        Object.entries(result.positions).map(([nodeId, position]) => [
          nodeId,
          {
            x: position.x + clusterX,
            y: position.y + laneY,
          },
        ]),
      )
      positioned.push({
        ...result,
        positions: offsetPositions,
        bounds: {
          x: clusterX,
          y: laneY,
          width: result.bounds.width,
          height: result.bounds.height,
        },
      })
      clusterX += result.bounds.width + CLUSTER_HORIZONTAL_GAP
      laneHeight = Math.max(laneHeight, result.bounds.height)
    }

    laneY += laneHeight + LANE_VERTICAL_GAP
  }

  return positioned
}

self.onmessage = async (message: MessageEvent<LayoutWorkerRequest>) => {
  const payload = message.data
  if (payload.type !== 'layout.batch') {
    return
  }

  try {
    const baseLayouts = await Promise.all(payload.jobs.map((job) => layoutExecution(job)))
    const results = stackLaneLayouts(baseLayouts, payload.jobs, payload.laneOrder)
    const response: LayoutWorkerResponse = {
      type: 'layout.result',
      requestId: payload.requestId,
      results,
    }
    self.postMessage(response)
  } catch (error) {
    const response: LayoutWorkerResponse = {
      type: 'layout.error',
      requestId: payload.requestId,
      error: error instanceof Error ? error.message : 'Unknown ELK worker fault.',
    }
    self.postMessage(response)
  }
}
