// Shapes of the api's responses (src/jobagent/api/schemas.py). The daily list deliberately has
// no apply / skip recommendation: first-pass screening only ranks (spec 4.1).

export type TriageStatus = 'new' | 'seen' | 'shortlisted' | 'dismissed'

export interface MatchedItem {
  id: string
  kind: string
  org: string | null
  tags: string[]
}

export interface Screening {
  score: number
  reason: string | null
  hard_filter_passed: boolean
  hard_filter_reasons: string[]
  matched_items: MatchedItem[]
}

export interface Job {
  id: number
  source: string
  url: string | null
  company: string
  title: string
  location: string | null
  salary_text: string | null
  first_seen_at: string
  seen_count: number
  triage_status: TriageStatus
  jd_status: string
  jd_parse_status: string
  screening: Screening | null
}

export interface JobList {
  jobs: Job[]
  count: number
  filtered_out: number
}

export interface IngestRun {
  id: number
  trigger: string
  status: string
  started_at: string
  finished_at: string | null
  emails_processed: number
  new_jobs: number
  duplicate_jobs: number
  error: string | null
}

/** The day-level parser failure rate the import records after a successful run. */
export interface ParserAlert {
  failed?: number
  total?: number
  rate?: number
  [key: string]: unknown
}

export interface IngestStatus {
  running: boolean
  last_run: IngestRun | null
  last_success_at: string | null
  parser_alert: ParserAlert | null
  needs_reauth: boolean
}

export interface ErrorBody {
  error: { code: string; message: string }
}

export interface JobQuery {
  days: 1 | 7
  includeFiltered: boolean
  includeDismissed: boolean
}
