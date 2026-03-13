import { useCallback, useEffect, useRef, useState, type PointerEvent as ReactPointerEvent, type ReactNode, type RefObject } from 'react'

import { useHudStore, type HudPanelId } from '../../store/matrixStore'
import { clampHudPosition, readElementSize, readWorkspaceSize } from './hudGeometry'
import { useHudDrag } from './useHudDrag'

type HudWindowProps = {
  panelId: HudPanelId
  workspaceRef: RefObject<HTMLDivElement | null>
  eyebrow: string
  title: string
  subtitle?: ReactNode
  headerActions?: ReactNode
  bodyClassName?: string
  children: ReactNode
}

function joinClasses(...classNames: Array<string | false | null | undefined>): string {
  return classNames.filter(Boolean).join(' ')
}

export function HudWindow({
  panelId,
  workspaceRef,
  eyebrow,
  title,
  subtitle,
  headerActions,
  bodyClassName,
  children,
}: HudWindowProps) {
  const isCompactMode = useHudStore((state) => state.isCompactMode)
  const panel = useHudStore((state) => state.panels[panelId])
  const bringToFront = useHudStore((state) => state.bringToFront)
  const setOpen = useHudStore((state) => state.setOpen)
  const setMinimized = useHudStore((state) => state.setMinimized)
  const setPosition = useHudStore((state) => state.setPosition)
  const setSize = useHudStore((state) => state.setSize)
  const windowRef = useRef<HTMLElement | null>(null)
  const panelSizeRef = useRef({ width: panel.width, height: panel.height })
  const draftSizeRef = useRef({ width: panel.width, height: panel.height })
  const resizeIdleTimeoutRef = useRef<number | null>(null)
  const isResizingRef = useRef(false)
  const [draftSize, setDraftSize] = useState({ width: panel.width, height: panel.height })
  const { isDragging, headerProps } = useHudDrag({ enabled: !isCompactMode, panelId, workspaceRef, windowRef })
  const isVisible = panel.open && !panel.minimized

  const syncDraftSize = useCallback((size: { width: number; height: number }) => {
    draftSizeRef.current = size
    setDraftSize((current) => (current.width === size.width && current.height === size.height ? current : size))
  }, [])

  const commitDraftSize = useCallback(() => {
    if (resizeIdleTimeoutRef.current) {
      window.clearTimeout(resizeIdleTimeoutRef.current)
      resizeIdleTimeoutRef.current = null
    }

    isResizingRef.current = false
    const nextSize = draftSizeRef.current
    const currentSize = panelSizeRef.current
    if (nextSize.width !== currentSize.width || nextSize.height !== currentSize.height) {
      setSize(panelId, nextSize)
    }
  }, [panelId, setSize])

  const scheduleDraftCommit = useCallback(() => {
    if (resizeIdleTimeoutRef.current) {
      window.clearTimeout(resizeIdleTimeoutRef.current)
    }

    resizeIdleTimeoutRef.current = window.setTimeout(() => {
      commitDraftSize()
    }, 120)
  }, [commitDraftSize])

  const stopPanelDrag = (event: ReactPointerEvent<HTMLElement>) => {
    event.stopPropagation()
  }

  useEffect(() => {
    panelSizeRef.current = { width: panel.width, height: panel.height }
    if (!isResizingRef.current) {
      syncDraftSize(panelSizeRef.current)
    }
  }, [panel.height, panel.width, syncDraftSize])

  useEffect(() => {
    if (!isCompactMode) {
      return
    }

    if (resizeIdleTimeoutRef.current) {
      window.clearTimeout(resizeIdleTimeoutRef.current)
      resizeIdleTimeoutRef.current = null
    }

    isResizingRef.current = false
  }, [isCompactMode])

  useEffect(() => {
    if (!isVisible) {
      return
    }

    if (isCompactMode) {
      return
    }

    const clampWindowIntoWorkspace = () => {
      const workspaceSize = readWorkspaceSize(workspaceRef.current)
      const windowSize = readElementSize(windowRef.current)
      if (!workspaceSize.width || !workspaceSize.height || !windowSize.width || !windowSize.height) {
        return
      }

      const nextPosition = clampHudPosition(
        { x: panel.x, y: panel.y },
        windowSize,
        workspaceSize,
      )

      if (nextPosition.x !== panel.x || nextPosition.y !== panel.y) {
        setPosition(panelId, nextPosition)
      }
    }

    clampWindowIntoWorkspace()

    const workspaceElement = workspaceRef.current
    const windowElement = windowRef.current
    if (!workspaceElement || !windowElement) {
      return
    }

    const workspaceObserver = new ResizeObserver(() => {
      clampWindowIntoWorkspace()
    })
    const windowObserver = new ResizeObserver((entries) => {
      const entry = entries[0]
      if (!entry) {
        return
      }

      const width = Math.round(entry.contentRect.width)
      const height = Math.round(entry.contentRect.height)
      if (width > 0 && height > 0 && (width !== draftSizeRef.current.width || height !== draftSizeRef.current.height)) {
        isResizingRef.current = true
        syncDraftSize({ width, height })
        scheduleDraftCommit()
      }

      clampWindowIntoWorkspace()
    })

    workspaceObserver.observe(workspaceElement)
    windowObserver.observe(windowElement)

    return () => {
      workspaceObserver.disconnect()
      windowObserver.disconnect()
    }
  }, [isCompactMode, isVisible, panel.x, panel.y, panelId, scheduleDraftCommit, setPosition, syncDraftSize, workspaceRef])

  useEffect(() => {
    if (!isVisible) {
      return
    }

    if (isCompactMode) {
      return
    }

    const handlePointerUp = () => {
      if (isResizingRef.current) {
        commitDraftSize()
      }
    }

    window.addEventListener('pointerup', handlePointerUp, true)
    window.addEventListener('pointercancel', handlePointerUp, true)

    return () => {
      window.removeEventListener('pointerup', handlePointerUp, true)
      window.removeEventListener('pointercancel', handlePointerUp, true)
    }
  }, [commitDraftSize, isCompactMode, isVisible])

  useEffect(
    () => () => {
      if (resizeIdleTimeoutRef.current) {
        window.clearTimeout(resizeIdleTimeoutRef.current)
      }
    },
    [],
  )

  if (!isVisible) {
    return null
  }

  return (
    <section
      ref={windowRef}
      onMouseDown={!isCompactMode ? () => bringToFront(panelId) : undefined}
      className={joinClasses(
        'hud-window pointer-events-auto flex flex-col rounded-[1.6rem] border border-cyan-300/16 bg-[linear-gradient(180deg,rgba(2,6,23,0.94),rgba(2,12,18,0.9))] text-cyan-50 shadow-[0_30px_80px_rgba(0,0,0,0.46)] backdrop-blur-2xl',
        isCompactMode ? 'hud-window--compact relative w-full max-w-full self-stretch' : 'absolute',
        isDragging && 'hud-window-dragging',
      )}
      style={
        isCompactMode
          ? {
              width: '100%',
              height: panel.height,
              minHeight: panel.minHeight,
            }
          : {
              left: panel.x,
              top: panel.y,
              width: draftSize.width,
              height: draftSize.height,
              minWidth: panel.minWidth,
              minHeight: panel.minHeight,
              zIndex: panel.zIndex,
            }
      }
    >
      <header
        {...headerProps}
        className={joinClasses(
          'hud-window-header flex w-full min-h-[5.25rem] items-start justify-between gap-4 border-b border-cyan-300/10 bg-black/18 px-5 py-4',
          isCompactMode && 'hud-window-header--static',
        )}
      >
        <div className="min-w-0 flex-1">
          <div className="font-mono text-[0.62rem] uppercase tracking-[0.34em] text-cyan-300/72">{eyebrow}</div>
          <div className="mt-2 truncate text-sm font-semibold text-cyan-50">{title}</div>
          {subtitle ? <div className="mt-1 text-[0.72rem] leading-5 text-cyan-100/62">{subtitle}</div> : null}
        </div>

        <div className="flex shrink-0 items-center gap-2">
          {headerActions ? (
            <div className="flex items-center gap-2" data-no-drag="true" onPointerDown={stopPanelDrag}>
              {headerActions}
            </div>
          ) : null}
          <button
            type="button"
            data-no-drag="true"
            onPointerDown={stopPanelDrag}
            onClick={() => setMinimized(panelId, true)}
            className="matrix-window-control matrix-window-control--minimize rounded-full border border-cyan-300/12 bg-black/30 px-3 py-1.5 font-mono text-[0.68rem] uppercase tracking-[0.24em] text-cyan-200/78 transition"
          >
            -
          </button>
          <button
            type="button"
            data-no-drag="true"
            onPointerDown={stopPanelDrag}
            onClick={() => setOpen(panelId, false)}
            className="matrix-window-control matrix-window-control--close rounded-full border border-cyan-300/12 bg-black/30 px-3 py-1.5 font-mono text-[0.68rem] uppercase tracking-[0.24em] text-cyan-200/78 transition"
          >
            X
          </button>
        </div>
      </header>

      <div className={joinClasses('hud-scrollbar flex min-h-0 flex-1 flex-col overflow-auto', bodyClassName)}>{children}</div>
    </section>
  )
}
