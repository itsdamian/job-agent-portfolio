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
  TriageStatus,
} from './types'

/** A non-2xx response; carries the api's {"error": {code, message}} when there is one. */
export class ApiError extends Error {
  readonly status: number
  readonly code: string | null

  constructor(status: number, body: ErrorBody | null) {
    super(body?.error.message ?? `HTTP ${status}`)
    this.name = 'ApiError'
    this.status = status
    this.code = body?.error.code ?? null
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
    },
  })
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
