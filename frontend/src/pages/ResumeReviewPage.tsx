import { useEffect, useState } from 'react'
import {
  ApiError,
  approveResume,
  editResume,
  fetchFile,
  fetchResume,
  fetchSnapshots,
  previewPath,
  rewriteResume,
  saveBlob,
  snapshotPath,
} from '../api/client'
import type { ResumeContent, ResumeRun, Snapshot } from '../api/types'
import { hrefFor } from '../hooks/useHashRoute'

const usd = (value: string) => `US$${Number(value).toFixed(2)}`
type Gate = {
  action: 'edit' | 'rewrite'
  kind: 'confirm' | 'budget'
  estimate: string | null
}

/** A PDF fetched with the Authorization header and shown from a blob URL (no token in an address). */
function usePdfUrl(path: string | null, version: number) {
  // What was fetched, and for which request: a result for an older request is simply not shown.
  const key = `${path}#${version}`
  const [got, setGot] = useState<{ key: string; url: string | null }>({
    key: '',
    url: null,
  })
  useEffect(() => {
    if (!path) return
    let current = true
    let made: string | null = null
    fetchFile(path)
      .then(({ blob }) => {
        if (!current) return
        made = URL.createObjectURL(blob)
        setGot({ key, url: made })
      })
      .catch(() => current && setGot({ key, url: null }))
    return () => {
      current = false
      if (made) URL.revokeObjectURL(made)
    }
  }, [path, version, key])
  const settled = got.key === key
  return { url: settled ? got.url : null, failed: settled && got.url === null }
}

function clone(content: ResumeContent): ResumeContent {
  return JSON.parse(JSON.stringify(content)) as ResumeContent
}

/**
 * Review a drafted resume: the PDF as it will be, every sentence with the experience it comes from,
 * the checks, and the choices: approve, edit, or ask for a rewrite. An approved resume is a snapshot
 * that can be downloaded.
 */
export function ResumeReviewPage({ postingId, resumeId }: { postingId: number; resumeId: number }) {
  const [run, setRun] = useState<ResumeRun | null>(null)
  const [snapshots, setSnapshots] = useState<Snapshot[]>([])
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [version, setVersion] = useState(0)
  const [editing, setEditing] = useState<ResumeContent | null>(null)
  const [note, setNote] = useState('')
  const [gate, setGate] = useState<Gate | null>(null)
  const [confirmed, setConfirmed] = useState(false)
  const [downloadError, setDownloadError] = useState<string | null>(null)

  const approved = run?.status === 'approved'
  useEffect(() => {
    let current = true
    fetchResume(postingId, resumeId)
      .then(async (next) => {
        if (!current) return
        setRun(next)
        if (next.status === 'approved') {
          const list = await fetchSnapshots(postingId).catch(() => [])
          if (current) setSnapshots(list)
        }
      })
      .catch(() => current && setError('無法讀取這份履歷。'))
    return () => {
      current = false
    }
  }, [postingId, resumeId])

  const pdf = usePdfUrl(
    run && run.content
      ? approved
        ? snapshotPath(resumeId, 'pdf')
        : previewPath(postingId, resumeId)
      : null,
    version,
  )

  async function act(name: 'approve' | 'edit' | 'rewrite', confirm = false) {
    setBusy(true)
    setError(null)
    setGate(null)
    try {
      const next =
        name === 'approve'
          ? await approveResume(postingId, resumeId)
          : name === 'edit' && editing
            ? await editResume(postingId, resumeId, editing, confirm)
            : await rewriteResume(postingId, resumeId, note, confirm)
      setRun(next)
      setVersion((v) => v + 1)
      setConfirmed(false)
      if (name === 'edit') setEditing(null)
      if (name === 'rewrite') setNote('')
      if (next.status === 'approved') {
        // the approval is done; a failure to list the versions must not look like it failed
        setSnapshots(await fetchSnapshots(postingId).catch(() => []))
      }
    } catch (e) {
      if (
        e instanceof ApiError &&
        (e.code === 'needs_confirmation' || e.code === 'over_budget') &&
        name !== 'approve'
      ) {
        setConfirmed(false) // consent is for this refusal only
        setGate({
          action: name,
          kind: e.code === 'over_budget' ? 'budget' : 'confirm',
          estimate: e.estimateUsd,
        })
      } else if (e instanceof ApiError && e.message && e.status === 409) {
        setError(e.message)
      } else {
        setError('這一步沒有成功，請稍後再試。')
      }
    } finally {
      setBusy(false)
    }
  }

  async function download(kind: 'pdf' | 'docx' | 'source', extension: string) {
    setDownloadError(null)
    try {
      const { blob, filename } = await fetchFile(snapshotPath(resumeId, kind))
      saveBlob(blob, filename ?? `resume-${resumeId}${extension}`)
    } catch {
      setDownloadError('下載失敗，請稍後再試。')
    }
  }

  if (error && !run) {
    return (
      <section className="dk-review-page">
        <h1>履歷</h1>
        <p className="alert" role="alert">
          {error}
        </p>
        <a href={hrefFor({ name: 'candidates' })}>回到候選清單</a>
      </section>
    )
  }
  if (!run) return <p>讀取中…</p>

  const blocks = run.findings.filter((f) => f.level === 'block')
  const warnings = run.findings.filter((f) => f.level === 'warn')
  const bullets = run.content?.experience.flatMap((e) => e.bullets) ?? []

  return (
    <section className="dk-review-page" aria-labelledby="dk-review-title">
      <p>
        <a href={hrefFor({ name: 'candidates' })}>← 候選清單</a>
      </p>
      <h1 id="dk-review-title">
        {approved ? '履歷快照' : '核准履歷'} #{run.resume_id}
      </h1>

      {run.status === 'failed' && (
        <p className="dk-error" role="alert">
          這份履歷沒有產生成功：{run.failure ?? '未知原因'}
          。回到候選清單可以重新準備。
        </p>
      )}
      {run.status === 'approving' && (
        <p className="dk-error" role="alert">
          核准已確認，但快照還沒做好（可能是儲存失敗）。再按一次「核准並產生快照」重試。
        </p>
      )}
      {(run.status === 'working' || (!run.content && run.status !== 'failed')) && (
        <p role="status">
          這份履歷還在產生中，或還沒有內容。稍後重新整理，或回到候選清單重新準備。
        </p>
      )}
      {run.notice && <p role="status">{run.notice}</p>}
      {error && (
        <p className="dk-error" role="alert">
          {error}
        </p>
      )}

      {run.content && (
        <div className="dk-review">
          <div>
            {pdf.url && <iframe className="dk-preview" title="履歷預覽（PDF）" src={pdf.url} />}
            {!pdf.url && !pdf.failed && <p>載入預覽中…</p>}
            {pdf.failed && <p role="alert">無法載入 PDF 預覽。</p>}
            <p className="dk-faint">
              「恰好一頁」與缺字檢查以 PDF 為準；DOCX 的版面由 Word 或其他軟體決定，不保證一頁。
              {run.layout && `（目前 ${run.layout.pages} 頁）`}
            </p>
          </div>

          <div className="dk-panel-stack">
            <div className="dk-panel">
              <h2>驗證報告</h2>
              {blocks.length === 0 && warnings.length === 0 && <p>全部檢查通過。</p>}
              {blocks.length > 0 && (
                <ul aria-label="阻擋核准的問題">
                  {blocks.map((f, i) => (
                    <li key={`b${i}`} className="dk-finding" data-level="block">
                      {f.bullet_index !== null && `第 ${f.bullet_index + 1} 句：`}
                      {f.message}
                    </li>
                  ))}
                </ul>
              )}
              {warnings.length > 0 && (
                <ul aria-label="提醒">
                  {warnings.map((f, i) => (
                    <li key={`w${i}`} className="dk-finding" data-level="warn">
                      {f.message}
                    </li>
                  ))}
                </ul>
              )}
              <p className="dk-faint">
                姓名、聯絡方式與學歷來自你的個人資料，不由模型改寫，也不能在這裡改。
              </p>
            </div>

            <div className="dk-panel">
              <h2>每一句的來源</h2>
              <ol>
                {bullets.map((b, i) => (
                  <li key={i}>
                    {b.text}
                    <div>
                      {b.source_item_ids.map((id) => (
                        <span key={id} className="dk-src">
                          {id}
                        </span>
                      ))}
                    </div>
                  </li>
                ))}
              </ol>
            </div>

            {!approved && run.status !== 'failed' && (
              <div className="dk-panel">
                <h2>你的決定</h2>
                {gate && (
                  <div className="dk-gate" role="alert">
                    <p>
                      {gate.kind === 'budget' ? '超過今天的上限，沒有執行。' : '需要你確認再執行。'}
                      {gate.estimate && `預估最多約 ${usd(gate.estimate)}。`}
                    </p>
                    {gate.kind === 'confirm' && (
                      <>
                        <label className="dk-inline">
                          <input
                            type="checkbox"
                            checked={confirmed}
                            onChange={(e) => setConfirmed(e.target.checked)}
                          />
                          我知道今天已經用過多次，這次也要繼續
                        </label>
                        <button
                          type="button"
                          disabled={busy || !confirmed}
                          onClick={() => void act(gate.action, true)}
                        >
                          確認並繼續
                        </button>
                      </>
                    )}
                  </div>
                )}

                {editing ? (
                  <form
                    className="dk-editor"
                    aria-label="編輯履歷內容"
                    onSubmit={(e) => {
                      e.preventDefault()
                      void act('edit')
                    }}
                  >
                    <label>
                      標語
                      <input
                        value={editing.headline ?? ''}
                        onChange={(e) =>
                          setEditing({
                            ...editing,
                            headline: e.target.value || null,
                          })
                        }
                      />
                    </label>
                    <label>
                      技能（用逗號分隔）
                      <input
                        value={editing.skills.join(', ')}
                        onChange={(e) =>
                          setEditing({
                            ...editing,
                            skills: e.target.value
                              .split(/[,，]/)
                              .map((x) => x.trim())
                              .filter(Boolean),
                          })
                        }
                      />
                    </label>
                    {editing.experience.map((entry, ei) =>
                      entry.bullets.map((b, bi) => (
                        <label key={`${ei}-${bi}`}>
                          {entry.title}　第 {bi + 1} 句
                          <textarea
                            rows={2}
                            value={b.text}
                            onChange={(e) => {
                              const next = clone(editing)
                              next.experience[ei].bullets[bi].text = e.target.value
                              setEditing(next)
                            }}
                          />
                        </label>
                      )),
                    )}
                    <p className="dk-faint">
                      儲存後會重新檢查：加了來源裡沒有的數字或技術，就不能核准。
                    </p>
                    <div className="dk-buttons">
                      <button type="submit" disabled={busy}>
                        儲存並重新檢查
                      </button>
                      <button type="button" onClick={() => setEditing(null)}>
                        取消編輯
                      </button>
                    </div>
                  </form>
                ) : (
                  <div className="dk-buttons">
                    <button
                      type="button"
                      onClick={() => setEditing(clone(run.content as ResumeContent))}
                    >
                      編輯內容
                    </button>
                  </div>
                )}

                <label className="dk-field">
                  要求重寫（選填：想怎麼改）
                  <input value={note} maxLength={500} onChange={(e) => setNote(e.target.value)} />
                </label>
                <div className="dk-buttons">
                  <button type="button" disabled={busy} onClick={() => void act('rewrite')}>
                    要求重寫
                  </button>
                  <button
                    type="button"
                    className="dk-primary"
                    disabled={busy || !run.can_approve}
                    onClick={() => void act('approve')}
                  >
                    核准並產生快照
                  </button>
                </div>
                {!run.can_approve && run.status !== 'approving' && (
                  <p className="dk-faint">
                    有阻擋的問題或版面不合時不能核准。編輯或重寫後會重新檢查。
                  </p>
                )}
              </div>
            )}

            {approved && (
              <div className="dk-panel">
                <h2>下載</h2>
                <div className="dk-buttons">
                  <button type="button" onClick={() => void download('pdf', '.pdf')}>
                    下載 PDF
                  </button>
                  <button type="button" onClick={() => void download('docx', '.docx')}>
                    下載 DOCX
                  </button>
                  <button type="button" onClick={() => void download('source', '.source.json')}>
                    下載來源紀錄
                  </button>
                </div>
                {downloadError && (
                  <p className="dk-error" role="alert">
                    {downloadError}
                  </p>
                )}
                <p className="dk-faint">
                  來源紀錄是 JSON：用到的經歷條目與雜湊、職缺內容雜湊、模型與驗證結果、成本。
                </p>
                <p className="dk-muted">這次花費 {usd(run.cost_usd)}。</p>
              </div>
            )}

            {approved && snapshots.length > 1 && (
              <div className="dk-panel">
                <h2>這個職缺的所有版本</h2>
                <ul>
                  {snapshots.map((s) => (
                    <li key={s.id}>
                      {s.id === resumeId ? (
                        <b>快照 #{s.id}（目前）</b>
                      ) : (
                        <a
                          href={hrefFor({
                            name: 'review',
                            id: postingId,
                            resumeId: s.id,
                          })}
                        >
                          快照 #{s.id}
                        </a>
                      )}
                      　{s.approved_at.slice(0, 10).replaceAll('-', '/')}　{s.model ?? ''}　
                      {usd(s.cost_usd)}
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </div>
        </div>
      )}
    </section>
  )
}
