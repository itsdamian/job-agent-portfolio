import { useCallback, useEffect, useRef, useState } from 'react'
import type { Job, TriageStatus } from '../api/types'
import type { SwipeKind } from './useSwipe'

/** Each swipe is exactly one existing triage status (spec R9.4); nothing new reaches the API. */
export const STATUS_FOR: Record<SwipeKind, TriageStatus> = {
  go: 'shortlisted',
  skip: 'dismissed',
  later: 'seen',
}

/** How many of the latest actions can be undone (spec R9.6 suggests 5). */
export const UNDO_DEPTH = 5

export interface Entry {
  /** Unique per action, so a failed action and a later undo of it can be told apart. */
  seq: number
  job: Job
  kind: SwipeKind
  /** The status the job had before this action: what an undo sends back. */
  previous: TriageStatus
}

export interface Counts {
  go: number
  skip: number
  later: number
}

export interface DeckState {
  /** Not decided yet this round, best first. */
  queue: Job[]
  /** Marked "later" this round: they come back in the next round. */
  later: Job[]
  /** Newest last, at most UNDO_DEPTH long. */
  history: Entry[]
  counts: Counts
  /** This round's candidates, in the order they were added. */
  shortlisted: Job[]
  round: number
  roundTotal: number
  /** Where each job stood in the list it was loaded from, to put it back in the right place. */
  rank: Readonly<Record<number, number>>
  nextSeq: number
  /**
   * The action that currently decides each job. A request that fails may only roll back the action
   * it belongs to, and only while that action is still the live one (an undo, or a newer action on
   * the same job, has taken its place). It is kept here, not looked up in the undo history, because
   * the history is short and a dismissed job is in no other list.
   */
  live: Readonly<Record<number, Entry>>
}

export type DeckAction =
  | { type: 'reset'; jobs: readonly Job[] }
  | { type: 'act'; kind: SwipeKind }
  /**
   * Put a job back. With `seq` (a failed request) only if that action is still the live one for
   * the job; without it (an undo) always. A no-op when the job is already back.
   */
  | { type: 'restore'; jobId: number; seq?: number }
  /** Take a restored job out again (its undo failed on the server). */
  | { type: 'reapply'; entry: Entry }
  | { type: 'nextRound' }

const EMPTY_COUNTS: Counts = { go: 0, skip: 0, later: 0 }

export function initDeck(jobs: readonly Job[]): DeckState {
  const rank: Record<number, number> = {}
  jobs.forEach((job, index) => {
    rank[job.id] = index
  })
  return {
    queue: [...jobs],
    later: [],
    history: [],
    counts: EMPTY_COUNTS,
    shortlisted: [],
    round: 1,
    roundTotal: jobs.length,
    rank,
    nextSeq: 1,
    live: {},
  }
}

function insertByRank(list: readonly Job[], job: Job, rank: DeckState['rank']): Job[] {
  if (list.some((j) => j.id === job.id)) return [...list]
  const at = rank[job.id] ?? Number.MAX_SAFE_INTEGER
  const index = list.findIndex((j) => (rank[j.id] ?? Number.MAX_SAFE_INTEGER) > at)
  const copy = [...list]
  copy.splice(index === -1 ? copy.length : index, 0, job)
  return copy
}

function without(list: readonly Job[], jobId: number): Job[] {
  return list.filter((j) => j.id !== jobId)
}

function bump(counts: Counts, kind: SwipeKind, by: 1 | -1): Counts {
  return { ...counts, [kind]: Math.max(0, counts[kind] + by) }
}

/** Where a job's action is recorded, so it can be taken back out. */
function leave(state: DeckState, entry: Entry): DeckState {
  return {
    ...state,
    later: entry.kind === 'later' ? without(state.later, entry.job.id) : state.later,
    shortlisted: entry.kind === 'go' ? without(state.shortlisted, entry.job.id) : state.shortlisted,
    counts: bump(state.counts, entry.kind, -1),
    history: state.history.filter((h) => h.seq !== entry.seq),
  }
}

export function deckReducer(state: DeckState, action: DeckAction): DeckState {
  switch (action.type) {
    case 'reset':
      return initDeck(action.jobs)

    case 'act': {
      const job = state.queue[0]
      if (!job) return state
      const entry: Entry = { seq: state.nextSeq, job, kind: action.kind, previous: job.triage_status }
      const history = [...state.history, entry].slice(-UNDO_DEPTH)
      return {
        ...state,
        queue: state.queue.slice(1),
        later: action.kind === 'later' ? [...state.later, job] : state.later,
        shortlisted: action.kind === 'go' ? [...state.shortlisted, job] : state.shortlisted,
        counts: bump(state.counts, action.kind, 1),
        history,
        nextSeq: state.nextSeq + 1,
        live: { ...state.live, [job.id]: entry },
      }
    }

    case 'restore': {
      if (state.queue.some((j) => j.id === action.jobId)) return state
      const current = state.live[action.jobId]
      // A failed request for an action that an undo or a newer action has replaced: nothing to do.
      if (action.seq !== undefined && current?.seq !== action.seq) return state
      if (!current) return state
      const { [action.jobId]: _gone, ...live } = state.live
      const left = leave({ ...state, live }, current)
      return { ...left, queue: insertByRank(left.queue, current.job, state.rank) }
    }

    case 'reapply': {
      const { entry } = action
      if (!state.queue.some((j) => j.id === entry.job.id)) return state
      return {
        ...state,
        queue: without(state.queue, entry.job.id),
        later: entry.kind === 'later' ? [...state.later, entry.job] : state.later,
        shortlisted: entry.kind === 'go' ? [...state.shortlisted, entry.job] : state.shortlisted,
        counts: bump(state.counts, entry.kind, 1),
        history: [...state.history, entry].slice(-UNDO_DEPTH),
        live: { ...state.live, [entry.job.id]: entry },
      }
    }

    case 'nextRound': {
      if (state.later.length === 0) return state
      const queue = [...state.later].sort(
        (a, b) => (state.rank[a.id] ?? 0) - (state.rank[b.id] ?? 0),
      )
      return {
        ...state,
        queue,
        later: [],
        history: [],
        live: {},
        counts: EMPTY_COUNTS,
        shortlisted: [],
        round: state.round + 1,
        roundTotal: queue.length,
      }
    }
  }
}

export interface DeckError {
  message: string
  /** Put the same action back on the card that is on top now, if it is still the same job. */
  retry: (() => void) | null
}

export interface DeckApi {
  setTriage: (id: number, status: TriageStatus) => Promise<unknown>
}

/**
 * The deck: the queue of cards, the undo stack and the requests that keep the server in step.
 *
 * The state changes at once (the card flies away); the request follows. Requests for the SAME job
 * go out strictly one after another, so a swipe and its undo can never arrive out of order. A
 * request that fails puts the job back, so what is on screen is what is stored.
 */
export function useDeck(initialJobs: readonly Job[], api: DeckApi) {
  // The reducer runs synchronously on a ref, so several actions in the same tick (a key held
  // down, two quick swipes) each see the state the previous one left.
  const [state, setState] = useState<DeckState>(() => initDeck(initialJobs))
  const ref = useRef<DeckState>(state)
  const [error, setError] = useState<DeckError | null>(null)
  const chains = useRef(new Map<number, Promise<void>>())
  const failedActs = useRef(new Set<number>())
  const apiRef = useRef(api)
  const actRef = useRef<(kind: SwipeKind) => void>(() => {})
  useEffect(() => {
    apiRef.current = api
  })

  const apply = useCallback((action: DeckAction) => {
    ref.current = deckReducer(ref.current, action)
    setState(ref.current)
  }, [])

  const enqueue = useCallback((jobId: number, task: () => Promise<void>) => {
    const previous = chains.current.get(jobId) ?? Promise.resolve()
    const next = previous.then(task, task).finally(() => {
      if (chains.current.get(jobId) === next) chains.current.delete(jobId)
    })
    chains.current.set(jobId, next)
  }, [])

  const act = useCallback(
    (kind: SwipeKind) => {
      const job = ref.current.queue[0]
      if (!job) return
      setError(null) // a new action answers the last failure
      apply({ type: 'act', kind })
      const entry = ref.current.history.at(-1) as Entry
      enqueue(job.id, async () => {
        try {
          await apiRef.current.setTriage(job.id, STATUS_FOR[kind])
        } catch {
          failedActs.current.add(entry.seq)
          apply({ type: 'restore', jobId: job.id, seq: entry.seq })
          setError({
            message: '無法儲存這個動作，職缺已回到原位。',
            retry: () => {
              if (ref.current.queue[0]?.id === job.id) actRef.current(kind)
            },
          })
        }
      })
    },
    [apply, enqueue],
  )
  useEffect(() => {
    actRef.current = act
  }, [act])

  const undo = useCallback(() => {
    const entry = ref.current.history.at(-1)
    if (!entry) return
    setError(null)
    apply({ type: 'restore', jobId: entry.job.id })
    enqueue(entry.job.id, async () => {
      // The action itself never reached the server, so there is nothing to take back.
      if (failedActs.current.has(entry.seq)) return
      try {
        await apiRef.current.setTriage(entry.job.id, entry.previous)
      } catch {
        apply({ type: 'reapply', entry })
        setError({ message: '無法復原，職缺維持原本的決定。', retry: null })
      }
    })
  }, [apply, enqueue])

  const nextRound = useCallback(() => apply({ type: 'nextRound' }), [apply])
  const reset = useCallback((jobs: readonly Job[]) => apply({ type: 'reset', jobs }), [apply])
  const dismissError = useCallback(() => setError(null), [])

  return {
    state,
    current: state.queue[0] ?? null,
    upcoming: state.queue.slice(1, 3),
    done: state.queue.length === 0,
    canUndo: state.history.length > 0,
    error,
    act,
    undo,
    nextRound,
    reset,
    dismissError,
  }
}
