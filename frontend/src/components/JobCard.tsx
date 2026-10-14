import { safeHttpUrl, formatTime } from '../format'
import type { Job, TriageStatus } from '../api/types'

const STATUS_LABEL: Record<TriageStatus, string> = {
  new: '新',
  seen: '已看',
  shortlisted: '候選',
  dismissed: '已略過',
}

interface Props {
  job: Job
  busy: boolean
  error: string | null
  onTriage: (job: Job, status: TriageStatus) => void
}

export function JobCard({ job, busy, error, onTriage }: Props) {
  const link = safeHttpUrl(job.url)
  const screening = job.screening
  const filtered = screening !== null && !screening.hard_filter_passed
  const button = (status: TriageStatus, label: string) => (
    <button
      type="button"
      onClick={() => onTriage(job, status)}
      disabled={busy || job.triage_status === status}
    >
      {label}
    </button>
  )

  return (
    <li
      className={`job job-${job.triage_status}${filtered ? ' job-filtered' : ''}`}
      aria-label={`${job.company} ${job.title}`}
    >
      <div className="job-head">
        <span className="score" title="初篩分數">
          {screening ? screening.score : '—'}
        </span>
        <div className="job-title">
          <h3>{job.title}</h3>
          <p>
            {job.company}
            {job.location ? ` · ${job.location}` : ''}
            {job.salary_text ? ` · ${job.salary_text}` : ''}
          </p>
        </div>
        <span className={`status status-${job.triage_status}`}>
          {STATUS_LABEL[job.triage_status]}
        </span>
      </div>

      {filtered && (
        <p className="filtered-note">
          被過濾：{screening.hard_filter_reasons.join('、') || '未符合硬性條件'}
        </p>
      )}
      {screening?.reason && <p className="reason">{screening.reason}</p>}
      {screening && screening.matched_items.length > 0 && (
        <ul className="matched" aria-label="相關經歷">
          {screening.matched_items.map((item) => (
            <li key={item.id}>
              {item.org ?? item.kind}
              {item.tags.length > 0 ? `：${item.tags.join(', ')}` : ''}
            </li>
          ))}
        </ul>
      )}
      <p className="meta">
        {job.source} · 首次出現 {formatTime(job.first_seen_at)}
        {job.seen_count > 1 ? ` · 出現 ${job.seen_count} 次` : ''}
      </p>

      <div className="actions">
        {link ? (
          <a href={link} target="_blank" rel="noopener noreferrer">
            開啟原始連結
          </a>
        ) : (
          <span className="no-link">沒有可用連結</span>
        )}
        {button('seen', '標為已看')}
        {button('shortlisted', '加入候選')}
        {button('dismissed', '略過')}
      </div>
      {error && (
        <p className="row-error" role="alert">
          {error}
        </p>
      )}
    </li>
  )
}
