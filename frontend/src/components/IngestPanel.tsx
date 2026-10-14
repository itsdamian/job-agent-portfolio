import { useCallback, useEffect, useRef, useState } from 'react'
import { ApiError, fetchIngestStatus, startIngest } from '../api/client'
import type { IngestStatus } from '../api/types'
import { describeParserAlert, formatTime } from '../format'

interface Props {
  /** Called when an import that was running has finished, so the list can reload. */
  onFinished: () => void
  pollMs?: number
  /** How long to wait for a started import to show up in the status before giving up. */
  startTimeoutMs?: number
}

/** The import the page just asked for: the last run id before it (null: none) and when. */
interface Waiting {
  after: number | null
  since: number
}

export function IngestPanel({ onFinished, pollMs = 3000, startTimeoutMs = 60_000 }: Props) {
  const [status, setStatus] = useState<IngestStatus | null>(null)
  const [loadError, setLoadError] = useState(false)
  const [notice, setNotice] = useState<string | null>(null)
  // The run row appears a moment after POST /api/ingest/run: keep polling until it does, but
  // not forever (the background thread can be refused or fail before it records a run).
  const [waiting, setWaiting] = useState<Waiting | undefined>(undefined)
  const wasRunning = useRef(false)
  const finished = useRef(onFinished)
  useEffect(() => {
    finished.current = onFinished
  })

  const refresh = useCallback(async () => {
    try {
      const next = await fetchIngestStatus()
      setStatus(next)
      setLoadError(false)
      const newRun = waiting !== undefined && (next.last_run?.id ?? null) !== waiting.after
      // An import that finished between two polls is never seen running: a new run id with
      // running=false is enough.
      const justFinished = (wasRunning.current || newRun) && !next.running
      if (waiting !== undefined) {
        if (next.running || newRun) {
          setWaiting(undefined)
        } else if (Date.now() - waiting.since >= startTimeoutMs) {
          setWaiting(undefined)
          setNotice('沒有開始匯入，請稍後再試。')
        }
      }
      if (justFinished) finished.current()
      wasRunning.current = next.running
    } catch {
      setLoadError(true)
    }
  }, [waiting, startTimeoutMs])

  const running = status?.running === true || waiting !== undefined
  useEffect(() => {
    const delay = loadError ? 10_000 : status === null ? 0 : running ? pollMs : 60_000
    const timer = setTimeout(() => void refresh(), delay)
    return () => clearTimeout(timer)
  }, [refresh, status, loadError, running, pollMs])

  async function run() {
    setNotice(null)
    try {
      await startIngest()
      setWaiting({ after: status?.last_run?.id ?? null, since: Date.now() })
    } catch (error) {
      if (error instanceof ApiError && error.status === 409) {
        setNotice('已經有一個匯入正在進行。')
      } else {
        setNotice('無法開始匯入，請稍後再試。')
      }
    }
    void refresh()
  }

  return (
    <section className="ingest" aria-label="匯入狀態">
      {status?.needs_reauth && (
        <p className="alert alert-reauth" role="alert">
          Gmail 需要重新授權：請在主機上執行 <code>jobagent gmail auth</code>，完成後再匯入。
        </p>
      )}
      {status?.parser_alert && (
        <p className="alert alert-parser" role="alert">
          {describeParserAlert(status.parser_alert)}
        </p>
      )}
      <p className="ingest-line">
        {status === null
          ? loadError
            ? '無法讀取匯入狀態。'
            : '讀取匯入狀態…'
          : running
            ? '匯入進行中…'
            : `上次成功匯入：${formatTime(status.last_success_at)}`}
        {status?.last_run && !running && status.last_run.status === 'succeeded'
          ? `（新增 ${status.last_run.new_jobs} 筆）`
          : ''}
        <button type="button" onClick={() => void run()} disabled={running}>
          立即匯入
        </button>
      </p>
      {loadError && status !== null && <p className="muted">匯入狀態暫時讀不到，稍後會再試。</p>}
      {notice && <p role="status">{notice}</p>}
    </section>
  )
}
