import { HUD_PANEL_LABELS, HUD_PANEL_ORDER, useHudStore } from '../../store/matrixStore'

function joinClasses(...classNames: Array<string | false | null | undefined>): string {
  return classNames.filter(Boolean).join(' ')
}

type HudPanelToggleStripProps = {
  className?: string
}

export function HudPanelToggleStrip({ className }: HudPanelToggleStripProps) {
  const panels = useHudStore((state) => state.panels)
  const bringToFront = useHudStore((state) => state.bringToFront)
  const setOpen = useHudStore((state) => state.setOpen)
  const setMinimized = useHudStore((state) => state.setMinimized)

  return (
    <div className={joinClasses('flex flex-wrap items-center gap-2', className)}>
      {HUD_PANEL_ORDER.map((panelId) => {
        const panel = panels[panelId]
        const isVisible = panel.open && !panel.minimized

        return (
          <button
            key={panelId}
            type="button"
            onClick={() => {
              if (isVisible) {
                setOpen(panelId, false)
                return
              }

              setOpen(panelId, true)
              setMinimized(panelId, false)
              bringToFront(panelId)
            }}
            className={joinClasses(
              'rounded-full border px-3 py-1.5 font-mono text-[0.62rem] uppercase tracking-[0.22em] transition',
              isVisible
                ? 'border-cyan-200/34 bg-cyan-400/18 text-cyan-50 shadow-[0_0_22px_rgba(34,211,238,0.18)]'
                : 'border-cyan-300/10 bg-black/28 text-cyan-200/64 hover:border-cyan-300/24 hover:bg-cyan-400/8',
            )}
          >
            {HUD_PANEL_LABELS[panelId]}
          </button>
        )
      })}
    </div>
  )
}
