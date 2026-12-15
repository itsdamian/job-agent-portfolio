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
  error: { code: string; message: string; estimate_usd?: string }
}

export interface JobQuery {
  days: 1 | 7
  includeFiltered: boolean
  includeDismissed: boolean
  /** Only jobs scoring at least this much; 0 or null means no minimum. */
  minScore?: number | null
}

/** One thing the app can do, and whether it can right now (GET /api/capabilities). */
export interface FeatureStatus {
  id: string
  status: 'available' | 'degraded' | 'unavailable'
  /** Environment variables or steps that would fix it. */
  missing: string[]
  detail: string
}

export interface Capabilities {
  features: FeatureStatus[]
  /** False while the main model cannot be called: the LLM features are off. */
  llm_enabled: boolean
  /** Last known state per API key variable: ok, rejected, forbidden, ... Empty until checked. */
  keys: Record<string, string>
  keys_checked_at: string | null
}

export interface PurposeUsage {
  purpose: string
  calls: number
  failed: number
  input_tokens: number
  output_tokens: number
  cost_usd: string
}

/** Today's model spend (GET /api/llm/usage). Money is a decimal string, never a float. */
export interface LlmUsage {
  day_start: string
  day_end: string
  spent_usd: string
  reserved_usd: string
  remaining_usd: string
  budget_usd: string
  runs_started: number
  confirm_after: number
  by_purpose: PurposeUsage[]
}

/** What the AI scored a posting when it was marked applied: a frozen copy (api/schemas.py). */
export interface ScoreAtApply {
  screening_score: number | null
  hard_filter_passed: boolean | null
  assessment: {
    overall_score: number
    recommendation: string
    model: string
    assessed_at: string
  } | null
  /** Demo mode left out an assessment that was made with private items in view. */
  assessment_withheld: boolean
}

export interface AppliedEntry {
  posting_id: number
  company: string
  title: string
  applied_on: string | null
  note: string | null
  resume_version_id: number | null
  score: ScoreAtApply | null
}

export interface Application {
  posting_id: number
  status: 'applied' | 'preparing' | 'none' | string
  applied_on: string | null
  note: string | null
  resume_version_id: number | null
  score: ScoreAtApply | null
}

export interface PrepareStep {
  step: 'parse' | 'assess' | 'resume' | string
  status: 'pending' | 'running' | 'ok' | 'skipped' | 'failed' | 'needs_input' | string
  error: string | null
}

/** One "prepare application" run (GET/POST /api/jobs/{id}/prepare). */
export interface PrepareStatus {
  run_id: number | null
  state: 'none' | 'running' | 'needs_input' | 'failed' | 'done' | string
  steps: PrepareStep[]
  estimate_usd: string
  resume_version_id: number | null
}

export interface Finding {
  validator: string
  bullet_index: number | null
  level: 'block' | 'warn' | string
  message: string
}

export interface ResumeBullet {
  text: string
  source_item_ids: string[]
}

export interface ResumeEntry {
  title: string
  organisation: string | null
  period: string | null
  bullets: ResumeBullet[]
}

export interface ResumeContent {
  name: string
  contact: string[]
  headline: string | null
  skills: string[]
  experience: ResumeEntry[]
  education: ResumeEntry[]
  career_window: string
}

export interface ResumeRun {
  resume_id: number
  status: 'awaiting_approval' | 'approving' | 'approved' | 'failed' | 'working' | string
  can_approve: boolean
  content: ResumeContent | null
  findings: Finding[]
  layout: { pages: number; foot_whitespace: number; problems: string[] } | null
  failure: string | null
  notice: string | null
  cost_usd: string
  snapshot_id: number | null
}

export interface Snapshot {
  id: number
  posting_id: number
  approved_at: string
  cost_usd: string
  model: string | null
  pdf_sha256: string | null
  docx_sha256: string | null
}

/** What "prepare application" would cost now, and what the daily limits would say (a forecast). */
export interface PrepareEstimate {
  steps: string[]
  estimate_usd: string
  estimate_tokens: number
  outcome: 'ok' | 'needs_confirmation' | 'over_budget' | string
  /** Today's run this would be. */
  run_number: number
  confirm_after: number
  spent_usd: string
  reserved_usd: string
  remaining_usd: string
  budget_usd: string
}
