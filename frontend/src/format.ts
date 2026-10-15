import type { Job, ParserAlert } from './api/types'

/** The link to the original posting, only if it is a plain http(s) URL (alert mail is not trusted). */
export function safeHttpUrl(url: string | null): string | null {
  if (!url) return null
  try {
    const parsed = new URL(url)
    return parsed.protocol === 'http:' || parsed.protocol === 'https:' ? parsed.href : null
  } catch {
    return null
  }
}

const TAIPEI_TIME = new Intl.DateTimeFormat('en-GB', {
  timeZone: 'Asia/Taipei',
  month: '2-digit',
  day: '2-digit',
  hour: '2-digit',
  minute: '2-digit',
  hourCycle: 'h23',
})

/** "10/14 09:05" in Taipei time, whatever the browser's own zone is. */
export function formatTime(iso: string | null): string {
  if (!iso) return '—'
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return '—'
  const part = (type: string) => TAIPEI_TIME.formatToParts(date).find((p) => p.type === type)?.value
  return `${part('month')}/${part('day')} ${part('hour')}:${part('minute')}`
}

export type SortKey = 'score' | 'newest'

/** Jobs not screened yet (no score) go last when sorting by score. Does not change the input. */
export function sortJobs(jobs: Job[], key: SortKey): Job[] {
  const byNewest = (a: Job, b: Job) =>
    b.first_seen_at.localeCompare(a.first_seen_at) || b.id - a.id
  const copy = [...jobs]
  if (key === 'newest') return copy.sort(byNewest)
  return copy.sort((a, b) => {
    const sa = a.screening?.score ?? -1
    const sb = b.screening?.score ?? -1
    return sb - sa || byNewest(a, b)
  })
}

export function describeParserAlert(alert: ParserAlert): string {
  const { failed, total, rate } = alert
  if (typeof failed === 'number' && typeof total === 'number') {
    const percent = typeof rate === 'number' ? `（${Math.round(rate * 100)}%）` : ''
    return `今天 ${total} 筆職缺中有 ${failed} 筆解析失敗${percent}，來源信件格式可能改版了。`
  }
  return '今天有不少職缺解析失敗，來源信件格式可能改版了。'
}
