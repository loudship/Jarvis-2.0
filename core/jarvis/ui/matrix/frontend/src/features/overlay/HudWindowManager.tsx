import { useEffect } from 'react'

import { HUD_PANEL_LABELS, HUD_PANEL_ORDER, useHudStore } from '../../store/matrixStore'

function joinClasses(...classNames: Array<string | false | null | undefined>): string {
  return classNames.filter(Boolean).join(' ')
}

export function HudWindowManager() {
  const isCompactMode = useHudStore((state) => state.isCompactMode)
  const panels = useHudStore((state) => state.panels)
  const bringToFront = useHudStore((state) => state.bringToFront)
  const setOpen = useHudStore((state) => state.setOpen)
  const setMinimized = useHudStore((state) => state.setMinimized)
  const resetLayout = useHudStore((state) => state.resetLayout)

  useEffect(() => {
    const handleKeyDown = (event: KeyboardEvent) => {
      if (!event.ctrlKey || !event.shiftKey || event.key.toLowerCase() !== 'l') {
        return
      }

      event.preventDefault()
      resetLayout()
    }

    window.addEventListener('keydown', handleKeyDown)
    return () => window.removeEventListener('keydown', handleKeyDown)
  }, [resetLayout])

  return (
    <div
      className={joinClasses(
        isCompactMode ? 'flex w-full' : 'pointer-events-none absolute bottom-5 left-5 right-5 z-20 flex justify-end',
      )}
    >
      <div
        className={joinClasses(
          'pointer-events-auto flex flex-wrap items-center gap-2 rounded-[1.2rem] border border-cyan-300/12 bg-slate-950/82 px-3 py-2 backdrop-blur-xl',
          isCompactMode ? 'w-full justify-start' : 'max-w-full justify-end',
        )}
      >
        {HUD_PANEL_ORDER.map((panelId) => {
          const panel = panels[panelId]
          const isVisible = panel.open && !panel.minimized

          return (
            <button
              key={panelId}
              type="button"
              onClick={() => {
                setOpen(panelId, true)
                setMinimized(panelId, false)
                bringToFront(panelId)
              }}
              className={[
                'rounded-full border px-3 py-1.5 font-mono text-[0.62rem] uppercase tracking-[0.22em] transition',
                isVisible
                  ? 'border-cyan-300/28 bg-cyan-400/10 text-cyan-50'
                  : 'border-cyan-300/10 bg-black/35 text-cyan-200/68 hover:border-cyan-300/24 hover:bg-cyan-400/8',
              ].join(' ')}
            >
              {HUD_PANEL_LABELS[panelId]}
            </button>
          )
        })}
        <button
          type="button"
          onClick={resetLayout}
          className="rounded-full border border-cyan-300/14 bg-black/35 px-3 py-1.5 font-mono text-[0.62rem] uppercase tracking-[0.22em] text-cyan-200/72 transition hover:border-cyan-300/28 hover:bg-cyan-400/8"
        >
          Reset Layout
        </button>
      </div>
    </div>
  )
}
