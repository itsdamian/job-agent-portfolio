import { useCallback, useEffect, useState } from 'react'
import {
  ApiError,
  fetchApplied,
  fetchFile,
  fetchJobs,
  fetchPrepare,
  fetchSnapshots,
  putApplication,
  saveBlob,
  setTriage,
  ZIP_PATH,
} from '../api/client'
import type { AppliedEntry, Job, PrepareStatus, Snapshot } from '../api/types'
import { PrepareDrawer } from '../components/PrepareDrawer'
import { featureOf, useCapabilities } from '../hooks/capabilitiesContext'
import { hrefFor } from '../hooks/useHashRoute'
import { highlightTags } from '../components/highlightTags'
import { safeHttpUrl, sortJobs } from '../format'

/**
 * The jobs set aside as candidates. For now this is the candidates of the last 7 days (what the
 * list endpoint returns); the all-time list, the progress per job and "prepare application" come
 * with the prepare flow (tasks P5 and P7-6..P7-9).
 */
/** Today's date where the person is (not UTC: after midnight in Taipei UTC is still yesterday). */
const today = () => {
  const now = new Date()
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`
}

/** Marks a candidate as applied (or back): the AI score of today is kept with the record. */
function MarkApplied({
  job,
  applied,
  onChanged,
}: {
  job: Job
  applied: AppliedEntry | undefined
  onChanged: () => void
}) {
  const [open, setOpen] = useState(false)
  const [date, setDate] = useState(today())
  const [note, setNote] = useState('')
  const [saving, setSaving] = useState(false)
  const [failed, setFailed] = useState<string | null>(null)

  async function save(status: 'applied' | 'preparing') {
    setSaving(true)
    setFailed(null)
    try {
      await putApplication(job.id, {
        status,
        applied_on: status === 'applied' ? date : null,
        note: note.trim() || null,
      })
      setOpen(false)
      onChanged()
    } catch (e) {
      // the server's reason when it gave one (a date it does not accept, for instance)
      setFailed(e instanceof ApiError && e.status === 422 ? e.message : '儲存失敗，請再試一次。')
    } finally {
      setSaving(false)
    }
  }

  if (applied) {
    return (
      <>
        <span className="dk-chip">已投遞 {(applied.applied_on ?? '').replaceAll('-', '/')}</span>
        <button type="button" disabled={saving} onClick={() => void save('preparing')}>
          改回未投遞
        </button>
        {failed && <span role="alert">{failed}</span>}
      </>
    )
  }
  if (!open) {
    return (
      <button type="button" onClick={() => setOpen(true)}>
        標記已投遞
      </button>
    )
  }
  return (
    <form
      className="dk-inline-form"
      aria-label={`標記 ${job.company} 為已投遞`}
      onSubmit={(e) => {
        e.preventDefault()
        void save('applied')
      }}
    >
      <label>
        投遞日期
        <input type="date" value={date} max={today()} onChange={(e) => setDate(e.target.value)} />
      </label>
      <label>
        備註
        <input value={note} maxLength={2000} onChange={(e) => setNote(e.target.value)} />
      </label>
      <p className="dk-faint">系統不會替你送出應徵；這只是你自己的紀錄，並記下今天的 AI 分數。</p>
      <div className="dk-buttons">
        <button type="submit" disabled={saving}>
          儲存紀錄
        </button>
        <button type="button" onClick={() => setOpen(false)}>
          取消
        </button>
      </div>
      {failed && <p role="alert">{failed}</p>}
    </form>
  )
}

interface Progress {
  prepare: PrepareStatus | null
  snapshots: Snapshot[]
}

/** Where a candidate stands in "prepare application", in words. */
function progressChip(p: Progress | undefined): string | null {
  if (!p) return null
  if (p.snapshots.length > 0) return '履歷已核准'
  if (p.prepare?.state === 'done') return '履歷已產生，待核准'
  if (p.prepare?.state === 'running') return '準備中'
  if (p.prepare?.state === 'failed') return '準備失敗，可重試'
  if (p.prepare?.state === 'needs_input') return '需求待你確認'
  return null
}

export function CandidatesPage() {
  const [jobs, setJobs] = useState<Job[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState<ReadonlySet<number>>(new Set())
  const [rowErrors, setRowErrors] = useState<Record<number, string>>({})
  const [removed, setRemoved] = useState<Job | null>(null)
  const [applied, setApplied] = useState<Record<number, AppliedEntry>>({})
  const [progress, setProgress] = useState<Record<number, Progress>>({})
  const [drawer, setDrawer] = useState<Job | null>(null)
  const [minScore, setMinScore] = useState(0)
  const [zipMessage, setZipMessage] = useState<string | null>(null)
  const shown = jobs?.filter((j) => (j.screening?.score ?? 0) >= minScore) ?? null
  const { capabilities } = useCapabilities()
  const resumeFeature = featureOf(capabilities, 'resume_generation')
  const canPrepare = resumeFeature === null || resumeFeature.status === 'available'

  const loadProgress = useCallback((jobId: number) => {
    return Promise.allSettled([fetchPrepare(jobId), fetchSnapshots(jobId)]).then(([p, s]) =>
      setProgress((all) => ({
        ...all,
        [jobId]: {
          prepare: p.status === 'fulfilled' ? p.value : null,
          snapshots: s.status === 'fulfilled' ? s.value : [],
        },
      })),
    )
  }, [])

  async function exportAll() {
    setZipMessage(null)
    try {
      const { blob, filename } = await fetchFile(ZIP_PATH)
      saveBlob(blob, filename ?? 'resumes.zip')
    } catch (e) {
      setZipMessage(
        e instanceof ApiError && e.code === 'no_snapshots'
          ? '還沒有已核准的履歷可以匯出。'
          : '匯出失敗，請稍後再試。',
      )
    }
  }
  const loadApplied = () =>
    fetchApplied()
      .then((list) => setApplied(Object.fromEntries(list.map((e) => [e.posting_id, e]))))
      .catch(() => {}) // the marks are extra: the list works without them

  useEffect(() => {
    void loadApplied()
  }, [])

  useEffect(() => {
    let current = true
    fetchJobs({ days: 7, includeFiltered: true, includeDismissed: false })
      .then((list) => {
        if (!current) return
        const shortlisted = sortJobs(
          list.jobs.filter((j) => j.triage_status === 'shortlisted'),
          'score',
        )
        setJobs(shortlisted)
        shortlisted.forEach((j) => void loadProgress(j.id))
      })
      .catch(() => current && setError('無法讀取候選清單，請稍後再試。'))
    return () => {
      current = false
    }
  }, [loadProgress])

  async function change(job: Job, status: 'dismissed' | 'shortlisted') {
    setBusy((ids) => new Set(ids).add(job.id))
    setRowErrors(({ [job.id]: _dropped, ...rest }) => rest)
    try {
      await setTriage(job.id, status)
      if (status === 'dismissed') {
        setJobs((list) => list?.filter((j) => j.id !== job.id) ?? list)
        setRemoved(job)
      } else {
        setJobs((list) => sortJobs([...(list ?? []), job], 'score'))
        setRemoved(null)
      }
    } catch {
      setRowErrors((errors) => ({
        ...errors,
        [job.id]: '更新失敗，請再試一次。',
      }))
    } finally {
      setBusy((ids) => {
        const next = new Set(ids)
        next.delete(job.id)
        return next
      })
    }
  }

  return (
    <section className="dk-candidates" aria-labelledby="dk-cand-title">
      <h1 id="dk-cand-title">候選清單</h1>
      <p className="dk-muted">最近 7 天加入候選的職缺。</p>
      <label className="dk-inline">
        最低分數
        <select value={minScore} onChange={(e) => setMinScore(Number(e.target.value))}>
          <option value={0}>不限</option>
          <option value={60}>60 以上</option>
          <option value={80}>80 以上</option>
        </select>
      </label>
      <div className="dk-buttons">
        <button type="button" onClick={() => void exportAll()}>
          匯出全部（zip）
        </button>
        {zipMessage && <span role="status">{zipMessage}</span>}
      </div>
      {error && (
        <p className="alert" role="alert">
          {error}
        </p>
      )}
      {removed && (
        <p className="dk-error" role="status">
          <span>已移出候選，「{removed.company}」改為略過。</span>
          <button type="button" onClick={() => void change(removed, 'shortlisted')}>
            復原
          </button>
        </p>
      )}
      {jobs === null && !error && <p>讀取中…</p>}
      {jobs && shown && shown.length === 0 && jobs.length > 0 && (
        <p className="dk-muted">沒有達到這個分數的候選；把最低分數調低就會看到。</p>
      )}
      {jobs && jobs.length === 0 && (
        <div className="dk-empty">
          <h2>還沒有候選職缺</h2>
          <p className="dk-muted">在今日職缺往右滑，或按「加入候選」，職缺就會出現在這裡。</p>
        </div>
      )}
      {shown && shown.length > 0 && (
        <ul className="dk-rows">
          {shown.map((job) => {
            const link = safeHttpUrl(job.url)
            return (
              <li
                key={job.id}
                className="dk-row dk-row-wide"
                aria-label={`${job.company} ${job.title}`}
              >
                <span className="dk-row-score" aria-label={`分數 ${job.screening?.score ?? '無'}`}>
                  {job.screening?.score ?? '—'}
                </span>
                <div>
                  <h2>{job.company}</h2>
                  <div className="dk-muted">{job.title}</div>
                  {job.screening?.reason && <p>{job.screening.reason}</p>}
                  <ul className="dk-tags">
                    {highlightTags(job).map((tag) => (
                      <li key={tag} className="dk-chip dk-chip-hit">
                        {tag}
                      </li>
                    ))}
                  </ul>
                  {progressChip(progress[job.id]) && (
                    <span className="dk-chip">{progressChip(progress[job.id])}</span>
                  )}
                  <div className="dk-buttons">
                    {progress[job.id]?.snapshots[0] ? (
                      <a
                        className="dk-primary-link"
                        href={hrefFor({
                          name: 'review',
                          id: job.id,
                          resumeId: progress[job.id].snapshots[0].id,
                        })}
                      >
                        看快照與下載
                      </a>
                    ) : progress[job.id]?.prepare?.state === 'done' &&
                      progress[job.id]?.prepare?.resume_version_id ? (
                      <a
                        className="dk-primary-link"
                        href={hrefFor({
                          name: 'review',
                          id: job.id,
                          resumeId: progress[job.id].prepare!.resume_version_id!,
                        })}
                      >
                        預覽並核准
                      </a>
                    ) : (
                      <button
                        type="button"
                        className="dk-primary"
                        disabled={!canPrepare}
                        aria-describedby={canPrepare ? undefined : `dk-why-${job.id}`}
                        onClick={() => setDrawer(job)}
                      >
                        {progress[job.id]?.prepare?.state === 'failed' ? '重試準備' : '準備投遞'}
                      </button>
                    )}
                    {!canPrepare && (
                      <span id={`dk-why-${job.id}`} className="dk-faint">
                        {resumeFeature?.detail || '需要設定 API key 才能準備投遞'}
                      </span>
                    )}
                    {link && (
                      <a href={link} target="_blank" rel="noopener noreferrer">
                        原始連結
                      </a>
                    )}
                    <MarkApplied
                      job={job}
                      applied={applied[job.id]}
                      onChanged={() => void loadApplied()}
                    />
                    <button
                      type="button"
                      className="dk-danger"
                      disabled={busy.has(job.id)}
                      onClick={() => void change(job, 'dismissed')}
                    >
                      移出候選
                    </button>
                  </div>
                  {rowErrors[job.id] && (
                    <p className="row-error" role="alert">
                      {rowErrors[job.id]}
                    </p>
                  )}
                </div>
              </li>
            )
          })}
        </ul>
      )}
      {drawer && (
        <PrepareDrawer
          job={drawer}
          onClose={() => setDrawer(null)}
          onChanged={() => void loadProgress(drawer.id)}
        />
      )}
    </section>
  )
}
