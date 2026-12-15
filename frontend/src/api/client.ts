import type {
  AppliedEntry,
  Application,
  Capabilities,
  ErrorBody,
  IngestStatus,
  Job,
  JobList,
  JobQuery,
  LlmUsage,
  PrepareEstimate,
  PrepareStatus,
  ResumeContent,
  ResumeRun,
  Snapshot,
  TriageStatus,
} from './types'
import { authHeaders, markUnauthorized } from './auth'

/** A non-2xx response; carries the api's {"error": {code, message}} when there is one. */
export class ApiError extends Error {
  readonly status: number
  readonly code: string | null
  /** For a refused prepare / rewrite / edit: what the run would have cost (USD, decimal string). */
  readonly estimateUsd: string | null

  constructor(status: number, body: ErrorBody | null) {
    super(body?.error.message ?? `HTTP ${status}`)
    this.name = 'ApiError'
    this.status = status
    this.code = body?.error.code ?? null
    this.estimateUsd = body?.error.estimate_usd ?? null
  }
}

/** All requests go to the same origin: nginx (or the Vite dev proxy) forwards /api to the api. */
async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, {
    ...init,
    // A decision on its way when the page is reloaded or closed must still arrive.
    keepalive: init?.method === 'PATCH',
    headers: {
      Accept: 'application/json',
      ...(init?.body ? { 'Content-Type': 'application/json' } : {}),
      ...authHeaders(),
    },
  })
  if (response.status === 401) markUnauthorized()
  if (!response.ok) {
    let body: ErrorBody | null = null
    try {
      body = (await response.json()) as ErrorBody
    } catch {
      // body was not JSON
    }
    throw new ApiError(response.status, body?.error ? body : null)
  }
  return (await response.json()) as T
}

export function fetchJobs(query: JobQuery): Promise<JobList> {
  const params = new URLSearchParams({ days: String(query.days) })
  if (query.includeFiltered) params.set('include_filtered', 'true')
  if (query.includeDismissed) params.set('include_dismissed', 'true')
  if (query.minScore) params.set('min_score', String(query.minScore))
  return request<JobList>(`/api/jobs?${params}`)
}

export function setTriage(id: number, status: TriageStatus): Promise<Job> {
  return request<Job>(`/api/jobs/${id}`, {
    method: 'PATCH',
    body: JSON.stringify({ triage_status: status }),
  })
}

export function fetchIngestStatus(): Promise<IngestStatus> {
  return request<IngestStatus>('/api/ingest/status')
}

export function startIngest(): Promise<{ started: boolean }> {
  return request<{ started: boolean }>('/api/ingest/run', { method: 'POST' })
}

/** What works right now. `online` also asks the vendors whether the API keys are accepted. */
export function fetchCapabilities(online = false): Promise<Capabilities> {
  return request<Capabilities>(`/api/capabilities${online ? '?online=true' : ''}`)
}

export function fetchLlmUsage(): Promise<LlmUsage> {
  return request<LlmUsage>('/api/llm/usage')
}

/** Everything marked applied, newest first, each with the AI score of the day it was applied. */
export function fetchApplied(): Promise<AppliedEntry[]> {
  return request<AppliedEntry[]>('/api/applications')
}

export function putApplication(
  id: number,
  body: { status: 'applied' | 'preparing'; applied_on?: string | null; note?: string | null },
): Promise<Application> {
  return request<Application>(`/api/jobs/${id}/application`, {
    method: 'PUT',
    body: JSON.stringify(body),
  })
}

// ---- prepare, review, snapshots -------------------------------------------------------------

const confirmQuery = (confirm: boolean) => (confirm ? '?confirm=true' : '')

export function startPrepare(
  id: number,
  options: { jdText?: string; confirm?: boolean } = {},
): Promise<PrepareStatus> {
  return request<PrepareStatus>(`/api/jobs/${id}/prepare${confirmQuery(options.confirm ?? false)}`, {
    method: 'POST',
    body: options.jdText ? JSON.stringify({ jd_text: options.jdText }) : JSON.stringify({}),
  })
}

/** The cost of starting now and what the limits would say; reserves nothing. */
export function fetchPrepareEstimate(id: number): Promise<PrepareEstimate> {
  return request<PrepareEstimate>(`/api/jobs/${id}/prepare/estimate`)
}

export function fetchPrepare(id: number): Promise<PrepareStatus> {
  return request<PrepareStatus>(`/api/jobs/${id}/prepare`)
}

/** A person accepts the verified requirements of a parse that needed review (then fit is assessed). */
export function acceptRequirements(id: number, confirm = false): Promise<unknown> {
  return request(`/api/jobs/${id}/accept-requirements${confirmQuery(confirm)}`, { method: 'POST' })
}

export function fetchResume(id: number, resumeId: number): Promise<ResumeRun> {
  return request<ResumeRun>(`/api/jobs/${id}/resume/${resumeId}`)
}

export function approveResume(id: number, resumeId: number): Promise<ResumeRun> {
  return request<ResumeRun>(`/api/jobs/${id}/resume/${resumeId}/approve`, { method: 'POST' })
}

export function editResume(
  id: number,
  resumeId: number,
  content: ResumeContent,
  confirm = false,
): Promise<ResumeRun> {
  return request<ResumeRun>(`/api/jobs/${id}/resume/${resumeId}/edit${confirmQuery(confirm)}`, {
    method: 'POST',
    body: JSON.stringify({ content }),
  })
}

export function rewriteResume(
  id: number,
  resumeId: number,
  note: string,
  confirm = false,
): Promise<ResumeRun> {
  return request<ResumeRun>(`/api/jobs/${id}/resume/${resumeId}/rewrite${confirmQuery(confirm)}`, {
    method: 'POST',
    body: JSON.stringify(note.trim() ? { note: note.trim() } : {}),
  })
}

export function fetchSnapshots(id: number): Promise<Snapshot[]> {
  return request<Snapshot[]>(`/api/jobs/${id}/snapshots`)
}

/** A file from the api as a Blob, fetched with the Authorization header (never a bare link). */
export async function fetchFile(path: string): Promise<{ blob: Blob; filename: string | null }> {
  const response = await fetch(path, { headers: authHeaders() })
  if (response.status === 401) markUnauthorized()
  if (!response.ok) {
    let body: ErrorBody | null = null
    try {
      body = (await response.json()) as ErrorBody
    } catch {
      // not JSON
    }
    throw new ApiError(response.status, body?.error ? body : null)
  }
  const disposition = response.headers.get('Content-Disposition') ?? ''
  const match = /filename\*=UTF-8''([^;]+)/i.exec(disposition)
  let filename: string | null = null
  if (match?.[1]) {
    try {
      filename = decodeURIComponent(match[1])
    } catch {
      filename = null
    }
  }
  return { blob: await response.blob(), filename }
}

/** Hands a Blob to the browser as a download. */
export function saveBlob(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = filename
  document.body.append(link)
  link.click()
  link.remove()
  setTimeout(() => URL.revokeObjectURL(url), 10_000)
}

export const previewPath = (id: number, resumeId: number) =>
  `/api/jobs/${id}/resume/${resumeId}/preview.pdf`
export const snapshotPath = (snapshotId: number, kind: 'pdf' | 'docx' | 'source') =>
  `/api/snapshots/${snapshotId}/${kind}`
export const ZIP_PATH = '/api/snapshots.zip'
