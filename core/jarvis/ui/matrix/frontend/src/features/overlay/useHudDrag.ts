import { useEffect, useRef, useState, type PointerEvent as ReactPointerEvent, type RefObject } from 'react'

import { useHudStore, type HudPanelId } from '../../store/matrixStore'
import { clampHudPosition, readElementSize, readWorkspaceSize } from './hudGeometry'

type UseHudDragOptions = {
  enabled?: boolean
  panelId: HudPanelId
  workspaceRef: RefObject<HTMLDivElement | null>
  windowRef: RefObject<HTMLElement | null>
}

type DragSnapshot = {
  pointerId: number
  originX: number
  originY: number
  startX: number
  startY: number
}

export function useHudDrag({ enabled = true, panelId, workspaceRef, windowRef }: UseHudDragOptions) {
  const panel = useHudStore((state) => state.panels[panelId])
  const bringToFront = useHudStore((state) => state.bringToFront)
  const setPosition = useHudStore((state) => state.setPosition)
  const [isDragging, setIsDragging] = useState(false)
  const dragSnapshotRef = useRef<DragSnapshot | null>(null)

  const onPointerDown = (event: ReactPointerEvent<HTMLElement>) => {
    if (!enabled) {
      return
    }

    if (event.button !== 0) {
      return
    }

    const target = event.target as HTMLElement
    if (target.closest('[data-no-drag="true"], button, input, textarea, select, a')) {
      return
    }

    if (!workspaceRef.current) {
      return
    }

    event.preventDefault()
    bringToFront(panelId)
    event.currentTarget.setPointerCapture?.(event.pointerId)
    dragSnapshotRef.current = {
      pointerId: event.pointerId,
      originX: event.clientX,
      originY: event.clientY,
      startX: panel.x,
      startY: panel.y,
    }
    setIsDragging(true)
  }

  useEffect(() => {
    if (!enabled || !isDragging) {
      return
    }

    const handlePointerMove = (event: PointerEvent) => {
      const dragSnapshot = dragSnapshotRef.current
      if (!dragSnapshot || dragSnapshot.pointerId !== event.pointerId) {
        return
      }

      const workspaceSize = readWorkspaceSize(workspaceRef.current)
      const windowSize = readElementSize(windowRef.current)
      const nextPosition = clampHudPosition(
        {
          x: dragSnapshot.startX + (event.clientX - dragSnapshot.originX),
          y: dragSnapshot.startY + (event.clientY - dragSnapshot.originY),
        },
        windowSize,
        workspaceSize,
      )
      setPosition(panelId, nextPosition)
    }

    const stopDragging = (event: PointerEvent) => {
      if (dragSnapshotRef.current && dragSnapshotRef.current.pointerId !== event.pointerId) {
        return
      }

      dragSnapshotRef.current = null
      setIsDragging(false)
    }

    window.addEventListener('pointermove', handlePointerMove)
    window.addEventListener('pointerup', stopDragging)
    window.addEventListener('pointercancel', stopDragging)

    return () => {
      window.removeEventListener('pointermove', handlePointerMove)
      window.removeEventListener('pointerup', stopDragging)
      window.removeEventListener('pointercancel', stopDragging)
    }
  }, [enabled, isDragging, panelId, setPosition, windowRef, workspaceRef])

  useEffect(() => {
    if (enabled || !isDragging) {
      return
    }

    dragSnapshotRef.current = null
    setIsDragging(false)
  }, [enabled, isDragging])

  return {
    isDragging,
    headerProps: {
      onPointerDown,
    },
  }
}
