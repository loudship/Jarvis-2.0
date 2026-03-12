export type HudPosition = { x: number; y: number }
export type HudSize = { width: number; height: number }

export function clampHudPosition(position: HudPosition, size: HudSize, container: HudSize): HudPosition {
  const maxX = Math.max(0, Math.round(container.width - size.width))
  const maxY = Math.max(0, Math.round(container.height - size.height))

  return {
    x: Math.min(Math.max(0, Math.round(position.x)), maxX),
    y: Math.min(Math.max(0, Math.round(position.y)), maxY),
  }
}

export function readElementSize(element: HTMLElement | null): HudSize {
  if (!element) {
    return { width: 0, height: 0 }
  }

  return {
    width: Math.round(element.offsetWidth),
    height: Math.round(element.offsetHeight),
  }
}

export function readWorkspaceSize(element: HTMLDivElement | null): HudSize {
  if (!element) {
    return { width: 0, height: 0 }
  }

  return {
    width: Math.round(element.clientWidth),
    height: Math.round(element.clientHeight),
  }
}
