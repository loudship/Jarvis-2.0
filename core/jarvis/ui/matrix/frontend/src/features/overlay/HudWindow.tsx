import { useEffect, useRef, type ReactNode, type RefObject } from 'react'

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
  const panel = useHudStore((state) => state.panels[panelId])
  const bringToFront = useHudStore((state) => state.bringToFront)
  const setOpen = useHudStore((state) => state.setOpen)
  const setMinimized = useHudStore((state) => state.setMinimized)
  const setPosition = useHudStore((state) => state.setPosition)
  const setSize = useHudStore((state) => state.setSize)
  const windowRef = useRef<HTMLElement | null>(null)
  const { isDragging, headerProps } = useHudDrag({ panelId, workspaceRef, windowRef })
  const isVisible = panel.open && !panel.minimized

  useEffect(() => {
    if (!isVisible) {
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
      if (width > 0 && height > 0 && (width !== panel.width || height !== panel.height)) {
        setSize(panelId, { width, height })
      }

      clampWindowIntoWorkspace()
    })

    workspaceObserver.observe(workspaceElement)
    windowObserver.observe(windowElement)

    return () => {
      workspaceObserver.disconnect()
      windowObserver.disconnect()
    }
  }, [isVisible, panel.height, panel.width, panel.x, panel.y, panelId, setPosition, setSize, workspaceRef])

  if (!isVisible) {
    return null
  }

  return (
    <section
      ref={windowRef}
      onMouseDown={() => bringToFront(panelId)}
      className={joinClasses(
        'hud-window pointer-events-auto absolute flex flex-col rounded-[1.6rem] border border-cyan-300/16 bg-[linear-gradient(180deg,rgba(2,6,23,0.94),rgba(2,12,18,0.9))] text-cyan-50 shadow-[0_30px_80px_rgba(0,0,0,0.46)] backdrop-blur-2xl',
        isDragging && 'hud-window-dragging',
      )}
      style={{
        left: panel.x,
        top: panel.y,
        width: panel.width,
        height: panel.height,
        minWidth: panel.minWidth,
        minHeight: panel.minHeight,
        zIndex: panel.zIndex,
      }}
    >
      <header
        {...headerProps}
        className="hud-window-header flex items-start justify-between gap-4 border-b border-cyan-300/10 px-4 py-3"
      >
        <div className="min-w-0">
          <div className="font-mono text-[0.62rem] uppercase tracking-[0.34em] text-cyan-300/72">{eyebrow}</div>
          <div className="mt-2 truncate text-sm font-semibold text-cyan-50">{title}</div>
          {subtitle ? <div className="mt-1 text-[0.72rem] leading-5 text-cyan-100/62">{subtitle}</div> : null}
        </div>

        <div className="flex shrink-0 items-center gap-2">
          {headerActions ? (
            <div className="flex items-center gap-2" data-no-drag="true">
              {headerActions}
            </div>
          ) : null}
          <button
            type="button"
            data-no-drag="true"
            onClick={() => setMinimized(panelId, true)}
            className="matrix-window-control matrix-window-control--minimize rounded-full border border-cyan-300/12 bg-black/30 px-3 py-1.5 font-mono text-[0.68rem] uppercase tracking-[0.24em] text-cyan-200/78 transition"
          >
            -
          </button>
          <button
            type="button"
            data-no-drag="true"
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
