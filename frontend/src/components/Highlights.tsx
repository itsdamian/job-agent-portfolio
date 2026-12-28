import { useState } from 'react'
import type { Job } from '../api/types'
import { highlightTags } from './highlightTags'

/** A long list pushes the location and salary off a phone's screen; the rest is one tap away. */
const TAGS_SHOWN = 6

/**
 * The top of a card: a score stub and what the job asks of you, using only fields the list already
 * has (no extra call, no model). The stub is one colour whatever the score, so colour never reads
 * as advice (spec R9.12); only a hard filter turns it red.
 */
export function Highlights({ job }: { job: Job }) {
  const screening = job.screening
  const filtered = screening !== null && !screening.hard_filter_passed
  const tags = highlightTags(job)
  // the posting whose tags are all shown: the next card starts collapsed again
  const [expanded, setExpanded] = useState<number | null>(null)
  const shown = expanded === job.id ? tags : tags.slice(0, TAGS_SHOWN)
  const hidden = tags.length - shown.length

  return (
    <>
      <div className={`dk-stub${filtered ? ' dk-stub-filtered' : ''}`} data-swipe-up>
        <div className="dk-score" aria-hidden="true">
          {screening ? screening.score : '—'}
          {screening && <small>分</small>}
        </div>
        <div>
          <span className="dk-stub-label">初篩理由</span>
          <div className="dk-reason">
            {screening === null
              ? '這筆職缺還沒有初篩分數。'
              : (screening.reason ?? '沒有初篩理由。')}
          </div>
        </div>
      </div>
      <div className="dk-perf" aria-hidden="true" />
      <div className="dk-body">
        {filtered && (
          <div className="dk-filtered-note">
            <b>已被過濾：</b>
            {screening.hard_filter_reasons.join('、') || '未符合硬性條件'}
          </div>
        )}
        <div>
          <h2 className="dk-company">{job.company}</h2>
          <div className="dk-role">{job.title}</div>
        </div>
        {tags.length > 0 && (
          <div>
            <div className="dk-tag-title">命中你的經歷</div>
            <ul className="dk-tags" aria-label="命中你的經歷">
              {shown.map((tag) => (
                <li key={tag} className="dk-chip dk-chip-hit">
                  {tag}
                </li>
              ))}
              {hidden > 0 && (
                <li>
                  <button
                    type="button"
                    className="dk-chip dk-chip-more"
                    aria-label={`顯示另外 ${hidden} 個標籤`}
                    onClick={() => setExpanded(job.id)}
                  >
                    +{hidden}
                  </button>
                </li>
              )}
            </ul>
          </div>
        )}
        <dl className="dk-facts">
          <div>
            <dt>地點</dt>
            <dd>{job.location ?? '未提供'}</dd>
          </div>
          <div className="dk-fact-wide">
            <dt>薪資</dt>
            <dd>{job.salary_text ?? '未提供'}</dd>
          </div>
          <div>
            <dt>來源</dt>
            <dd>{job.source}</dd>
          </div>
          <div>
            <dt>出現次數</dt>
            <dd>{job.seen_count} 次</dd>
          </div>
        </dl>
      </div>
    </>
  )
}
