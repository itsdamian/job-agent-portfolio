import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
  type RefObject,
} from 'react'
import { ApiError, fetchJobs, setTriage } from '../api/client'
import type { Job, JobList, TriageStatus } from '../api/types'
import { IngestPanel } from '../components/IngestPanel'
import { SwipeCard } from '../components/SwipeCard'
import { sortJobs, safeHttpUrl } from '../format'
import { useDeck } from '../hooks/useDeck'
import { useFilters, type Filters } from '../hooks/filtersContext'
import { hrefFor } from '../hooks/useHashRoute'
import { useMediaQuery } from '../hooks/useMediaQuery'
import { useReducedMotion } from '../hooks/useReducedMotion'
import type { SwipeKind } from '../hooks/useSwipe'

/** How long a card takes to leave, and how long the next one takes to rise (matches the CSS). */
export const EXIT_MS = 270
const ENTER_MS = 300

const RESULT: Record<SwipeKind, string> = {
  go: '已加入候選',
  skip: '已略過',
  later: '已標為稍後看',
}

/** The deck is the jobs nobody has decided on: new ones, and the ones set aside for later. */
function undecided(list: JobList): Job[] {
  return sortJobs(
    list.jobs.filter((j) => j.triage_status === 'new' || j.triage_status === 'seen'),
    'score',
  )
}

/**
 * Saves still on their way to the api. A new list is only fetched once they have all landed, so it
 * cannot show a card that was just decided (a filter changed, an import finished mid-swipe).
 */
type Writes = Set<Promise<unknown>>

function useJobFeed(filters: Filters, writes: RefObject<Writes>) {
  // The list and the request it answers belong together: the deck is keyed by this, not by the
  // filters, so changing a filter keeps the current deck until the new list has really arrived.
  const [loaded, setLoaded] = useState<{ list: JobList; version: string } | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [reload, setReload] = useState(0)
  const { days, includeFiltered, minScore } = filters
  const requested = `${days}-${includeFiltered}-${minScore}-${reload}`
  // True from the moment a new list is asked for until it has arrived (it waits for pending saves).
  const replacing = useRef(false)

  useEffect(() => {
    let current = true
    replacing.current = true
    Promise.allSettled([...(writes.current ?? [])])
      .then(() => fetchJobs({ days, includeFiltered, includeDismissed: false, minScore }))
      .then((list) => {
        if (!current) return
        replacing.current = false
        setLoaded({ list, version: requested })
        setError(null)
      })
      .catch((e: unknown) => {
        if (!current) return
        replacing.current = false
        setError(
          e instanceof ApiError && e.status === 401
            ? '需要登入：API 拒絕了這個請求（401）。'
            : '無法讀取職缺清單，請稍後再試。',
        )
      })
    return () => {
      current = false
    }
  }, [days, includeFiltered, minScore, reload, requested, writes])

  const refresh = useCallback(() => setReload((n) => n + 1), [])
  return {
    data: loaded?.list ?? null,
    error,
    refresh,
    version: loaded?.version ?? requested,
    replacing,
  }
}

export function DeckPage({
  pollMs,
  startTimeoutMs,
}: {
  pollMs?: number
  startTimeoutMs?: number
}) {
  const { filters, setFilters } = useFilters()
  const writes = useRef<Writes>(new Set())
  const { data, error, refresh, version, replacing } = useJobFeed(filters, writes)
  const currentVersion = useRef(version)  // the deck on screen
  useEffect(() => {
    currentVersion.current = version
  })
  const [lost, setLost] = useState(false)

  /** Every save goes through here, so a list fetch can wait for it and a lost failure is not silent. */
  const saveIn = useCallback(
    (issuedIn: string) =>
      (id: number, status: TriageStatus): Promise<unknown> => {
        const request = setTriage(id, status)
        const settled = request.then(
          () => undefined,
          () => undefined,
        )
        writes.current.add(settled)
        void settled.finally(() => writes.current.delete(settled))
        request.catch(() => {
          // The deck that sent it is gone, or is about to be replaced by a newer list: either way
          // its own notice would vanish with it, so the page says it.
          if (currentVersion.current !== issuedIn || replacing.current) setLost(true)
        })
        return request
      },
    [replacing],
  )
  const save = useMemo(() => saveIn(version), [saveIn, version])

  const filterBar = (
    <DeckFilters filters={filters} setFilters={setFilters} hidden={data?.filtered_out ?? 0} />
  )

  return (
    <div className="dk-page">
      <IngestPanel onFinished={refresh} pollMs={pollMs} startTimeoutMs={startTimeoutMs} />
      {lost && (
        <p className="dk-error" role="alert">
          <span>有一個動作沒有儲存成功，這張職缺已回到清單。</span>
          <button type="button" onClick={() => setLost(false)} aria-label="關閉提示">
            關閉
          </button>
        </p>
      )}
      {error && (
        <p className="alert" role="alert">
          {error}{' '}
          <button type="button" onClick={refresh}>
            重試
          </button>
        </p>
      )}
      {data === null && !error && <p>讀取中…</p>}
      {data && (
        <Deck
          // A new list (other filters, a finished import) starts a new deck.
          key={version}
          jobs={undecided(data)}
          filteredOut={data.filtered_out}
          minScore={filters.minScore}
          save={save}
          filterBar={filterBar}
          onShowFiltered={() => setFilters({ includeFiltered: true })}
        />
      )}
    </div>
  )
}

function DeckFilters({
  filters,
  setFilters,
  hidden,
}: {
  filters: Filters
  setFilters: (patch: Partial<Filters>) => void
  /** How many jobs the filters are holding back right now. */
  hidden: number
}) {
  // On a wide screen the options sit beside the view switch and cannot be closed; on a phone they
  // fold away, because open they would push the card off the screen. The window can change size.
  const wide = useMediaQuery('(min-width: 900px)')
  const [open, setOpen] = useState(false)
  return (
    <div className="dk-filters">
      <nav className="dk-seg" aria-label="顯示方式">
        <a href={hrefFor({ name: 'deck' })} aria-current="page">
          卡片
        </a>
        <a href={hrefFor({ name: 'list' })}>清單</a>
      </nav>
      <details
        className="dk-filter-box"
        open={wide || open}
        onToggle={(e) => {
          if (!wide) setOpen((e.currentTarget as HTMLDetailsElement).open)
        }}
      >
        <summary>篩選{hidden > 0 ? `（已隱藏 ${hidden} 張）` : ''}</summary>
        <div className="dk-filter-body">
          <div className="dk-seg" role="group" aria-label="時間範圍">
            <button
              type="button"
              aria-pressed={filters.days === 1}
              onClick={() => setFilters({ days: 1 })}
            >
              24 小時
            </button>
            <button
              type="button"
              aria-pressed={filters.days === 7}
              onClick={() => setFilters({ days: 7 })}
            >
              7 天
            </button>
          </div>
          <label className="dk-inline">
            最低分數
            <select
              value={filters.minScore}
              onChange={(e) => setFilters({ minScore: Number(e.target.value) })}
            >
              <option value={0}>不限</option>
              <option value={60}>60 以上</option>
              <option value={80}>80 以上</option>
            </select>
          </label>
          <label className="dk-inline">
            <input
              type="checkbox"
              checked={filters.includeFiltered}
              onChange={(e) => setFilters({ includeFiltered: e.target.checked })}
            />
            顯示被過濾的
          </label>
        </div>
      </details>
    </div>
  )
}

function Deck({
  jobs,
  filteredOut,
  minScore,
  save,
  filterBar,
  onShowFiltered,
}: {
  jobs: Job[]
  filteredOut: number
  minScore: number
  save: (id: number, status: TriageStatus) => Promise<unknown>
  filterBar: ReactNode
  onShowFiltered: () => void
}) {
  const api = useMemo(() => ({ setTriage: save }), [save])
  const deck = useDeck(jobs, api)
  const reduced = useReducedMotion()
  const [leaving, setLeaving] = useState<SwipeKind | null>(null)
  const [entering, setEntering] = useState(false)
  const [announcement, setAnnouncement] = useState('')
  const summaryTitle = useRef<HTMLHeadingElement>(null)

  // The handlers below are read by the keyboard listener, which is attached once: keep them current.
  const latest = useRef({ deck, reduced, leaving })
  useEffect(() => {
    latest.current = { deck, reduced, leaving }
  })
  /** One key pressed while a card is leaving waits its turn instead of being lost. */
  const waiting = useRef<SwipeKind | null>(null)

  const commit = useCallback((kind: SwipeKind) => {
    const { deck: d, reduced: still } = latest.current
    const job = d.current
    if (!job) return
    d.act(kind)
    setLeaving(null)
    setEntering(!still)
    setAnnouncement(`${RESULT[kind]}：${job.company}。還剩 ${d.state.queue.length - 1} 張`)
  }, [])

  const exitTimer = useRef<number | undefined>(undefined)
  const request = useCallback(
    (kind: SwipeKind) => {
      const { deck: d, reduced: still, leaving: busy } = latest.current
      if (!d.current) return
      if (busy) {
        waiting.current = kind
        return
      }
      if (still) {
        commit(kind)
        return
      }
      setLeaving(kind)
      exitTimer.current = window.setTimeout(() => commit(kind), EXIT_MS)
    },
    [commit],
  )
  // A key that waited for the card to leave is applied once the next card is on screen (not on a
  // timer: only then does "the top card" name the right job).
  useEffect(() => {
    if (leaving !== null || !deck.current || waiting.current === null) return
    const kind = waiting.current
    waiting.current = null
    request(kind)
  }, [leaving, deck.current?.id, deck, request])

  // Leaving the page while a card is still flying: the person decided, so the decision is saved.
  useEffect(
    () => () => {
      window.clearTimeout(exitTimer.current)
      const { deck: d, leaving: kind } = latest.current
      if (kind && d.current) d.act(kind)
    },
    [],
  )

  useEffect(() => {
    if (!entering) return
    const timer = window.setTimeout(() => setEntering(false), ENTER_MS)
    return () => window.clearTimeout(timer)
  }, [entering])

  const undo = useCallback(() => {
    const { deck: d, leaving: busy } = latest.current
    if (busy || !d.canUndo) return
    const last = d.state.history.at(-1)
    d.undo()
    setEntering(!latest.current.reduced)
    if (last) setAnnouncement(`已復原：${last.job.company}`)
  }, [])

  const openLink = useCallback(() => {
    const url = safeHttpUrl(latest.current.deck.current?.url ?? null)
    if (url) window.open(url, '_blank', 'noopener,noreferrer')
  }, [])

  useEffect(() => {
    function onKey(event: KeyboardEvent) {
      // Leave browser shortcuts (Alt+Left, Ctrl+Z, Cmd+O) and held keys alone.
      if (event.altKey || event.ctrlKey || event.metaKey || event.shiftKey || event.repeat) return
      const target = event.target
      if (target instanceof Element && target.closest('input, textarea, select, [role="dialog"]'))
        return
      switch (event.key) {
        case 'ArrowRight':
          event.preventDefault()
          request('go')
          break
        case 'ArrowLeft':
          event.preventDefault()
          request('skip')
          break
        case 'ArrowUp':
          event.preventDefault()
          request('later')
          break
        case 'z':
        case 'Z':
          undo()
          break
        case 'o':
        case 'O':
          openLink()
          break
      }
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [request, undo, openLink])

  const { state } = deck
  const current = deck.current

  // The last card is gone: the page changes, so the focus follows (it would otherwise be lost).
  const hadCard = useRef(current !== null)
  useEffect(() => {
    if (current === null && hadCard.current) summaryTitle.current?.focus()
    hadCard.current = current !== null
  }, [current])

  const link = safeHttpUrl(current?.url ?? null)
  const done = state.roundTotal - state.queue.length
  const hiddenNote =
    filteredOut > 0 ? (
      <p className="dk-faint">
        另有 {filteredOut} 張被過濾{' '}
        <button type="button" onClick={onShowFiltered}>
          顯示
        </button>
      </p>
    ) : null

  const errorBar = deck.error && (
    <p className="dk-error" role="alert">
      <span>{deck.error.message}</span>
      {deck.error.retry && (
        <button type="button" onClick={deck.error.retry}>
          重試
        </button>
      )}
      <button type="button" onClick={deck.dismissError} aria-label="關閉提示">
        關閉
      </button>
    </p>
  )

  let content: ReactNode
  if (state.roundTotal === 0) {
    const narrowed = minScore > 0
    content = (
      <>
        {filterBar}
        <div className="dk-empty">
          <h1 ref={summaryTitle} tabIndex={-1}>
            {narrowed ? '目前的篩選條件下沒有職缺' : '這段時間沒有新職缺'}
          </h1>
          <p className="dk-muted">
            {narrowed
              ? '調低最低分數，或改看 7 天。'
              : '昨晚的通知信裡沒有新的職缺，或都和之前重複了。每天早上會自動再匯入一次。'}
          </p>
          <a className="dk-plain-button" href={hrefFor({ name: 'candidates' })}>
            看候選清單
          </a>
          {hiddenNote}
        </div>
      </>
    )
  } else if (!current) {
    const later = state.later.length
    content = (
      <>
        {filterBar}
        <section className="dk-summary" aria-labelledby="dk-summary-title">
          <h1 id="dk-summary-title" ref={summaryTitle} tabIndex={-1}>
            {state.round > 1 ? '這一輪也看完了' : '今天的職缺看完了'}
          </h1>
          <p className="dk-muted">沒有決定的職缺，明天仍會出現在今日清單。</p>
          <ul className="dk-counts" aria-label="這一輪的結果">
            <li className="dk-count dk-count-go">
              <b>{state.counts.go}</b>
              <span>加入候選</span>
            </li>
            <li className="dk-count dk-count-skip">
              <b>{state.counts.skip}</b>
              <span>略過</span>
            </li>
            <li className="dk-count dk-count-later">
              <b>{state.counts.later}</b>
              <span>稍後看</span>
            </li>
          </ul>
          <div className="dk-buttons">
            {later > 0 && (
              <button type="button" onClick={deck.nextRound}>
                再看一輪稍後看的 {later} 張
              </button>
            )}
            {deck.canUndo && (
              <button type="button" onClick={undo}>
                復原上一步
              </button>
            )}
            <a className="dk-primary-link" href={hrefFor({ name: 'candidates' })}>
              看候選清單
            </a>
          </div>
          {state.shortlisted.length > 0 && (
            <>
              <h2>這一輪加入的候選</h2>
              <ul className="dk-rows">
                {state.shortlisted.map((job) => (
                  <li key={job.id} className="dk-row">
                    <span className="dk-row-score">{job.screening?.score ?? '—'}</span>
                    <span>
                      <b>{job.company}</b>
                      <br />
                      {job.title}
                    </span>
                  </li>
                ))}
              </ul>
            </>
          )}
          {errorBar}
          {hiddenNote}
        </section>
      </>
    )
  } else {
    content = (
      <section className="dk-deck" aria-label="今日職缺卡片">
        <div className="dk-head">
          <h1>今日職缺</h1>
          <span className="dk-muted">
            還剩 <b>{state.queue.length}</b> 張
            {state.later.length > 0 ? `（稍後看 ${state.later.length}）` : ''}
          </span>
        </div>
        {filterBar}
        <div
          className="dk-progress"
          role="progressbar"
          aria-label="本輪進度"
          aria-valuemin={0}
          aria-valuemax={state.roundTotal}
          aria-valuenow={done}
        >
          <i style={{ width: `${(done / state.roundTotal) * 100}%` }} />
        </div>
        {errorBar}
        <div className="dk-stage">
          <div className="dk-side dk-side-left" aria-hidden="true">
            <b>鍵盤</b>
            <span>
              <kbd>←</kbd> 略過
            </span>
            <span>
              <kbd>↑</kbd> 稍後看
            </span>
            <span>
              <kbd>→</kbd> 加入候選
            </span>
          </div>
          <div className="dk-zone">
            {deck.upcoming[1] && <div className="dk-under dk-under-2" aria-hidden="true" />}
            {deck.upcoming[0] && (
              <div className={`dk-under${leaving ? ' dk-under-rise' : ''}`} aria-hidden="true" />
            )}
            <SwipeCard
              key={current.id}
              job={current}
              leaving={leaving}
              entering={entering}
              shaking={deck.error !== null} // a failed save brought the card back
              reducedMotion={reduced}
              onCommit={request}
            />
          </div>
          <div className="dk-side" aria-hidden="true">
            <b>其他</b>
            <span>
              <kbd>Z</kbd> 復原上一步
            </span>
            <span>
              <kbd>O</kbd> 開啟原始連結
            </span>
            <p>橫向拖過三分之一寬度才會生效，沒超過會彈回。往上滑要從上方的分數區開始拖。</p>
          </div>
        </div>
        <div className="dk-actions" role="group" aria-label="對這張職缺的動作">
          <button type="button" className="dk-act dk-act-skip" onClick={() => request('skip')}>
            略過<small>往左滑 ←</small>
          </button>
          <button type="button" className="dk-act dk-act-later" onClick={() => request('later')}>
            稍後看<small>往上滑 ↑</small>
          </button>
          <button type="button" className="dk-act dk-act-go" onClick={() => request('go')}>
            加入候選<small>往右滑 →</small>
          </button>
        </div>
        <div className="dk-buttons">
          <button type="button" onClick={undo} disabled={!deck.canUndo}>
            復原上一步
          </button>
          {link ? (
            <a className="dk-plain-button" href={link} target="_blank" rel="noopener noreferrer">
              開啟原始連結
            </a>
          ) : (
            <span className="dk-faint">沒有可用連結</span>
          )}
        </div>
        {hiddenNote}
      </section>
    )
  }

  return (
    <>
      {content}
      {/* One live region for the whole deck: it is already on the page when a result is announced,
          and it survives the change from the cards to the summary. */}
      <div className="dk-sr" role="status" aria-live="polite">
        {announcement}
      </div>
    </>
  )
}
