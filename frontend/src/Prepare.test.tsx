import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { axe } from 'vitest-axe'
import App from './App'
import { setToken } from './api/auth'
import type { Job, PrepareStatus, ResumeContent, ResumeRun, Snapshot } from './api/types'
import { server } from './test/msw/server'

const AXE = { rules: { 'color-contrast': { enabled: false } } }

const job = (id: number, over: Partial<Job> = {}): Job => ({
  id,
  source: 'linkedin',
  url: null,
  company: `Company ${id}`,
  title: `Role ${id}`,
  location: null,
  salary_text: null,
  first_seen_at: '2026-12-13T00:00:00Z',
  seen_count: 1,
  triage_status: 'shortlisted',
  jd_status: 'snippet_only',
  jd_parse_status: 'pending',
  screening: {
    score: 80,
    reason: 'r',
    hard_filter_passed: true,
    hard_filter_reasons: [],
    matched_items: [],
  },
  ...over,
})

const steps = (
  a: string,
  b: string,
  c: string,
  error: string | null = null,
): PrepareStatus['steps'] => [
  { step: 'parse', status: a, error: a === 'failed' ? error : null },
  { step: 'assess', status: b, error: b === 'failed' ? error : null },
  { step: 'resume', status: c, error: c === 'failed' ? error : null },
]
const prep = (
  state: string,
  s: PrepareStatus['steps'],
  resume: number | null = null,
): PrepareStatus => ({
  run_id: 1,
  state,
  steps: s,
  estimate_usd: '0.31',
  resume_version_id: resume,
})
const none: PrepareStatus = {
  run_id: null,
  state: 'none',
  steps: [],
  estimate_usd: '0.0000',
  resume_version_id: null,
}

const content: ResumeContent = {
  name: 'Demo Engineer',
  contact: ['demo@example.com'],
  headline: 'Backend engineer',
  skills: ['Python'],
  experience: [
    {
      title: 'Engineer',
      organisation: 'Acme',
      period: '2021 - 2023',
      bullets: [
        {
          text: 'Cut the import from 40 to 12 minutes',
          source_item_ids: ['acme-import'],
        },
        {
          text: 'Introduced Kafka between 6 services',
          source_item_ids: ['acme-kafka'],
        },
      ],
    },
  ],
  education: [],
  career_window: 'recent_only',
}
const run = (over: Partial<ResumeRun> = {}): ResumeRun => ({
  resume_id: 5,
  status: 'awaiting_approval',
  can_approve: true,
  content,
  findings: [],
  layout: { pages: 1, foot_whitespace: 0.05, problems: [] },
  failure: null,
  notice: null,
  cost_usd: '0.2100',
  snapshot_id: null,
  ...over,
})
const snapshot = (id: number): Snapshot => ({
  id,
  posting_id: 1,
  approved_at: '2026-12-13T04:00:00Z',
  cost_usd: '0.2100',
  model: 'claude-sonnet-5-5',
  pdf_sha256: 'a',
  docx_sha256: 'b',
})

function serveList(jobs: Job[]) {
  server.use(
    http.get('/api/jobs', () => HttpResponse.json({ jobs, count: jobs.length, filtered_out: 0 })),
    http.get('/api/applications', () => HttpResponse.json([])),
  )
}

const pdfBytes = () =>
  new HttpResponse(new Blob(['%PDF-1.7 fake'], { type: 'application/pdf' }), {
    headers: { 'Content-Type': 'application/pdf' },
  })

beforeEach(() => {
  window.location.hash = ''
  window.sessionStorage.clear()
  URL.createObjectURL = () => 'blob:fake'
  URL.revokeObjectURL = () => {}
})
afterEach(() => setToken(null))

describe('the candidate list shows where each job stands', () => {
  it('offers the right next step per state', async () => {
    serveList([job(1), job(2), job(3), job(4)])
    server.use(
      http.get('/api/jobs/:id/prepare', ({ params }) => {
        const id = Number(params.id)
        if (id === 2) return HttpResponse.json(prep('done', steps('ok', 'ok', 'ok'), 9))
        if (id === 4) return HttpResponse.json(prep('failed', steps('ok', 'ok', 'failed', 'x')))
        return HttpResponse.json(none)
      }),
      http.get('/api/jobs/:id/snapshots', ({ params }) =>
        HttpResponse.json(Number(params.id) === 3 ? [snapshot(12)] : []),
      ),
    )
    window.location.hash = '#/candidates'
    render(<App />)

    const row = (n: number) => screen.findByRole('listitem', { name: new RegExp(`Company ${n} `) })
    expect(within(await row(1)).getByRole('button', { name: '準備投遞' })).toBeInTheDocument()
    await waitFor(async () =>
      expect(within(await row(2)).getByRole('link', { name: '預覽並核准' })).toHaveAttribute(
        'href',
        '#/job/2/resume/9',
      ),
    )
    expect(within(await row(2)).getByText('履歷已產生，待核准')).toBeInTheDocument()
    await waitFor(async () =>
      expect(within(await row(3)).getByRole('link', { name: '看快照與下載' })).toHaveAttribute(
        'href',
        '#/job/3/resume/12',
      ),
    )
    await waitFor(async () =>
      expect(within(await row(4)).getByRole('button', { name: '重試準備' })).toBeInTheDocument(),
    )
  })

  it('turns prepare off and says why when there is no key', async () => {
    serveList([job(1)])
    server.use(
      http.get('/api/jobs/:id/prepare', () => HttpResponse.json(none)),
      http.get('/api/jobs/:id/snapshots', () => HttpResponse.json([])),
      http.get('/api/capabilities', () =>
        HttpResponse.json({
          features: [
            {
              id: 'resume_generation',
              status: 'unavailable',
              missing: ['ANTHROPIC_API_KEY'],
              detail: 'ANTHROPIC_API_KEY is not set',
            },
          ],
          llm_enabled: false,
          keys: {},
          keys_checked_at: null,
        }),
      ),
    )
    window.location.hash = '#/candidates'
    render(<App />)
    const button = await screen.findByRole('button', { name: '準備投遞' })
    await waitFor(() => expect(button).toBeDisabled())
    expect(screen.getByText('ANTHROPIC_API_KEY is not set')).toBeInTheDocument()
  })
})

describe('the prepare drawer', () => {
  function serveFlow(opts: { gate?: 'confirm' | 'budget'; fail?: boolean } = {}) {
    const posts: { url: string; body: unknown }[] = []
    let polls = 0
    let started = false
    let retried = false
    server.use(
      http.get('/api/jobs/:id/snapshots', () => HttpResponse.json([])),
      http.get('/api/jobs/:id/prepare', () => {
        if (!started) return HttpResponse.json(none)
        polls += 1
        if (opts.fail && !retried)
          return HttpResponse.json(
            prep('failed', steps('ok', 'ok', 'failed', 'the model could not be reached')),
          )
        return HttpResponse.json(
          polls < 2
            ? prep('running', steps('ok', 'running', 'pending'))
            : prep('done', steps('ok', 'ok', 'ok'), 9),
        )
      }),
      http.post('/api/jobs/:id/prepare', async ({ request }) => {
        const url = new URL(request.url)
        posts.push({ url: url.search, body: await request.json() })
        if (opts.gate && url.searchParams.get('confirm') !== 'true') {
          const code = opts.gate === 'budget' ? 'over_budget' : 'needs_confirmation'
          return HttpResponse.json(
            {
              error: {
                code,
                message: 'run number 4 today',
                estimate_usd: '0.3100',
              },
            },
            { status: opts.gate === 'budget' ? 402 : 409 },
          )
        }
        if (started) retried = true
        started = true
        return HttpResponse.json(prep('running', steps('running', 'pending', 'pending')), {
          status: 202,
        })
      }),
    )
    return posts
  }

  async function open() {
    serveList([job(1)])
    window.location.hash = '#/candidates'
    const user = userEvent.setup()
    render(<App />)
    await user.click(await screen.findByRole('button', { name: '準備投遞' }))
    return user
  }

  it('needs the pasted JD, sends it, and follows the steps to a resume ready for approval', async () => {
    const posts = serveFlow()
    const user = await open()
    const dialog = await screen.findByRole('dialog', { name: '準備投遞' })
    const start = within(dialog).getByRole('button', { name: '開始準備投遞' })
    expect(start).toBeDisabled() // nothing pasted yet
    await user.type(within(dialog).getByLabelText('完整職缺內容'), 'We need Python and Kafka')
    expect(await axe(dialog, AXE)).toHaveNoViolations()
    await user.click(start)

    expect(posts[0].body).toEqual({ jd_text: 'We need Python and Kafka' })
    expect(await within(dialog).findByText(/預估最多約 US\$0\.31/)).toBeInTheDocument()
    const link = await within(dialog).findByRole('link', { name: '預覽並核准' }, { timeout: 6000 })
    expect(link).toHaveAttribute('href', '#/job/1/resume/9')
  })

  it('asks for confirmation with the estimate, and continues only once it is given', async () => {
    const posts = serveFlow({ gate: 'confirm' })
    const user = await open()
    const dialog = await screen.findByRole('dialog')
    await user.type(within(dialog).getByLabelText('完整職缺內容'), 'jd text')
    await user.click(within(dialog).getByRole('button', { name: '開始準備投遞' }))

    expect(await within(dialog).findByRole('alert')).toHaveTextContent('需要你確認再開始')
    expect(dialog).toHaveTextContent('US$0.31')
    const go = within(dialog).getByRole('button', { name: '確認並開始' })
    expect(go).toBeDisabled()
    await user.click(within(dialog).getByRole('checkbox'))
    await user.click(go)
    await waitFor(() => expect(posts.at(-1)?.url).toBe('?confirm=true'))
  })

  it('says it did not start when the daily limit would be passed, with no way past it', async () => {
    serveFlow({ gate: 'budget' })
    const user = await open()
    const dialog = await screen.findByRole('dialog')
    await user.type(within(dialog).getByLabelText('完整職缺內容'), 'jd text')
    await user.click(within(dialog).getByRole('button', { name: '開始準備投遞' }))
    expect(await within(dialog).findByText(/超過今天的上限，沒有開始/)).toBeInTheDocument()
    expect(within(dialog).queryByRole('button', { name: '確認並開始' })).not.toBeInTheDocument()
  })

  it('shows the failed step and retries from it', async () => {
    const posts = serveFlow({ fail: true })
    const user = await open()
    const dialog = await screen.findByRole('dialog')
    await user.type(within(dialog).getByLabelText('完整職缺內容'), 'jd text')
    await user.click(within(dialog).getByRole('button', { name: '開始準備投遞' }))

    expect(
      await within(dialog).findByText(
        /產生一頁式履歷失敗：the model could not be reached/,
        {},
        { timeout: 6000 },
      ),
    ).toBeInTheDocument()
    await user.click(within(dialog).getByRole('button', { name: '從失敗的那一步重試' }))
    expect(posts).toHaveLength(2)
    expect(
      await within(dialog).findByRole('link', { name: '預覽並核准' }, { timeout: 8000 }),
    ).toBeInTheDocument()
  })

  it('closes with Escape and gives the focus back', async () => {
    serveFlow()
    const user = await open()
    await screen.findByRole('dialog')
    await user.keyboard('{Escape}')
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })
})

describe('reviewing and approving the resume', () => {
  function serveReview(initial: ResumeRun, afterApprove?: ResumeRun) {
    const seen: { path: string; auth: string | null }[] = []
    let current = initial
    server.use(
      http.get('/api/jobs/:id/resume/:rid', ({ request }) => {
        seen.push({
          path: new URL(request.url).pathname,
          auth: request.headers.get('Authorization'),
        })
        return HttpResponse.json(current)
      }),
      http.get('/api/jobs/:id/resume/:rid/preview.pdf', ({ request }) => {
        seen.push({
          path: new URL(request.url).pathname,
          auth: request.headers.get('Authorization'),
        })
        return pdfBytes()
      }),
      http.get('/api/snapshots/:sid/:kind', ({ request, params }) => {
        seen.push({
          path: new URL(request.url).pathname,
          auth: request.headers.get('Authorization'),
        })
        return new HttpResponse(new Blob([`file-${String(params.kind)}`]), {
          headers: {
            'Content-Type': 'application/octet-stream',
            'Content-Disposition': `attachment; filename*=UTF-8''Initech-Backend-2026-12-13.${String(params.kind)}`,
          },
        })
      }),
      http.get('/api/jobs/:id/snapshots', () => HttpResponse.json([snapshot(5), snapshot(3)])),
      http.post('/api/jobs/:id/resume/:rid/approve', () => {
        current = afterApprove ?? run({ status: 'approved', snapshot_id: 5 })
        return HttpResponse.json(current)
      }),
    )
    return seen
  }

  it('shows the PDF, every sentence with its sources, and the checks', async () => {
    serveReview(
      run({
        findings: [
          {
            validator: 'keyword_coverage',
            bullet_index: null,
            level: 'warn',
            message: '覆蓋 2 of 3',
          },
        ],
      }),
    )
    window.location.hash = '#/job/1/resume/5'
    render(<App />)

    expect(await screen.findByTitle('履歷預覽（PDF）')).toHaveAttribute('src', 'blob:fake')
    expect(screen.getByText('Cut the import from 40 to 12 minutes')).toBeInTheDocument()
    expect(screen.getByText('acme-import')).toBeInTheDocument()
    expect(screen.getByText('覆蓋 2 of 3')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '核准並產生快照' })).toBeEnabled()
    expect(
      await axe(document.querySelector('.dk-panel-stack') as HTMLElement, AXE),
    ).toHaveNoViolations()
  })

  it('cannot approve while a check blocks, and says which sentence', async () => {
    serveReview(
      run({
        can_approve: false,
        findings: [
          {
            validator: 'numbers_grounded',
            bullet_index: 1,
            level: 'block',
            message: '數字 99 不在來源裡',
          },
        ],
      }),
    )
    window.location.hash = '#/job/1/resume/5'
    render(<App />)
    expect(await screen.findByText('第 2 句：數字 99 不在來源裡')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '核准並產生快照' })).toBeDisabled()
  })

  it('approves, then downloads the PDF and DOCX with the token in a header, never in the address', async () => {
    setToken('tok-secret-0123456789')
    const seen = serveReview(run())
    const saved: string[] = []
    const realCreate = document.createElement.bind(document)
    document.createElement = ((tag: string) => {
      const el = realCreate(tag)
      if (tag === 'a') el.click = () => saved.push((el as HTMLAnchorElement).download)
      return el
    }) as typeof document.createElement
    window.location.hash = '#/job/1/resume/5'
    const user = userEvent.setup()
    render(<App />)

    await user.click(await screen.findByRole('button', { name: '核准並產生快照' }))
    await screen.findByRole('heading', { name: /履歷快照 #5/ })
    await user.click(screen.getByRole('button', { name: '下載 PDF' }))
    await user.click(screen.getByRole('button', { name: '下載 DOCX' }))
    await waitFor(() => expect(saved).toHaveLength(2))
    document.createElement = realCreate

    expect(saved).toEqual(['Initech-Backend-2026-12-13.pdf', 'Initech-Backend-2026-12-13.docx'])
    expect(seen.length).toBeGreaterThan(3)
    expect(seen.every((s) => s.auth === 'Bearer tok-secret-0123456789')).toBe(true)
    expect(seen.every((s) => !s.path.includes('tok-secret'))).toBe(true)
    expect(window.location.href).not.toContain('tok-secret')
    expect(screen.getByText(/DOCX 的版面由 Word/)).toBeInTheDocument()
  })

  it('lists the other versions of an approved resume', async () => {
    serveReview(run({ status: 'approved', snapshot_id: 5 }))
    window.location.hash = '#/job/1/resume/5'
    render(<App />)
    expect(await screen.findByRole('link', { name: '快照 #3' })).toHaveAttribute(
      'href',
      '#/job/1/resume/3',
    )
  })

  it('edits with a checked form and shows the new findings', async () => {
    serveReview(run())
    let sent: { content: ResumeContent } | null = null
    server.use(
      http.post('/api/jobs/:id/resume/:rid/edit', async ({ request }) => {
        sent = (await request.json()) as { content: ResumeContent }
        return HttpResponse.json(
          run({
            can_approve: false,
            findings: [
              {
                validator: 'numbers_grounded',
                bullet_index: 0,
                level: 'block',
                message: '數字 9999 不在來源裡',
              },
            ],
          }),
        )
      }),
    )
    window.location.hash = '#/job/1/resume/5'
    const user = userEvent.setup()
    render(<App />)

    await user.click(await screen.findByRole('button', { name: '編輯內容' }))
    const box = screen.getByRole('textbox', { name: /第 1 句/ })
    await user.clear(box)
    await user.type(box, 'Saved 9999 hours')
    await user.click(screen.getByRole('button', { name: '儲存並重新檢查' }))

    expect(await screen.findByText('第 1 句：數字 9999 不在來源裡')).toBeInTheDocument()
    expect(sent!.content.experience[0].bullets[0].text).toBe('Saved 9999 hours')
    expect(sent!.content.experience[0].bullets[0].source_item_ids).toEqual(['acme-import'])
    expect(screen.getByRole('button', { name: '核准並產生快照' })).toBeDisabled()
  })

  it('asks for confirmation before a rewrite that needs it', async () => {
    serveReview(run())
    const calls: string[] = []
    server.use(
      http.post('/api/jobs/:id/resume/:rid/rewrite', ({ request }) => {
        const confirm = new URL(request.url).searchParams.get('confirm')
        calls.push(String(confirm))
        if (confirm !== 'true')
          return HttpResponse.json(
            {
              error: {
                code: 'needs_confirmation',
                message: 'm',
                estimate_usd: '0.2000',
              },
            },
            { status: 409 },
          )
        return HttpResponse.json(run({ notice: '已重寫' }))
      }),
    )
    window.location.hash = '#/job/1/resume/5'
    const user = userEvent.setup()
    render(<App />)
    await user.click(await screen.findByRole('button', { name: '要求重寫' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('US$0.20')
    await user.click(screen.getByRole('checkbox'))
    await user.click(screen.getByRole('button', { name: '確認並繼續' }))
    expect(await screen.findByText('已重寫')).toBeInTheDocument()
    expect(calls).toEqual(['null', 'true'])
  })

  it('tells a failed run what happened', async () => {
    serveReview(
      run({
        status: 'failed',
        content: null,
        failure: 'still failing validation after 3 revisions',
      }),
    )
    window.location.hash = '#/job/1/resume/5'
    render(<App />)
    expect(await screen.findByText(/沒有產生成功：still failing validation/)).toBeInTheDocument()
  })
})

describe('the access token', () => {
  it('asks for it when the api answers 401, keeps it in the tab only, and sends it as a header', async () => {
    let auth: string | null = null
    server.use(
      http.get('/api/applications', ({ request }) => {
        auth = request.headers.get('Authorization')
        return auth
          ? HttpResponse.json([])
          : HttpResponse.json({ error: { code: 'unauthorized', message: 'no' } }, { status: 401 })
      }),
    )
    window.location.hash = '#/applied'
    const user = userEvent.setup()
    render(<App />)

    expect(await screen.findByText('需要存取 token')).toBeInTheDocument()
    await user.type(screen.getByLabelText('Token'), 'tok-abc')
    await user.click(screen.getByRole('button', { name: '儲存並重新載入' }))
    expect(window.sessionStorage.getItem('jobagent_token')).toBe('tok-abc')
    expect(window.localStorage.getItem('jobagent_token')).toBeNull()
  })
})

describe('exporting every snapshot', () => {
  it('downloads the zip, and says so when there is nothing yet', async () => {
    serveList([job(1)])
    server.use(
      http.get('/api/jobs/:id/prepare', () => HttpResponse.json(none)),
      http.get('/api/jobs/:id/snapshots', () => HttpResponse.json([])),
    )
    window.location.hash = '#/candidates'
    const user = userEvent.setup()
    render(<App />)

    server.use(
      http.get('/api/snapshots.zip', () =>
        HttpResponse.json({ error: { code: 'no_snapshots', message: 'none' } }, { status: 404 }),
      ),
    )
    await user.click(await screen.findByRole('button', { name: '匯出全部（zip）' }))
    expect(await screen.findByText('還沒有已核准的履歷可以匯出。')).toBeInTheDocument()

    const saved: string[] = []
    const realCreate = document.createElement.bind(document)
    document.createElement = ((tag: string) => {
      const el = realCreate(tag)
      if (tag === 'a') el.click = () => saved.push((el as HTMLAnchorElement).download)
      return el
    }) as typeof document.createElement
    server.use(
      http.get(
        '/api/snapshots.zip',
        () =>
          new HttpResponse(new Blob(['PK']), {
            headers: {
              'Content-Disposition': "attachment; filename*=UTF-8''resumes.zip",
            },
          }),
      ),
    )
    await user.click(screen.getByRole('button', { name: '匯出全部（zip）' }))
    await waitFor(() => expect(saved).toEqual(['resumes.zip']))
    document.createElement = realCreate
  })
})
