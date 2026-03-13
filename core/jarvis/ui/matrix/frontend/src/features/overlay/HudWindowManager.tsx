import { useEffect } from 'react'

import { useHudStore } from '../../store/matrixStore'

export function HudWindowManager() {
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

  return null
}
