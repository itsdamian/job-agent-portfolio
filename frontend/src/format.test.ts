import { describe, expect, it } from 'vitest'
import type { Job } from './api/types'
import { describeParserAlert, formatTime, safeHttpUrl, sortJobs } from './format'

function job(id: number, score: number | null, seen: string): Job {
  return {
    id,
    source: 'linkedin',
    url: null,
    company: 'Co',
    title: `Job ${id}`,
    location: null,
    salary_text: null,
    first_seen_at: seen,
    seen_count: 1,
    triage_status: 'new',
    jd_status: 'none',
    jd_parse_status: 'none',
    screening:
      score === null
        ? null
        : { score, reason: null, hard_filter_passed: true, hard_filter_reasons: [], matched_items: [] },
  }
}

describe('safeHttpUrl', () => {
  it.each([
    ['https://example.com/jobs/1', 'https://example.com/jobs/1'],
    ['http://example.com/a?b=1', 'http://example.com/a?b=1'],
  ])('keeps %s', (input, expected) => {
    expect(safeHttpUrl(input)).toBe(expected)
  })

  it.each([
    'javascript:alert(1)',
    'JaVaScRiPt:alert(1)',
    'data:text/html,<script>1</script>',
    'file:///etc/passwd',
    'not a url',
    '',
    null,
  ])('refuses %s', (input) => {
    expect(safeHttpUrl(input)).toBeNull()
  })
})

describe('formatTime', () => {
  it('shows Taipei time whatever the browser zone is', () => {
    expect(formatTime('2026-10-14T22:41:00Z')).toBe('10/15 06:41')
    expect(formatTime('2026-10-14T01:05:00Z')).toBe('10/14 09:05')
    expect(formatTime('2026-10-14T16:00:00Z')).toBe('10/15 00:00') // midnight is 00, not 24
  })

  it('shows a dash for missing or unreadable times', () => {
    expect(formatTime(null)).toBe('—')
    expect(formatTime('yesterday')).toBe('—')
  })
})

describe('sortJobs', () => {
  const jobs = [
    job(1, 50, '2026-10-14T01:00:00Z'),
    job(2, null, '2026-10-14T05:00:00Z'),
    job(3, 90, '2026-10-14T02:00:00Z'),
    job(4, 90, '2026-10-14T04:00:00Z'),
  ]

  it('puts the best score first, newer first on ties, unscreened last', () => {
    expect(sortJobs(jobs, 'score').map((j) => j.id)).toEqual([4, 3, 1, 2])
  })

  it('sorts by newest first', () => {
    expect(sortJobs(jobs, 'newest').map((j) => j.id)).toEqual([2, 4, 3, 1])
  })

  it('does not change the input', () => {
    const before = jobs.map((j) => j.id)
    sortJobs(jobs, 'score')
    expect(jobs.map((j) => j.id)).toEqual(before)
  })

  it('handles an empty list', () => {
    expect(sortJobs([], 'score')).toEqual([])
  })
})

describe('describeParserAlert', () => {
  it('names the counts and the percentage', () => {
    expect(describeParserAlert({ failed: 3, total: 10, rate: 0.3 })).toContain('10 筆職缺中有 3 筆解析失敗（30%）')
  })

  it('still says something when the numbers are missing', () => {
    expect(describeParserAlert({})).toContain('解析失敗')
  })
})
