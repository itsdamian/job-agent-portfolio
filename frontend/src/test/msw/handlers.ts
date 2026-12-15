import { http, HttpResponse } from 'msw'
import { samples } from './samples'

/** Default happy-path api. Tests override single endpoints with server.use(...). */
export const handlers = [
  http.get('/api/jobs', ({ request }) => {
    const url = new URL(request.url)
    return HttpResponse.json(
      url.searchParams.get('include_filtered') === 'true'
        ? {
            ...samples.jobs,
            jobs: [...samples.jobs.jobs, ...samples.jobsWithFiltered.jobs],
            count: samples.jobs.count + 1,
            filtered_out: 0,
          }
        : samples.jobs,
    )
  }),
  http.patch('/api/jobs/:id', async ({ params, request }) => {
    const body = (await request.json()) as { triage_status: string }
    const job = [...samples.jobs.jobs, ...samples.jobsWithFiltered.jobs].find(
      (j) => j.id === Number(params.id),
    )
    return job
      ? HttpResponse.json({ ...job, triage_status: body.triage_status })
      : HttpResponse.json({ error: { code: 'not_found', message: 'no such job' } }, { status: 404 })
  }),
  http.get('/api/jobs/:id/prepare/estimate', () =>
    HttpResponse.json({
      steps: ['parse', 'assess', 'resume'],
      estimate_usd: '0.3100',
      estimate_tokens: 41000,
      outcome: 'ok',
      run_number: 1,
      confirm_after: 3,
      spent_usd: '0.8400',
      reserved_usd: '0.0000',
      remaining_usd: '2.1600',
      budget_usd: '3.0000',
    }),
  ),
  http.get('/api/capabilities', () => HttpResponse.json(samples.capabilities)),
  http.get('/api/llm/usage', () => HttpResponse.json(samples.llmUsage)),
  http.get('/api/ingest/status', () => HttpResponse.json(samples.ingestStatus)),
  http.post('/api/ingest/run', () => HttpResponse.json({ started: true }, { status: 202 })),
]
