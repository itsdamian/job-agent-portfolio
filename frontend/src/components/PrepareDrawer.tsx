import { useCallback, useEffect, useRef, useState } from 'react'
import {
  acceptRequirements,
  ApiError,
  fetchPrepare,
  fetchPrepareEstimate,
  startPrepare,
} from '../api/client'
import type { Job, PrepareEstimate, PrepareStatus } from '../api/types'
import { hrefFor } from '../hooks/useHashRoute'

const STEP_LABEL: Record<string, string> = {
  parse: '解析職缺內容',
  assess: '對照你的經歷並評估',
  resume: '產生一頁式履歷',
}
const STATUS_LABEL: Record<string, string> = {
  pending: '等待',
  running: '進行中…',
  ok: '完成',
  skipped: '先前已完成',
  failed: '失敗',
  needs_input: '需要你確認',
}

const usd = (value: string) => `US$${Number(value).toFixed(2)}`

type Gate = {
  kind: 'confirm' | 'budget'
  estimate: string | null
  message: string
  /** What was refused, so "confirm" repeats that and not another action. */
  action: 'start' | 'accept'
}

/**
 * "Prepare application": paste the full job description, see what it may cost, and follow the
 * steps (parse, assess, draft the resume). A run that failed is retried from the failed step.
 * It also tells a person why nothing happens when the daily limit or the confirm threshold is hit.
 */
export function PrepareDrawer({
  job,
  onClose,
  onChanged,
  pollMs = 2000,
}: {
  job: Job
  onClose: () => void
  onChanged: () => void
  pollMs?: number
}) {
  const [status, setStatus] = useState<PrepareStatus | null>(null)
  const [jd, setJd] = useState('')
  const [gate, setGate] = useState<Gate | null>(null)
  const [confirmed, setConfirmed] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [estimate, setEstimate] = useState<PrepareEstimate | null>(null)
  const panel = useRef<HTMLDivElement>(null)

  // Focus goes into the drawer, stays inside it, and returns to where it was when it closes.
  useEffect(() => {
    const before = document.activeElement as HTMLElement | null
    panel.current?.querySelector<HTMLElement>('h2')?.focus()
    return () => {
      // The button that opened the drawer may be gone by now (the row shows its next step instead).
      if (before?.isConnected) before.focus()
      else document.getElementById('main')?.focus()
    }
  }, [])

  useEffect(() => {
    let current = true
    fetchPrepare(job.id)
      .then((s) => current && setStatus(s))
      .catch(() => current && setError('無法讀取準備進度。'))
    return () => {
      current = false
    }
  }, [job.id])

  // Before (re)starting, what it would cost and what the limits would say. Without an answer (an
  // older api) the drawer still works: the api refuses a run that needs confirming.
  const beforeStart = status?.state === 'none' || status?.state === 'failed'
  useEffect(() => {
    if (!beforeStart) return
    let current = true
    fetchPrepareEstimate(job.id)
      .then((e) => current && setEstimate(e))
      .catch(() => current && setEstimate(null))
    return () => {
      current = false
    }
  }, [beforeStart, job.id])
  const needsConfirm = estimate?.outcome === 'needs_confirmation'
  const overBudget = estimate?.outcome === 'over_budget'
  const forecastBlocks = beforeStart && (overBudget || (needsConfirm && !confirmed))

  // While a run is going, ask for its progress; tell the list when it ends.
  const running = status?.state === 'running'
  const [tick, setTick] = useState(0)
  const failures = useRef(0)
  useEffect(() => {
    if (!running) return
    // A failed poll is tried again, a little later each time (up to 8 times the interval).
    const delay = pollMs * Math.min(2 ** failures.current, 8)
    const timer = window.setTimeout(() => {
      fetchPrepare(job.id)
        .then((next) => {
          failures.current = 0
          setError(null)
          setStatus(next)
        })
        .catch(() => {
          failures.current += 1
          setError('讀取進度失敗，會再試一次。')
        })
        .finally(() => setTick((n) => n + 1))
    }, delay)
    return () => window.clearTimeout(timer)
  }, [running, tick, job.id, pollMs])
  const state = status?.state
  useEffect(() => {
    if (state && state !== 'running' && state !== 'none') onChanged()
    // only when a run ends
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [state])

  const explain = useCallback(
    async (e: unknown, action: Gate['action']) => {
      if (e instanceof ApiError) {
        if (e.code === 'needs_confirmation' || e.code === 'over_budget') {
          setConfirmed(false) // consent is for this refusal only, never carried over
          return setGate({
            kind: e.code === 'over_budget' ? 'budget' : 'confirm',
            estimate: e.estimateUsd,
            message: e.message,
            action,
          })
        }
        if (e.code === 'already_running') {
          try {
            return setStatus(await fetchPrepare(job.id))
          } catch {
            return setError('無法讀取準備進度。')
          }
        }
        if (e.code === 'embedding_mismatch') {
          // retrying cannot help: the person has to re-embed on the host first
          return setError(
            '搜尋模型換過了，經歷需要重新計算後才能繼續。請在主機上執行：docker compose exec app jobagent embeddings rebuild --confirm',
          )
        }
        if (e.code === 'no_jd') return setError('請先貼上完整的職缺內容。')
        if (e.code === 'feature_unavailable') return setError(`目前無法使用：${e.message}`)
        if (e.code === 'not_shortlisted') return setError('這個職缺還沒有加入候選。')
      }
      setError('這一步沒有成功，請稍後再試。')
    },
    [job.id],
  )

  async function start(confirm: boolean) {
    setBusy(true)
    setError(null)
    setGate(null)
    try {
      setStatus(await startPrepare(job.id, { jdText: jd.trim() || undefined, confirm }))
    } catch (e) {
      await explain(e, 'start')
    } finally {
      setBusy(false)
    }
  }

  async function acceptAndContinue(confirm: boolean) {
    setBusy(true)
    setError(null)
    setGate(null)
    try {
      await acceptRequirements(job.id, confirm)
      setStatus(await startPrepare(job.id, { confirm }))
    } catch (e) {
      await explain(e, 'accept')
    } finally {
      setBusy(false)
    }
  }

  const needsJd = status?.state === 'none' && job.jd_status !== 'full'
  const failedStep = status?.steps.find((s) => s.status === 'failed')
  const reviewStep = status?.steps.find((s) => s.status === 'needs_input')

  return (
    <div
      className="dk-drawer-backdrop"
      onKeyDown={(e) => {
        if (e.key === 'Escape') onClose()
        if (e.key !== 'Tab' || !panel.current) return
        const focusable = panel.current.querySelectorAll<HTMLElement>(
          'a[href], button:not([disabled]), textarea, input, select, [tabindex="0"]',
        )
        if (focusable.length === 0) return
        const first = focusable[0]
        const last = focusable[focusable.length - 1]
        if (e.shiftKey && document.activeElement === first) {
          e.preventDefault()
          last.focus()
        } else if (!e.shiftKey && document.activeElement === last) {
          e.preventDefault()
          first.focus()
        }
      }}
    >
      <div
        className="dk-drawer"
        role="dialog"
        aria-modal="true"
        aria-labelledby="dk-prep-title"
        ref={panel}
      >
        <div className="dk-drawer-head">
          <div>
            <h2 id="dk-prep-title" tabIndex={-1}>
              準備投遞
            </h2>
            <div className="dk-muted">
              {job.company}　{job.title}
            </div>
          </div>
          <button type="button" onClick={onClose} aria-label="關閉">
            ✕
          </button>
        </div>

        <ol className="dk-steps" aria-label="準備的步驟">
          {(status?.steps.length
            ? status.steps
            : [{ step: 'parse' }, { step: 'assess' }, { step: 'resume' }].map((s) => ({
                ...s,
                status: 'pending',
                error: null,
              }))
          ).map((step) => (
            <li key={step.step} data-status={step.status}>
              <span>{STEP_LABEL[step.step] ?? step.step}</span>
              <span className="dk-muted">{STATUS_LABEL[step.status] ?? step.status}</span>
            </li>
          ))}
        </ol>

        {needsJd && (
          <label className="dk-field">
            完整職缺內容
            <textarea
              rows={8}
              value={jd}
              onChange={(e) => setJd(e.target.value)}
              placeholder="通知信通常只有摘要；貼上職缺頁面的完整內容後才能解析。"
            />
          </label>
        )}

        {beforeStart && estimate && (
          <div className="dk-estimate" aria-label="這次的預估">
            <p>
              這次預估最多約 <b>{usd(estimate.estimate_usd)}</b>（約{' '}
              {estimate.estimate_tokens.toLocaleString('en-US')} tokens）。
              {estimate.steps.length < 3 && '只算還沒完成的步驟。'}實際通常更少。
            </p>
            <p className="dk-muted">
              今天已用 {usd(estimate.spent_usd)} / {usd(estimate.budget_usd)}
            </p>
            <div
              className="dk-progress"
              role="progressbar"
              aria-label="今天已用的額度"
              aria-valuemin={0}
              aria-valuemax={Number(estimate.budget_usd)}
              aria-valuenow={Number(estimate.spent_usd)}
            >
              <i
                style={{
                  width: `${Math.min(100, (Number(estimate.spent_usd) / Number(estimate.budget_usd || 1)) * 100)}%`,
                }}
              />
            </div>
            {overBudget && (
              <p role="alert">
                這次預估會超過今天的上限（剩 {usd(estimate.remaining_usd)}），所以不能開始。
              </p>
            )}
            {needsConfirm && (
              <label className="dk-inline">
                <input
                  type="checkbox"
                  checked={confirmed}
                  onChange={(e) => setConfirmed(e.target.checked)}
                />
                <span>
                  今天已準備 {estimate.run_number - 1} 筆，這是第 {estimate.run_number}{' '}
                  筆，我確認要繼續
                  <span className="dk-faint">
                    （每多一筆都需要你確認一次；超過每日上限仍會被擋下）
                  </span>
                </span>
              </label>
            )}
          </div>
        )}
        {status && status.state === 'running' && Number(status.estimate_usd) > 0 && (
          <p className="dk-muted">這次預估最多約 {usd(status.estimate_usd)}（實際通常更少）。</p>
        )}

        {gate && (
          <div className="dk-gate" role="alert">
            <p>
              {gate.kind === 'budget' ? '超過今天的上限，沒有開始。' : '需要你確認再開始。'}
              {gate.estimate && `預估最多約 ${usd(gate.estimate)}。`}
            </p>
            <p className="dk-muted">{gate.message}</p>
            {gate.kind === 'confirm' && (
              <label className="dk-inline">
                <input
                  type="checkbox"
                  checked={confirmed}
                  onChange={(e) => setConfirmed(e.target.checked)}
                />
                我知道今天已經準備過多筆，這一筆也要繼續
              </label>
            )}
          </div>
        )}
        {error && (
          <p className="dk-error" role="alert">
            {error}
          </p>
        )}
        {failedStep && (
          <p className="dk-error" role="alert">
            {STEP_LABEL[failedStep.step]}失敗：{failedStep.error ?? '未知原因'}
          </p>
        )}
        {reviewStep && (
          <p role="status">
            職缺內容裡有幾條需求需要你看過，確認後才會繼續評估。確認後會以已確認的需求評估。
          </p>
        )}

        <div className="dk-drawer-actions">
          <button type="button" onClick={onClose}>
            {status?.state === 'done' ? '關閉' : '取消'}
          </button>
          {(status === null || status.state === 'none') && (
            <button
              type="button"
              className="dk-primary"
              disabled={busy || forecastBlocks || (needsJd && !jd.trim())}
              onClick={() => void start(needsConfirm && confirmed)}
            >
              開始準備投遞{estimate && !overBudget ? `（約 ${usd(estimate.estimate_usd)}）` : ''}
            </button>
          )}
          {gate?.kind === 'confirm' && (
            <button
              type="button"
              className="dk-primary"
              disabled={busy || !confirmed}
              onClick={() =>
                void (gate.action === 'accept' ? acceptAndContinue(true) : start(true))
              }
            >
              確認並{gate.action === 'accept' ? '繼續' : '開始'}
            </button>
          )}
          {status?.state === 'failed' && !gate && (
            <button
              type="button"
              className="dk-primary"
              disabled={busy || forecastBlocks}
              onClick={() => void start(needsConfirm && confirmed)}
            >
              從失敗的那一步重試
            </button>
          )}
          {status?.state === 'needs_input' && (
            <button
              type="button"
              className="dk-primary"
              disabled={busy}
              onClick={() => void acceptAndContinue(false)}
            >
              確認需求並繼續
            </button>
          )}
          {status?.state === 'done' && status.resume_version_id !== null && (
            <a
              className="dk-primary-link"
              href={hrefFor({
                name: 'review',
                id: job.id,
                resumeId: status.resume_version_id,
              })}
            >
              預覽並核准
            </a>
          )}
        </div>
      </div>
    </div>
  )
}
