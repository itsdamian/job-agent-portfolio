import { act, renderHook } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import type { Job, TriageStatus } from '../api/types'
import {
  deckReducer,
  initDeck,
  STATUS_FOR,
  UNDO_DEPTH,
  useDeck,
  type DeckState,
} from './useDeck'

function job(id: number, score = 100 - id, status: TriageStatus = 'new'): Job {
  return {
    id,
    source: 'linkedin',
    url: null,
    company: `Co ${id}`,
    title: `Role ${id}`,
    location: null,
    salary_text: null,
    first_seen_at: '2026-12-13T00:00:00Z',
    seen_count: 1,
    triage_status: status,
    jd_status: 'snippet_only',
    jd_parse_status: 'pending',
    screening: {
      score,
      reason: null,
      hard_filter_passed: true,
      hard_filter_reasons: [],
      matched_items: [],
    },
  }
}

const jobs = (n: number) => Array.from({ length: n }, (_, i) => job(i + 1))
const ids = (list: readonly Job[]) => list.map((j) => j.id)

function run(state: DeckState, ...kinds: ('go' | 'skip' | 'later')[]): DeckState {
  return kinds.reduce((s, kind) => deckReducer(s, { type: 'act', kind }), state)
}

describe('deckReducer', () => {
  it('maps each swipe to one existing triage status', () => {
    expect(STATUS_FOR).toEqual({ go: 'shortlisted', skip: 'dismissed', later: 'seen' })
  })

  it('takes the top card and records where it went', () => {
    const state = run(initDeck(jobs(5)), 'go', 'skip', 'later')

    expect(ids(state.queue)).toEqual([4, 5])
    expect(ids(state.shortlisted)).toEqual([1])
    expect(ids(state.later)).toEqual([3])
    expect(state.counts).toEqual({ go: 1, skip: 1, later: 1 })
    expect(state.history.map((h) => [h.job.id, h.kind])).toEqual([
      [1, 'go'],
      [2, 'skip'],
      [3, 'later'],
    ])
  })

  it('does nothing on an empty deck', () => {
    const state = initDeck([])

    expect(deckReducer(state, { type: 'act', kind: 'go' })).toBe(state)
  })

  it('remembers the status a card had, so an undo can send it back', () => {
    const state = run(initDeck([job(1, 90, 'seen')]), 'go')

    expect(state.history[0]?.previous).toBe('seen')
  })

  it('keeps only the last five actions to undo', () => {
    const state = run(initDeck(jobs(8)), ...Array(8).fill('skip'))

    expect(state.history).toHaveLength(UNDO_DEPTH)
    expect(ids(state.history.map((h) => h.job))).toEqual([4, 5, 6, 7, 8])
  })

  it('restore puts the card back in its place by rank, not at the front', () => {
    let state = run(initDeck(jobs(6)), 'go', 'skip', 'go') // 4, 5, 6 left
    state = deckReducer(state, { type: 'restore', jobId: 2 })

    expect(ids(state.queue)).toEqual([2, 4, 5, 6])
    expect(state.counts).toEqual({ go: 2, skip: 0, later: 0 })
    expect(state.history.map((h) => h.job.id)).toEqual([1, 3])
  })

  it('restore takes the card out of later and shortlisted and fixes the counts', () => {
    let state = run(initDeck(jobs(3)), 'later', 'go')
    state = deckReducer(deckReducer(state, { type: 'restore', jobId: 1 }), {
      type: 'restore',
      jobId: 2,
    })

    expect(ids(state.queue)).toEqual([1, 2, 3])
    expect(state.later).toEqual([])
    expect(state.shortlisted).toEqual([])
    expect(state.counts).toEqual({ go: 0, skip: 0, later: 0 })
  })

  it('restore is a no-op for a card that is already back', () => {
    const state = run(initDeck(jobs(3)), 'go')
    const once = deckReducer(state, { type: 'restore', jobId: 1 })

    expect(deckReducer(once, { type: 'restore', jobId: 1 })).toEqual(once)
  })

  it('restore still works for an action that has aged out of the undo history, even a skip', () => {
    let state = run(initDeck(jobs(8)), 'go', 'skip', 'skip', 'skip', 'skip', 'skip', 'skip') // 1, 2 are old
    expect(state.history.some((h) => h.job.id === 1)).toBe(false)
    state = deckReducer(state, { type: 'restore', jobId: 1 })
    state = deckReducer(state, { type: 'restore', jobId: 2, seq: 2 }) // a failed save of the skip

    expect(ids(state.queue)).toEqual([1, 2, 8])
    expect(state.shortlisted).toEqual([])
    expect(state.counts).toEqual({ go: 0, skip: 5, later: 0 })
  })

  it('a failed save only rolls back its own action', () => {
    let state = run(initDeck(jobs(3)), 'go') // seq 1 is the live action for job 1
    state = deckReducer(state, { type: 'restore', jobId: 1 }) // undo
    state = run(state, 'skip') // job 1 again: seq 2

    const stale = deckReducer(state, { type: 'restore', jobId: 1, seq: 1 }) // the first save failed
    const own = deckReducer(state, { type: 'restore', jobId: 1, seq: 2 }) // the second save failed

    expect(stale).toBe(state)
    expect(ids(own.queue)).toEqual([1, 2, 3])
  })

  it('reapply takes an undone card back out and records it again', () => {
    const state = run(initDeck(jobs(3)), 'go')
    const entry = state.history[0]!
    const undone = deckReducer(state, { type: 'restore', jobId: 1 })
    const again = deckReducer(undone, { type: 'reapply', entry })

    expect(ids(again.queue)).toEqual([2, 3])
    expect(ids(again.shortlisted)).toEqual([1])
    expect(again.counts.go).toBe(1)
    expect(again.history).toHaveLength(1)
  })

  it('the next round is the "later" cards, best first, with fresh counts', () => {
    let state = run(initDeck(jobs(4)), 'later', 'go', 'later', 'skip') // later: 1, 3
    state = deckReducer(state, { type: 'nextRound' })

    expect(ids(state.queue)).toEqual([1, 3])
    expect(state.round).toBe(2)
    expect(state.roundTotal).toBe(2)
    expect(state.counts).toEqual({ go: 0, skip: 0, later: 0 })
    expect(state.shortlisted).toEqual([])
    expect(state.history).toEqual([])
  })

  it('there is no next round without "later" cards', () => {
    const state = run(initDeck(jobs(2)), 'go', 'skip')

    expect(deckReducer(state, { type: 'nextRound' })).toBe(state)
  })

  it('reset starts over from a new list', () => {
    const state = deckReducer(run(initDeck(jobs(3)), 'go'), { type: 'reset', jobs: jobs(2) })

    expect(ids(state.queue)).toEqual([1, 2])
    expect(state.counts.go).toBe(0)
    expect(state.roundTotal).toBe(2)
  })
})

// ---- the hook: requests, ordering and rollback ------------------------------------------------

interface FakeOptions {
  /** Return true to make this call fail. */
  fail?: (id: number, status: TriageStatus, call: number) => boolean
  /** Milliseconds this call takes. */
  delay?: (id: number, call: number) => number
}

function fakeApi(initial: readonly Job[], options: FakeOptions = {}) {
  const server = new Map<number, TriageStatus>(initial.map((j) => [j.id, j.triage_status]))
  const calls: [number, TriageStatus][] = []
  const inFlight = new Map<number, number>()
  let maxParallelPerJob = 0
  return {
    server,
    calls,
    get maxParallelPerJob() {
      return maxParallelPerJob
    },
    async setTriage(id: number, status: TriageStatus) {
      const call = calls.length
      calls.push([id, status])
      inFlight.set(id, (inFlight.get(id) ?? 0) + 1)
      maxParallelPerJob = Math.max(maxParallelPerJob, inFlight.get(id)!)
      await new Promise((r) => setTimeout(r, options.delay?.(id, call) ?? 1))
      inFlight.set(id, inFlight.get(id)! - 1)
      if (options.fail?.(id, status, call)) throw new Error('network')
      server.set(id, status)
    },
  }
}

async function settle(ms = 40) {
  await act(async () => {
    await new Promise((r) => setTimeout(r, ms))
  })
}

describe('useDeck', () => {
  it('sends the matching status for each swipe', async () => {
    const list = jobs(3)
    const api = fakeApi(list)
    const { result } = renderHook(() => useDeck(list, api))

    act(() => result.current.act('go'))
    act(() => result.current.act('skip'))
    act(() => result.current.act('later'))
    await settle()

    expect(Object.fromEntries(api.server)).toEqual({ 1: 'shortlisted', 2: 'dismissed', 3: 'seen' })
    expect(result.current.done).toBe(true)
  })

  it('undo sends the previous status back', async () => {
    const list = [job(1, 90, 'seen'), job(2)]
    const api = fakeApi(list)
    const { result } = renderHook(() => useDeck(list, api))

    act(() => result.current.act('go'))
    await settle()
    act(() => result.current.undo())
    await settle()

    expect(api.server.get(1)).toBe('seen')
    expect(result.current.current?.id).toBe(1)
    expect(result.current.canUndo).toBe(false)
  })

  it('a swipe and its undo for the same card go out one after the other, in order', async () => {
    const list = jobs(2)
    const api = fakeApi(list, { delay: (_id, call) => (call === 0 ? 30 : 1) }) // the first is slow
    const { result } = renderHook(() => useDeck(list, api))

    act(() => result.current.act('go'))
    act(() => result.current.undo()) // while the first request is still in flight
    await settle(120)

    expect(api.calls).toEqual([
      [1, 'shortlisted'],
      [1, 'new'],
    ])
    expect(api.maxParallelPerJob).toBe(1)
    expect(api.server.get(1)).toBe('new')
  })

  it('a failed request puts the card back and says so', async () => {
    const list = jobs(3)
    const api = fakeApi(list, { fail: () => true })
    const { result } = renderHook(() => useDeck(list, api))

    act(() => result.current.act('go'))
    await settle()

    expect(result.current.current?.id).toBe(1)
    expect(result.current.state.counts.go).toBe(0)
    expect(result.current.state.shortlisted).toEqual([])
    expect(result.current.error?.message).toContain('無法儲存')
    expect(api.server.get(1)).toBe('new')
  })

  it('retry repeats the same action on the same card', async () => {
    const list = jobs(2)
    let failing = true
    const api = fakeApi(list, { fail: () => failing })
    const { result } = renderHook(() => useDeck(list, api))
    act(() => result.current.act('skip'))
    await settle()
    failing = false

    act(() => result.current.error!.retry!())
    await settle()

    expect(api.server.get(1)).toBe('dismissed')
    expect(result.current.current?.id).toBe(2)
  })

  it('the failure notice goes away when the next action is made', async () => {
    const list = jobs(3)
    let failing = true
    const api = fakeApi(list, { fail: () => failing })
    const { result } = renderHook(() => useDeck(list, api))
    act(() => result.current.act('go'))
    await settle()
    expect(result.current.error).not.toBeNull()
    failing = false

    act(() => result.current.act('skip'))
    await settle()

    expect(result.current.error).toBeNull()
  })

  it('retry does nothing if another card is on top by now', async () => {
    const list = jobs(3)
    let failing = true
    const api = fakeApi(list, { fail: (id) => failing && id === 1 })
    const { result } = renderHook(() => useDeck(list, api))
    act(() => result.current.act('go')) // 1 fails and comes back
    await settle()
    const retry = result.current.error!.retry!
    failing = false
    act(() => result.current.act('skip')) // 1 is on top again: skip it
    await settle()

    act(() => retry()) // card 2 is on top now, not 1
    await settle()

    expect(api.server.get(1)).toBe('dismissed')
    expect(api.server.get(2)).toBe('new')
  })

  it('an undo that fails leaves the card decided, as the server has it', async () => {
    const list = jobs(2)
    const api = fakeApi(list, { fail: (_id, status) => status === 'new' })
    const { result } = renderHook(() => useDeck(list, api))
    act(() => result.current.act('go'))
    await settle()

    act(() => result.current.undo())
    await settle()

    expect(api.server.get(1)).toBe('shortlisted')
    expect(result.current.current?.id).toBe(2)
    expect(ids(result.current.state.shortlisted)).toEqual([1])
    expect(result.current.error?.message).toContain('無法復原')
  })

  it('undoing an action that never reached the server sends nothing', async () => {
    const list = jobs(2)
    const api = fakeApi(list, { fail: () => true, delay: () => 30 })
    const { result } = renderHook(() => useDeck(list, api))

    act(() => result.current.act('go'))
    act(() => result.current.undo()) // before the failure is known
    await settle(150)

    expect(api.calls).toEqual([[1, 'shortlisted']]) // no pointless "restore to new"
    expect(result.current.current?.id).toBe(1)
    expect(result.current.state.counts.go).toBe(0)
  })

  it('several actions in the same tick each act on a different card', async () => {
    const list = jobs(6)
    const api = fakeApi(list)
    const { result } = renderHook(() => useDeck(list, api))

    act(() => {
      for (let i = 0; i < 4; i++) result.current.act('go')
    })
    await settle()

    expect(api.calls.map(([id]) => id)).toEqual([1, 2, 3, 4])
    expect(result.current.state.counts.go).toBe(4)
  })

  it('the next round brings the "later" cards back, and the server still has them as seen', async () => {
    const list = jobs(3)
    const api = fakeApi(list)
    const { result } = renderHook(() => useDeck(list, api))
    act(() => {
      result.current.act('later')
      result.current.act('go')
      result.current.act('later')
    })
    await settle()

    act(() => result.current.nextRound())

    expect(ids(result.current.state.queue)).toEqual([1, 3])
    expect(result.current.state.round).toBe(2)
    expect(api.server.get(1)).toBe('seen')
  })

  // The bug the independent verifier found: act, undo, act again on the same card while the first
  // save is still in flight; when the first save then fails, it must not roll back the second act.
  it('a failed first save does not roll back a newer action on the same card', async () => {
    const list = jobs(3)
    const api = fakeApi(list, {
      fail: (_id, _status, call) => call === 0, // only the very first save fails
      delay: (_id, call) => (call === 0 ? 40 : 1),
    })
    const { result } = renderHook(() => useDeck(list, api))

    act(() => result.current.act('go')) // save 1: slow, will fail
    act(() => result.current.undo())
    act(() => result.current.act('go')) // save 2: the card is decided again
    await settle(200)

    expect(api.server.get(1)).toBe('shortlisted') // save 2 went through
    expect(ids(result.current.state.shortlisted)).toEqual([1]) // and the screen says the same
    expect(result.current.current?.id).toBe(2)
    expect(result.current.state.counts.go).toBe(1)
  })

  it('the same race with a failing SECOND save rolls back only that one', async () => {
    const list = jobs(3)
    const api = fakeApi(list, { fail: (_id, _status, call) => call === 1, delay: () => 5 })
    const { result } = renderHook(() => useDeck(list, api))

    act(() => result.current.act('go')) // save 1 ok
    act(() => result.current.undo()) // save 2: back to new, fails
    await settle(100)

    // the undo did not reach the server, so the card is decided again, as the server has it
    expect(api.server.get(1)).toBe('shortlisted')
    expect(ids(result.current.state.shortlisted)).toEqual([1])
  })

  // Acceptance criterion 18: twenty quick actions with slow, out-of-order and failing requests
  // leave the screen and the server saying the same thing.
  it('twenty rapid swipes with scheduled delays and failures end in agreement (AC18)', async () => {
    const n = 20
    const list = jobs(n)
    // The delay and the failures depend only on the number of the call, so the same schedule runs
    // every time; the claims below must hold however the requests happen to interleave.
    const api = fakeApi(list, {
      delay: (_id, call) => ((call * 7) % 9) + 1,
      fail: (_id, _status, call) => (call * 5 + 3) % 4 === 0,
    })
    const { result } = renderHook(() => useDeck(list, api))
    const kinds = ['go', 'skip', 'later'] as const

    for (let i = 0; i < n; i++) {
      act(() => result.current.act(kinds[(i * 7 + (i >> 1)) % 3]!))
      if (i % 5 === 4) act(() => result.current.undo())
      if (i % 3 === 0) await settle(2) // some pauses, some bursts
    }
    await settle(500)

    const { queue, later, shortlisted } = result.current.state
    const where = (id: number): TriageStatus => {
      if (queue.some((j) => j.id === id)) return 'new'
      if (later.some((j) => j.id === id)) return 'seen'
      if (shortlisted.some((j) => j.id === id)) return 'shortlisted'
      return 'dismissed'
    }
    for (const j of list) expect(`${j.id}:${api.server.get(j.id)}`).toBe(`${j.id}:${where(j.id)}`)
    expect(api.maxParallelPerJob).toBe(1)
    // every card is in exactly one place
    const all = [...queue, ...later, ...shortlisted].map((j) => j.id)
    expect(new Set(all).size).toBe(all.length)
    const c = result.current.state.counts
    expect(c.go).toBe(shortlisted.length)
    expect(c.later).toBe(later.length)
  })
})
