import { useCallback, useEffect, useMemo, useState } from 'react'
import { ApiError, fetchJobs, setTriage } from '../api/client'
import type { Job, JobList, TriageStatus } from '../api/types'
import { IngestPanel } from '../components/IngestPanel'
import { JobCard } from '../components/JobCard'
import { sortJobs, type SortKey } from '../format'
import { useFilters } from '../hooks/filtersContext'
import { hrefFor } from '../hooks/useHashRoute'

export function DailyListPage({
  pollMs,
  startTimeoutMs,
}: {
  pollMs?: number
  startTimeoutMs?: number
}) {
  const { filters, setFilters } = useFilters()
  const { days, includeFiltered, includeDismissed, minScore } = filters
  const setDays = (value: 1 | 7) => setFilters({ days: value })
  const setIncludeFiltered = (value: boolean) => setFilters({ includeFiltered: value })
  const setIncludeDismissed = (value: boolean) => setFilters({ includeDismissed: value })
  const [sort, setSort] = useState<SortKey>('score')
  const [data, setData] = useState<JobList | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [reload, setReload] = useState(0)
  const [busy, setBusy] = useState<ReadonlySet<number>>(new Set())
  const [rowErrors, setRowErrors] = useState<Record<number, string>>({})

  useEffect(() => {
    let current = true
    fetchJobs({ days, includeFiltered, includeDismissed, minScore })
      .then((list) => {
        if (!current) return
        setData(list)
        setError(null)
      })
      .catch((e: unknown) => {
        if (!current) return
        setError(
          e instanceof ApiError && e.status === 401
            ? '需要登入：API 拒絕了這個請求（401）。'
            : '無法讀取職缺清單，請稍後再試。',
        )
      })
    return () => {
      current = false
    }
  }, [days, includeFiltered, includeDismissed, minScore, reload])

  const refresh = useCallback(() => setReload((n) => n + 1), [])

  async function triage(job: Job, status: TriageStatus) {
    setBusy((ids) => new Set(ids).add(job.id))
    setRowErrors(({ [job.id]: _dropped, ...rest }) => rest)
    try {
      const updated = await setTriage(job.id, status)
      setData((list) => {
        if (!list) return list
        const jobs = list.jobs.flatMap((j) => {
          if (j.id !== updated.id) return [j]
          return updated.triage_status === 'dismissed' && !includeDismissed ? [] : [updated]
        })
        return { ...list, jobs, count: jobs.length }
      })
    } catch {
      setRowErrors((errors) => ({ ...errors, [job.id]: '更新失敗，請再試一次。' }))
    } finally {
      setBusy((ids) => {
        const next = new Set(ids)
        next.delete(job.id)
        return next
      })
    }
  }

  const jobs = useMemo(() => (data ? sortJobs(data.jobs, sort) : []), [data, sort])

  return (
    <div className="page">
      <h1>每日職缺清單</h1>
      <nav className="dk-seg" aria-label="顯示方式">
        <a href={hrefFor({ name: 'deck' })}>卡片</a>
        <a href={hrefFor({ name: 'list' })} aria-current="page">
          清單
        </a>
      </nav>
      <IngestPanel onFinished={refresh} pollMs={pollMs} startTimeoutMs={startTimeoutMs} />

      <div className="controls">
        <div role="group" aria-label="時間範圍">
          <button type="button" aria-pressed={days === 1} onClick={() => setDays(1)}>
            24 小時
          </button>
          <button type="button" aria-pressed={days === 7} onClick={() => setDays(7)}>
            7 天
          </button>
        </div>
        <label>
          排序
          <select value={sort} onChange={(e) => setSort(e.target.value as SortKey)}>
            <option value="score">分數高到低</option>
            <option value="newest">最新優先</option>
          </select>
        </label>
        <label>
          最低分數
          <select
            value={minScore}
            onChange={(e) => setFilters({ minScore: Number(e.target.value) })}
          >
            <option value={0}>不限</option>
            <option value={60}>60 以上</option>
            <option value={80}>80 以上</option>
          </select>
        </label>
        <label>
          <input
            type="checkbox"
            checked={includeFiltered}
            onChange={(e) => setIncludeFiltered(e.target.checked)}
          />
          顯示被過濾的職缺
        </label>
        <label>
          <input
            type="checkbox"
            checked={includeDismissed}
            onChange={(e) => setIncludeDismissed(e.target.checked)}
          />
          顯示已略過
        </label>
      </div>

      {error && (
        <p className="alert" role="alert">
          {error}
        </p>
      )}
      {data === null && !error && <p>讀取中…</p>}
      {data && (
        <>
          <p className="summary" aria-live="polite">
            {data.count} 筆職缺
            {data.filtered_out > 0 && (
              <>
                ，另有 {data.filtered_out} 筆被過濾{' '}
                <button type="button" onClick={() => setIncludeFiltered(true)}>
                  顯示
                </button>
              </>
            )}
          </p>
          {jobs.length === 0 ? (
            <p className="empty">這段時間沒有新職缺。</p>
          ) : (
            <>
              <h2 className="dk-sr">職缺</h2>
              <ul className="jobs">
              {jobs.map((job) => (
                <JobCard
                  key={job.id}
                  job={job}
                  busy={busy.has(job.id)}
                  error={rowErrors[job.id] ?? null}
                  onTriage={(j, s) => void triage(j, s)}
                />
              ))}
              </ul>
            </>
          )}
        </>
      )}
    </div>
  )
}
