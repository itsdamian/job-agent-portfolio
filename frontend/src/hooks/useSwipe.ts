import { useCallback, useRef, useState, type PointerEvent as ReactPointerEvent } from 'react'

/** go = shortlist (right), skip = dismiss (left), later = mark seen and look again next round (up). */
export type SwipeKind = 'go' | 'skip' | 'later'

export interface SwipeIntent {
  kind: SwipeKind | null
  /** 0 to 1: how far toward the commit threshold the drag is; 1 or more commits on release. */
  progress: number
}

/** A horizontal drag has to cross a third of the card; going up needs 80% of that (it is shorter
 * to drag, and the finger leaves the screen sooner). */
export const HORIZONTAL_FRACTION = 1 / 3
export const UP_FRACTION = 0.8
/** Below this the drag is still a tap or a scroll, so no direction is shown yet. */
export const START_PX = 12

/**
 * What a drag of (dx, dy) pixels means on a card `width` pixels wide. Up only counts when the drag
 * started in the score area (`allowUp`): the rest of the card lets the page scroll vertically, so a
 * finger moving up there is a scroll, not a swipe (design decision 7, docs/design/APPROVAL.md).
 */
export function classifySwipe(dx: number, dy: number, width: number, allowUp: boolean): SwipeIntent {
  if (width <= 0) return { kind: null, progress: 0 }
  const horizontal = width * HORIZONTAL_FRACTION
  const up = horizontal * UP_FRACTION
  if (allowUp && -dy > START_PX && -dy > Math.abs(dx)) {
    return { kind: 'later', progress: Math.min(-dy / up, 1.5) }
  }
  if (Math.abs(dx) <= START_PX || Math.abs(dx) < Math.abs(dy)) return { kind: null, progress: 0 }
  return { kind: dx > 0 ? 'go' : 'skip', progress: Math.min(Math.abs(dx) / horizontal, 1.5) }
}

export interface SwipeState {
  dx: number
  dy: number
  dragging: boolean
  intent: SwipeIntent
}

const IDLE: SwipeState = { dx: 0, dy: 0, dragging: false, intent: { kind: null, progress: 0 } }

interface Options {
  /** Called once, on release, when the drag went far enough. */
  onCommit: (kind: SwipeKind) => void
  /** Ignore the pointer (an action is already in flight, or the card is not the top one). */
  disabled?: boolean
}

/**
 * Pointer Events drag for one card: touch, pen and mouse through the same code. Only the first
 * pointer counts, so a second finger cannot steer the card. `data-swipe-up` on an element marks
 * the area an upward drag may start in.
 */
export function useSwipe({ onCommit, disabled = false }: Options) {
  const [state, setState] = useState<SwipeState>(IDLE)
  const active = useRef<{ id: number; x: number; y: number; allowUp: boolean; width: number } | null>(
    null,
  )

  const reset = useCallback(() => {
    active.current = null
    setState(IDLE)
  }, [])

  const onPointerDown = useCallback(
    (event: ReactPointerEvent<HTMLElement>) => {
      if (disabled || active.current !== null) return
      if (event.pointerType === 'mouse' && event.button !== 0) return
      const target = event.target as Element | null
      // Links and buttons inside the card keep working as links and buttons.
      if (target?.closest('a, button, input, select, textarea')) return
      const box = event.currentTarget.getBoundingClientRect()
      active.current = {
        id: event.pointerId,
        x: event.clientX,
        y: event.clientY,
        allowUp: target?.closest('[data-swipe-up]') != null,
        width: box.width || event.currentTarget.offsetWidth,
      }
      try {
        event.currentTarget.setPointerCapture(event.pointerId)
      } catch {
        // not every environment can capture (jsdom); the drag still works while over the card
      }
      setState({ ...IDLE, dragging: true })
    },
    [disabled],
  )

  const onPointerMove = useCallback((event: ReactPointerEvent<HTMLElement>) => {
    const drag = active.current
    if (!drag || event.pointerId !== drag.id) return
    const dx = event.clientX - drag.x
    const dy = event.clientY - drag.y
    setState({ dx, dy, dragging: true, intent: classifySwipe(dx, dy, drag.width, drag.allowUp) })
  }, [])

  const onPointerUp = useCallback(
    (event: ReactPointerEvent<HTMLElement>) => {
      const drag = active.current
      if (!drag || event.pointerId !== drag.id) return
      const intent = classifySwipe(
        event.clientX - drag.x,
        event.clientY - drag.y,
        drag.width,
        drag.allowUp,
      )
      reset()
      if (intent.kind && intent.progress >= 1) onCommit(intent.kind)
    },
    [onCommit, reset],
  )

  const onPointerCancel = useCallback(
    (event: ReactPointerEvent<HTMLElement>) => {
      if (active.current && event.pointerId === active.current.id) reset()
    },
    [reset],
  )

  return {
    state,
    handlers: { onPointerDown, onPointerMove, onPointerUp, onPointerCancel },
  }
}
