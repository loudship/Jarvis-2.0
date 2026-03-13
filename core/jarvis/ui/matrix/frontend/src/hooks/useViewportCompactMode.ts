import { useEffect, useEffectEvent } from 'react'

import { HUD_COMPACT_BREAKPOINT, useHudStore } from '../store/matrixStore'

const COMPACT_MODE_MEDIA_QUERY = `(max-width: ${HUD_COMPACT_BREAKPOINT - 1}px)`

export function useViewportCompactMode() {
  const setCompactMode = useHudStore((state) => state.setCompactMode)
  const syncCompactMode = useEffectEvent((matchesCompactMode?: boolean) => {
    if (typeof matchesCompactMode === 'boolean') {
      setCompactMode(matchesCompactMode)
      return
    }

    setCompactMode(window.innerWidth < HUD_COMPACT_BREAKPOINT)
  })

  useEffect(() => {
    if (typeof window === 'undefined') {
      return
    }

    const mediaQueryList = typeof window.matchMedia === 'function' ? window.matchMedia(COMPACT_MODE_MEDIA_QUERY) : null
    const syncFromViewport = () => {
      syncCompactMode(mediaQueryList?.matches)
    }

    syncFromViewport()

    window.addEventListener('resize', syncFromViewport)

    if (mediaQueryList) {
      if (typeof mediaQueryList.addEventListener === 'function') {
        mediaQueryList.addEventListener('change', syncFromViewport)
      } else {
        mediaQueryList.addListener(syncFromViewport)
      }
    }

    return () => {
      window.removeEventListener('resize', syncFromViewport)

      if (!mediaQueryList) {
        return
      }

      if (typeof mediaQueryList.removeEventListener === 'function') {
        mediaQueryList.removeEventListener('change', syncFromViewport)
      } else {
        mediaQueryList.removeListener(syncFromViewport)
      }
    }
  }, [syncCompactMode])
}
