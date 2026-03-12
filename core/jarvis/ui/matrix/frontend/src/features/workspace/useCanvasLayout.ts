import { startTransition, useEffect, useRef } from 'react'

import type { LaneKey, LayoutJob, LayoutResult } from '../../types/bridge'
import { useCanvasStore } from '../../store/matrixStore'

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

export function useCanvasLayout(): void {
  const layoutJobs = useCanvasStore((state) => state.layoutJobs)
  const layoutRequestVersion = useCanvasStore((state) => state.layoutRequestVersion)
  const laneOrder = useCanvasStore((state) => state.laneOrder)
  const workerRef = useRef<Worker | null>(null)
  const lastRequestIdRef = useRef(0)

  useEffect(() => {
    let disposed = false

    try {
      workerRef.current = new Worker(new URL('./elk.worker.ts', import.meta.url), { type: 'module' })
    } catch (_error) {
      workerRef.current = null
      useCanvasStore.getState().markLayoutDegraded()
      useCanvasStore.getState().applyFallbackLayout()
      return () => {
        disposed = true
      }
    }

    workerRef.current.addEventListener('message', (event: MessageEvent<LayoutWorkerResponse>) => {
      if (disposed) {
        return
      }
      const response = event.data
      if (response.requestId !== lastRequestIdRef.current) {
        return
      }
      if (response.type === 'layout.error') {
        useCanvasStore.getState().markLayoutDegraded()
        startTransition(() => {
          useCanvasStore.getState().applyFallbackLayout()
        })
        return
      }
      startTransition(() => {
        useCanvasStore.getState().applyLayoutResults(response.results, 'elk')
      })
    })

    workerRef.current.addEventListener('error', () => {
      if (disposed) {
        return
      }
      useCanvasStore.getState().markLayoutDegraded()
      startTransition(() => {
        useCanvasStore.getState().applyFallbackLayout()
      })
    })

    return () => {
      disposed = true
      workerRef.current?.terminate()
      workerRef.current = null
    }
  }, [])

  useEffect(() => {
    if (!layoutJobs.length) {
      return
    }

    const requestId = layoutRequestVersion
    lastRequestIdRef.current = requestId
    useCanvasStore.getState().markLayoutPending()

    if (workerRef.current === null) {
      startTransition(() => {
        useCanvasStore.getState().applyFallbackLayout()
      })
      return
    }

    const payload: LayoutWorkerRequest = {
      type: 'layout.batch',
      requestId,
      jobs: layoutJobs,
      laneOrder,
    }
    workerRef.current.postMessage(payload)
  }, [laneOrder, layoutJobs, layoutRequestVersion])
}
