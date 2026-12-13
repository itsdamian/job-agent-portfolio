import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { classifySwipe, useSwipe, type SwipeKind } from './useSwipe'

describe('classifySwipe on a 300 px card (threshold 100 px sideways, 80 px up)', () => {
  it.each<[number, number, boolean, SwipeKind | null]>([
    [150, 0, false, 'go'],
    [-150, 0, false, 'skip'],
    [0, -120, true, 'later'],
    [5, 3, false, null],
    [0, -120, false, null], // up outside the score area is a scroll
    [150, 200, false, null], // mostly vertical: the page is scrolling
    [20, -150, true, 'later'],
    [90, -150, true, 'later'], // up wins when it dominates
    [150, -40, true, 'go'], // sideways wins when it dominates
  ])('(%i, %i, allowUp=%s) is %s', (dx, dy, allowUp, kind) => {
    expect(classifySwipe(dx, dy, 300, allowUp).kind).toBe(kind)
  })

  it('reaches progress 1 exactly at the threshold and shows direction before that', () => {
    expect(classifySwipe(99, 0, 300, false).progress).toBeLessThan(1)
    expect(classifySwipe(100, 0, 300, false).progress).toBe(1)
    expect(classifySwipe(50, 0, 300, false)).toEqual({ kind: 'go', progress: 0.5 })
    expect(classifySwipe(0, -64, 300, true).progress).toBeCloseTo(0.8)
    expect(classifySwipe(0, -80, 300, true).progress).toBe(1)
  })

  it('is neutral on a zero-width card', () => {
    expect(classifySwipe(500, 0, 0, true)).toEqual({ kind: null, progress: 0 })
  })
})

function Card({ onCommit, disabled }: { onCommit: (k: SwipeKind) => void; disabled?: boolean }) {
  const { state, handlers } = useSwipe({ onCommit, disabled })
  return (
    <div data-testid="card" {...handlers}>
      <div data-testid="stub" data-swipe-up>
        score
      </div>
      <a href="https://example.com">link</a>
      <output data-testid="intent">{state.intent.kind ?? 'none'}</output>
      <output data-testid="dragging">{String(state.dragging)}</output>
    </div>
  )
}

function pointer(
  el: Element,
  type: 'pointerDown' | 'pointerMove' | 'pointerUp' | 'pointerCancel',
  x: number,
  y: number,
  pointerId = 1,
) {
  fireEvent[type](el, { pointerId, clientX: x, clientY: y, pointerType: 'touch', button: 0 })
}

function mount(props: { disabled?: boolean } = {}) {
  const onCommit = vi.fn()
  render(<Card onCommit={onCommit} {...props} />)
  const card = screen.getByTestId('card')
  // jsdom has no layout: give the card a width
  card.getBoundingClientRect = () => ({ width: 300, height: 400 }) as DOMRect
  return { card, onCommit }
}

describe('useSwipe', () => {
  it('commits a right drag past the threshold once, on release', () => {
    const { card, onCommit } = mount()

    pointer(card, 'pointerDown', 100, 100)
    pointer(card, 'pointerMove', 260, 110)
    expect(onCommit).not.toHaveBeenCalled()
    expect(screen.getByTestId('intent')).toHaveTextContent('go')
    pointer(card, 'pointerUp', 260, 110)

    expect(onCommit).toHaveBeenCalledTimes(1)
    expect(onCommit).toHaveBeenCalledWith('go')
    expect(screen.getByTestId('dragging')).toHaveTextContent('false')
  })

  it('commits left as skip', () => {
    const { card, onCommit } = mount()

    pointer(card, 'pointerDown', 200, 100)
    pointer(card, 'pointerUp', 60, 100)

    expect(onCommit).toHaveBeenCalledWith('skip')
  })

  it('bounces back (no commit) when released short of the threshold', () => {
    const { card, onCommit } = mount()

    pointer(card, 'pointerDown', 100, 100)
    pointer(card, 'pointerMove', 180, 100)
    expect(screen.getByTestId('intent')).toHaveTextContent('go') // the stamp shows early
    pointer(card, 'pointerUp', 180, 100)

    expect(onCommit).not.toHaveBeenCalled()
    expect(screen.getByTestId('intent')).toHaveTextContent('none')
  })

  it('up commits only when the drag started on the score area', () => {
    const { card, onCommit } = mount()

    pointer(screen.getByTestId('stub'), 'pointerDown', 150, 300)
    pointer(card, 'pointerUp', 150, 180)
    expect(onCommit).toHaveBeenCalledWith('later')

    onCommit.mockClear()
    pointer(card, 'pointerDown', 150, 300) // the body of the card
    pointer(card, 'pointerUp', 150, 180)
    expect(onCommit).not.toHaveBeenCalled()
  })

  it('a cancelled pointer (the browser took over to scroll) commits nothing', () => {
    const { card, onCommit } = mount()

    pointer(card, 'pointerDown', 100, 100)
    pointer(card, 'pointerMove', 300, 100)
    pointer(card, 'pointerCancel', 300, 100)
    pointer(card, 'pointerUp', 300, 100)

    expect(onCommit).not.toHaveBeenCalled()
    expect(screen.getByTestId('dragging')).toHaveTextContent('false')
  })

  it('ignores a second finger: it cannot steer or commit the card', () => {
    const { card, onCommit } = mount()

    pointer(card, 'pointerDown', 100, 100, 1)
    pointer(card, 'pointerDown', 250, 100, 2)
    pointer(card, 'pointerMove', 290, 100, 2)
    pointer(card, 'pointerUp', 290, 100, 2)
    expect(onCommit).not.toHaveBeenCalled()
    expect(screen.getByTestId('dragging')).toHaveTextContent('true') // finger 1 still drags

    pointer(card, 'pointerUp', 105, 100, 1)
    expect(onCommit).not.toHaveBeenCalled() // finger 1 moved only 5 px
  })

  it('does nothing while disabled', () => {
    const { card, onCommit } = mount({ disabled: true })

    pointer(card, 'pointerDown', 100, 100)
    pointer(card, 'pointerMove', 290, 100)
    pointer(card, 'pointerUp', 290, 100)

    expect(onCommit).not.toHaveBeenCalled()
    expect(screen.getByTestId('dragging')).toHaveTextContent('false')
  })

  it('leaves links inside the card alone', () => {
    const { onCommit } = mount()
    const link = screen.getByText('link')

    pointer(link, 'pointerDown', 100, 100)
    pointer(link, 'pointerUp', 290, 100)

    expect(onCommit).not.toHaveBeenCalled()
  })

  it('ignores the right and middle mouse buttons', () => {
    const { card, onCommit } = mount()

    fireEvent.pointerDown(card, { pointerId: 1, clientX: 100, clientY: 100, pointerType: 'mouse', button: 2 })
    fireEvent.pointerUp(card, { pointerId: 1, clientX: 290, clientY: 100, pointerType: 'mouse', button: 2 })

    expect(onCommit).not.toHaveBeenCalled()
  })

  it('can be used again after a commit', () => {
    const { card, onCommit } = mount()

    pointer(card, 'pointerDown', 100, 100)
    pointer(card, 'pointerUp', 260, 100)
    pointer(card, 'pointerDown', 100, 100)
    pointer(card, 'pointerUp', 260, 100)

    expect(onCommit).toHaveBeenCalledTimes(2)
  })
})
