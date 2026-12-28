import type { Page } from '@playwright/test'
import capabilities from '../src/test/samples/capabilities.json' with { type: 'json' }
import ingestStatus from '../src/test/samples/ingest-status.json' with { type: 'json' }
import jobs from '../src/test/samples/jobs.json' with { type: 'json' }
import llmUsage from '../src/test/samples/llm-usage.json' with { type: 'json' }

// The words that break layouts: long, and with nowhere to wrap.
const LONG = 'Supercalifragilisticexpialidocious'.repeat(3)
const LONG_ZH = '資深後端暨平台工程師（分散式系統與可觀測性）'.repeat(3)

type Job = (typeof jobs.jobs)[number]

const first = jobs.jobs[0] as Job
const stress: Job = {
  ...first,
  id: 99,
  company: LONG,
  title: `${LONG_ZH} ${LONG}`,
  location: LONG,
  salary_text: `NT$90,000-120,000/${LONG}`,
  screening: { ...first.screening!, score: 99, reason: `${LONG_ZH}${LONG}` },
}

export interface Api {
  /** Every triage change the page sent: [posting id, status]. */
  triaged: [number, string][]
  /** Requests nothing here answers: a test that leaves any has not seen the real screen. */
  unknown: string[]
}

export async function mockApi(page: Page, options: { shortlisted?: boolean } = {}): Promise<Api> {
  const api: Api = { triaged: [], unknown: [] }
  const all = [stress, ...(jobs.jobs as Job[])].map((job) =>
    options.shortlisted ? { ...job, triage_status: 'shortlisted' } : job,
  )
  await page.route('**/api/**', async (route) => {
    const request = route.request()
    const { pathname } = new URL(request.url())
    const method = request.method()
    const json = (body: unknown, status = 200) => route.fulfill({ status, json: body })
    const triage = /^\/api\/jobs\/(\d+)$/.exec(pathname)

    if (pathname === '/api/jobs') return json({ jobs: all, count: all.length, filtered_out: 0 })
    if (triage && method === 'PATCH') {
      const { triage_status } = request.postDataJSON() as { triage_status: string }
      api.triaged.push([Number(triage[1]), triage_status])
      return json({ ...all.find((j) => j.id === Number(triage[1])), triage_status })
    }
    if (pathname === '/api/capabilities') return json(capabilities)
    if (pathname === '/api/llm/usage') return json(llmUsage)
    if (pathname === '/api/ingest/status') return json(ingestStatus)
    if (pathname === '/api/applications') {
      return json([
        {
          posting_id: 99,
          company: LONG,
          title: LONG_ZH,
          applied_on: '2026-12-20',
          note: LONG,
          resume_version_id: 1,
          score: {
            screening_score: 88,
            hard_filter_passed: true,
            assessment: {
              overall_score: 82,
              recommendation: 'apply',
              model: LONG,
              assessed_at: '2026-12-20T00:00:00Z',
            },
            assessment_withheld: false,
          },
        },
      ])
    }
    if (/^\/api\/jobs\/\d+\/prepare$/.test(pathname)) {
      return json({
        run_id: 1,
        state: 'failed',
        steps: [{ step: 'assess', status: 'failed', error: `${LONG} ${LONG_ZH}` }],
        estimate_usd: '0.3100',
        resume_version_id: null,
      })
    }
    if (/^\/api\/jobs\/\d+\/prepare\/estimate$/.test(pathname)) {
      return json({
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
      })
    }
    if (/^\/api\/jobs\/\d+\/snapshots$/.test(pathname)) return json([])
    api.unknown.push(`${method} ${pathname}`)
    return json({ error: { code: 'not_found', message: 'not mocked' } }, 404)
  })
  return api
}
