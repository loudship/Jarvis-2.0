import { create } from 'zustand'
import { persist } from 'zustand/middleware'

export type HudPanelId = 'telemetry' | 'inspector' | 'prompt' | 'narrative' | 'swarm'

export type HudPanelState = {
  x: number
  y: number
  width: number
  height: number
  minWidth: number
  minHeight: number
  open: boolean
  minimized: boolean
  zIndex: number
}

type HudState = {
  maxZIndex: number
  isCompactMode: boolean
  panels: Record<HudPanelId, HudPanelState>
  bringToFront: (panelId: HudPanelId) => void
  setCompactMode: (isCompactMode: boolean) => void
  setOpen: (panelId: HudPanelId, open: boolean) => void
  setMinimized: (panelId: HudPanelId, minimized: boolean) => void
  setPosition: (panelId: HudPanelId, position: { x: number; y: number }) => void
  setSize: (panelId: HudPanelId, size: { width: number; height: number }) => void
  resetLayout: () => void
}

export const HUD_PANEL_ORDER: HudPanelId[] = ['telemetry', 'inspector', 'prompt', 'narrative', 'swarm']
export const HUD_COMPACT_BREAKPOINT = 1024

export const HUD_PANEL_LABELS: Record<HudPanelId, string> = {
  telemetry: 'Telemetry',
  inspector: 'Inspector',
  prompt: 'Prompt',
  narrative: 'Narrative',
  swarm: 'Swarm Pulse',
}

const DEFAULT_PANELS: Record<HudPanelId, HudPanelState> = {
  telemetry: {
    x: 1180,
    y: 96,
    width: 360,
    height: 620,
    minWidth: 320,
    minHeight: 320,
    open: false,
    minimized: false,
    zIndex: 42,
  },
  inspector: {
    x: 1260,
    y: 120,
    width: 380,
    height: 760,
    minWidth: 340,
    minHeight: 420,
    open: false,
    minimized: false,
    zIndex: 43,
  },
  prompt: {
    x: 140,
    y: 120,
    width: 560,
    height: 360,
    minWidth: 420,
    minHeight: 280,
    open: true,
    minimized: false,
    zIndex: 44,
  },
  narrative: {
    x: 140,
    y: 640,
    width: 780,
    height: 320,
    minWidth: 420,
    minHeight: 240,
    open: true,
    minimized: false,
    zIndex: 40,
  },
  swarm: {
    x: 980,
    y: 640,
    width: 320,
    height: 320,
    minWidth: 280,
    minHeight: 220,
    open: true,
    minimized: false,
    zIndex: 41,
  },
}

const DEFAULT_MAX_Z_INDEX = Math.max(...Object.values(DEFAULT_PANELS).map((panel) => panel.zIndex))

function clampNumber(value: number, minimum: number): number {
  return Number.isFinite(value) ? Math.max(minimum, Math.round(value)) : minimum
}

function sanitizePanel(panelId: HudPanelId, panel: Partial<HudPanelState> | undefined): HudPanelState {
  const defaults = DEFAULT_PANELS[panelId]
  return {
    ...defaults,
    ...panel,
    x: clampNumber(panel?.x ?? defaults.x, 0),
    y: clampNumber(panel?.y ?? defaults.y, 0),
    width: clampNumber(panel?.width ?? defaults.width, defaults.minWidth),
    height: clampNumber(panel?.height ?? defaults.height, defaults.minHeight),
    minWidth: defaults.minWidth,
    minHeight: defaults.minHeight,
    open: panel?.open ?? defaults.open,
    minimized: panel?.minimized ?? defaults.minimized,
    zIndex: clampNumber(panel?.zIndex ?? defaults.zIndex, defaults.zIndex),
  }
}

function defaultPanels(): Record<HudPanelId, HudPanelState> {
  return Object.fromEntries(HUD_PANEL_ORDER.map((panelId) => [panelId, sanitizePanel(panelId, DEFAULT_PANELS[panelId])])) as Record<
    HudPanelId,
    HudPanelState
  >
}

export const useHudStore = create<HudState>()(
  persist(
    (set) => ({
      maxZIndex: DEFAULT_MAX_Z_INDEX,
      isCompactMode: false,
      panels: defaultPanels(),
      bringToFront: (panelId) =>
        set((state) => {
          const nextZIndex = state.maxZIndex + 1
          return {
            maxZIndex: nextZIndex,
            panels: {
              ...state.panels,
              [panelId]: {
                ...state.panels[panelId],
                open: true,
                minimized: false,
                zIndex: nextZIndex,
              },
            },
          }
        }),
      setCompactMode: (isCompactMode) =>
        set((state) => (state.isCompactMode === isCompactMode ? state : { isCompactMode })),
      setOpen: (panelId, open) =>
        set((state) => ({
          panels: {
            ...state.panels,
            [panelId]: {
              ...state.panels[panelId],
              open,
              minimized: open ? false : false,
            },
          },
        })),
      setMinimized: (panelId, minimized) =>
        set((state) => ({
          panels: {
            ...state.panels,
            [panelId]: {
              ...state.panels[panelId],
              open: true,
              minimized,
            },
          },
        })),
      setPosition: (panelId, position) =>
        set((state) => ({
          panels: {
            ...state.panels,
            [panelId]: {
              ...state.panels[panelId],
              x: clampNumber(position.x, 0),
              y: clampNumber(position.y, 0),
            },
          },
        })),
      setSize: (panelId, size) =>
        set((state) => {
          const current = state.panels[panelId]
          return {
            panels: {
              ...state.panels,
              [panelId]: {
                ...current,
                width: clampNumber(size.width, current.minWidth),
                height: clampNumber(size.height, current.minHeight),
              },
            },
          }
        }),
      resetLayout: () => ({
        maxZIndex: DEFAULT_MAX_Z_INDEX,
        panels: defaultPanels(),
      }),
    }),
    {
      name: 'matrix-hud-layout',
      partialize: (state) => ({
        maxZIndex: state.maxZIndex,
        panels: Object.fromEntries(HUD_PANEL_ORDER.map((panelId) => [panelId, sanitizePanel(panelId, state.panels[panelId])])) as Record<
          HudPanelId,
          HudPanelState
        >,
      }),
      merge: (persistedState, currentState) => {
        const incoming = persistedState as Partial<HudState> | undefined
        const nextPanels = Object.fromEntries(
          HUD_PANEL_ORDER.map((panelId) => [panelId, sanitizePanel(panelId, incoming?.panels?.[panelId])]),
        ) as Record<HudPanelId, HudPanelState>
        return {
          ...currentState,
          ...incoming,
          maxZIndex: clampNumber(incoming?.maxZIndex ?? currentState.maxZIndex, DEFAULT_MAX_Z_INDEX),
          isCompactMode: currentState.isCompactMode,
          panels: nextPanels,
        }
      },
    },
  ),
)
