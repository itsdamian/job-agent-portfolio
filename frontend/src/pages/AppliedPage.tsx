import { useEffect, useState } from 'react'
import { fetchApplied } from '../api/client'
import type { AppliedEntry } from '../api/types'
import { hrefFor } from '../hooks/useHashRoute'

const ADVICE: Record<string, string> = {
  apply: '當時的評估：建議投遞',
  apply_as_practice: '當時的評估：建議當練習投遞',
  skip: '當時的評估：建議略過',
}

const day = (iso: string | null) => (iso ? iso.replaceAll('-', '/') : '未填日期')

/**
 * The application history: every job marked applied, with what the AI scored it on the day it was
 * applied. The score is a frozen copy: assessing the posting again later does not change it.
 */
export function AppliedPage() {
  const [entries, setEntries] = useState<AppliedEntry[] | null>(null)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    let current = true
    fetchApplied()
      .then((list) => current && setEntries(list))
      .catch(() => current && setError('無法讀取投遞紀錄，請稍後再試。'))
    return () => {
      current = false
    }
  }, [])

  return (
    <section className="dk-applied" aria-labelledby="dk-applied-title">
      <h1 id="dk-applied-title">投遞紀錄</h1>
      <p className="dk-muted">
        每一筆都記著標記「已投遞」那天 AI 給的分數。之後重新評估，這裡的數字不會變。
      </p>
      {error && (
        <p className="alert" role="alert">
          {error}
        </p>
      )}
      {entries === null && !error && <p>讀取中…</p>}
      {entries && entries.length === 0 && (
        <div className="dk-empty">
          <h2>還沒有投遞紀錄</h2>
          <p className="dk-muted">在候選清單按「標記已投遞」，這裡就會留下當時的 AI 分數。</p>
          <a className="dk-plain-button" href={hrefFor({ name: 'candidates' })}>
            看候選清單
          </a>
        </div>
      )}
      {entries && entries.length > 0 && (
        <ul className="dk-rows">
          {entries.map((e) => {
            const a = e.score?.assessment ?? null
            return (
              <li key={e.posting_id} className="dk-row dk-row-wide" aria-label={`${e.company} ${e.title}`}>
                <span
                  className="dk-row-score"
                  aria-label={a ? `投遞當時的適配度評估 ${a.overall_score} 分` : '投遞當時沒有適配度評估'}
                >
                  {a ? a.overall_score : '—'}
                </span>
                <div>
                  <h2>{e.company}</h2>
                  <div className="dk-muted">
                    {e.title}　{day(e.applied_on)} 投遞
                  </div>
                  <dl className="dk-applied-facts">
                    <div>
                      <dt>初篩分數</dt>
                      <dd>{e.score?.screening_score ?? '無'}</dd>
                    </div>
                    <div>
                      <dt>適配度評估</dt>
                      <dd>
                        {a ? (
                          <>
                            {a.overall_score}
                            <span className="dk-faint">
                              {' '}
                              · {ADVICE[a.recommendation] ?? a.recommendation} · {a.model} ·{' '}
                              {a.assessed_at.slice(0, 10).replaceAll('-', '/')} 評估
                            </span>
                          </>
                        ) : e.score?.assessment_withheld ? (
                          '示範模式不顯示以私人資料產生的評分'
                        ) : (
                          '投遞前沒有做評估'
                        )}
                      </dd>
                    </div>
                    {e.resume_version_id !== null && (
                      <div>
                        <dt>使用的履歷</dt>
                        <dd>快照 #{e.resume_version_id}</dd>
                      </div>
                    )}
                  </dl>
                  {e.note && <p>{e.note}</p>}
                </div>
              </li>
            )
          })}
        </ul>
      )}
    </section>
  )
}
