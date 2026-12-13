import { act, renderHook } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'
import { hrefFor, parseHash, useHashRoute, type Route } from './useHashRoute'

afterEach(() => {
  window.location.hash = ''
})

describe('parseHash', () => {
  it.each([
    ['', { name: 'deck' }],
    ['#', { name: 'deck' }],
    ['#/', { name: 'deck' }],
    ['#/deck', { name: 'deck' }],
    ['#/deck/', { name: 'deck' }],
    ['#/list', { name: 'list' }],
    ['#/candidates', { name: 'candidates' }],
    ['#/job/12', { name: 'job', id: 12 }],
    ['#job/7', { name: 'job', id: 7 }],
  ] as [string, Route][])('%j is %j', (hash, expected) => {
    expect(parseHash(hash)).toEqual(expected)
  })

  it.each(['#/nowhere', '#/job/', '#/job/abc', '#/job/1/2', '#/job/-3', '#/deck/extra'])(
    'does not guess what %j means',
    (hash) => {
      expect(parseHash(hash)).toEqual({ name: 'notfound', hash })
    },
  )

  it('round-trips every route through hrefFor', () => {
    const routes: Route[] = [
      { name: 'deck' },
      { name: 'list' },
      { name: 'candidates' },
      { name: 'job', id: 9 },
    ]
    for (const route of routes) expect(parseHash(hrefFor(route))).toEqual(route)
  })
})

describe('useHashRoute', () => {
  it('starts on the page the address already names (a reload or a pasted link)', () => {
    window.location.hash = '#/job/42'

    const { result } = renderHook(() => useHashRoute())

    expect(result.current.route).toEqual({ name: 'job', id: 42 })
  })

  it('starts on the deck when there is no hash', () => {
    const { result } = renderHook(() => useHashRoute())

    expect(result.current.route).toEqual({ name: 'deck' })
  })

  it('follows the address bar: back, forward and typed links', () => {
    const { result } = renderHook(() => useHashRoute())

    act(() => {
      window.location.hash = '#/list'
      window.dispatchEvent(new HashChangeEvent('hashchange'))
    })

    expect(result.current.route).toEqual({ name: 'list' })
  })

  it('navigate changes the address and the route', () => {
    const { result } = renderHook(() => useHashRoute())

    act(() => {
      result.current.navigate({ name: 'candidates' })
      window.dispatchEvent(new HashChangeEvent('hashchange'))
    })

    expect(window.location.hash).toBe('#/candidates')
    expect(result.current.route).toEqual({ name: 'candidates' })
  })

  it('removes its listener when unmounted', () => {
    const { result, unmount } = renderHook(() => useHashRoute())
    unmount()

    window.location.hash = '#/list'
    window.dispatchEvent(new HashChangeEvent('hashchange'))

    expect(result.current.route).toEqual({ name: 'deck' })
  })
})
