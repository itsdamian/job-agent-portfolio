import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { describe, expect, it } from 'vitest'
import type { IngestStatus, Job } from './api/types'
import { DailyListPage } from './pages/DailyListPage'
import { server } from './test/msw/server'
import { samples } from './test/msw/samples'

function renderPage(startTimeoutMs?: number) {
  return render(<DailyListPage pollMs={10} startTimeoutMs={startTimeoutMs} />)
}

const card = (name: RegExp | string) => screen.findByRole('listitem', { name })

describe('the list', () => {
  it('shows the jobs best score first, unscreened last, with the one-line reason', async () => {
    renderPage()

    const first = await card(/Senior Backend Engineer/)
    expect(within(first).getByText('88')).toBeInTheDocument()
    expect(within(first).getByText(/Matches your Python and PostgreSQL/)).toBeInTheDocument()
    expect(within(first).getByText(/Example Corp：python, postgresql/)).toBeInTheDocument()
    const titles = screen.getAllByRole('heading', { level: 3 }).map((h) => h.textContent)
    expect(titles).toEqual(['Senior Backend Engineer', 'Data Platform Engineer', 'Platform Engineer'])
  })

  it('has no apply / skip recommendation anywhere in the list', async () => {
    renderPage()
    await card(/Senior Backend Engineer/)

    expect(screen.queryByText(/建議投遞|建議略過|apply|skip/i)).toBeNull()
  })

  it('can sort the newest first', async () => {
    renderPage()
    await card(/Senior Backend Engineer/)

    await userEvent.selectOptions(screen.getByLabelText('排序'), 'newest')

    const titles = screen.getAllByRole('heading', { level: 3 }).map((h) => h.textContent)
    expect(titles).toEqual(['Platform Engineer', 'Data Platform Engineer', 'Senior Backend Engineer'])
  })

  it('asks for the last 24 hours first and switches to 7 days', async () => {
    const days: (string | null)[] = []
    server.use(
      http.get('/api/jobs', ({ request }) => {
        days.push(new URL(request.url).searchParams.get('days'))
        return HttpResponse.json(samples.jobs)
      }),
    )
    renderPage()
    await card(/Senior Backend Engineer/)
    expect(screen.getByRole('button', { name: '24 小時' })).toHaveAttribute('aria-pressed', 'true')

    await userEvent.click(screen.getByRole('button', { name: '7 天' }))

    await waitFor(() => expect(days).toEqual(['1', '7']))
    expect(screen.getByRole('button', { name: '7 天' })).toHaveAttribute('aria-pressed', 'true')
    expect(screen.getByRole('button', { name: '24 小時' })).toHaveAttribute('aria-pressed', 'false')
  })

  it('says so when there is nothing in the window', async () => {
    server.use(http.get('/api/jobs', () => HttpResponse.json({ jobs: [], count: 0, filtered_out: 0 })))
    renderPage()

    expect(await screen.findByText('這段時間沒有新職缺。')).toBeInTheDocument()
  })

  it('shows an error, not an empty list, when the api fails', async () => {
    server.use(http.get('/api/jobs', () => HttpResponse.json({ error: { code: 'x', message: 'boom' } }, { status: 500 })))
    renderPage()

    expect(await screen.findByText('無法讀取職缺清單，請稍後再試。')).toBeInTheDocument()
    expect(screen.queryByText('這段時間沒有新職缺。')).toBeNull()
  })

  it('says a token is needed when the api answers 401', async () => {
    server.use(http.get('/api/jobs', () => HttpResponse.json({ error: { code: 'unauthorized', message: 'x' } }, { status: 401 })))
    renderPage()

    expect(await screen.findByText(/需要登入/)).toBeInTheDocument()
  })
})

describe('filtered jobs', () => {
  it('tells how many were filtered and shows them on request, marked with the reason', async () => {
    renderPage()
    expect(await screen.findByText(/另有 1 筆被過濾/)).toBeInTheDocument()
    expect(screen.queryByText('Java Developer')).toBeNull()

    await userEvent.click(screen.getByRole('button', { name: '顯示' }))

    const filtered = await card(/Java Developer/)
    expect(within(filtered).getByText(/被過濾：location: Kaohsiung is not in your locations/)).toBeInTheDocument()
    expect(screen.queryByText(/另有 \d+ 筆被過濾/)).toBeNull()
    expect(screen.getByLabelText('顯示被過濾的職缺')).toBeChecked()
  })

  it('asks the api for them with the checkbox', async () => {
    const seen: (string | null)[] = []
    server.use(
      http.get('/api/jobs', ({ request }) => {
        seen.push(new URL(request.url).searchParams.get('include_filtered'))
        return HttpResponse.json(samples.jobs)
      }),
    )
    renderPage()
    await card(/Senior Backend Engineer/)

    await userEvent.click(screen.getByLabelText('顯示被過濾的職缺'))

    await waitFor(() => expect(seen).toEqual([null, 'true']))
  })
})

describe('the original link', () => {
  it('opens a http(s) link in a new tab without leaking the opener', async () => {
    renderPage()
    const link = within(await card(/Senior Backend Engineer/)).getByRole('link', { name: '開啟原始連結' })

    expect(link).toHaveAttribute('href', 'https://www.linkedin.com/jobs/view/1000003')
    expect(link).toHaveAttribute('target', '_blank')
    expect(link).toHaveAttribute('rel', 'noopener noreferrer')
  })

  it('shows no link at all for an unsafe URL from an alert', async () => {
    renderPage()
    const unsafe = await card(/Platform Engineer.*Unscreened|Unscreened.*Platform Engineer/)

    expect(within(unsafe).queryByRole('link')).toBeNull()
    expect(within(unsafe).getByText('沒有可用連結')).toBeInTheDocument()
  })
})

describe('triage', () => {
  function recordPatches() {
    const patches: { id: string; status: string }[] = []
    server.use(
      http.patch('/api/jobs/:id', async ({ params, request }) => {
        const body = (await request.json()) as { triage_status: string }
        patches.push({ id: String(params.id), status: body.triage_status })
        const job = samples.jobs.jobs.find((j) => j.id === Number(params.id)) as Job
        return HttpResponse.json({ ...job, triage_status: body.triage_status })
      }),
    )
    return patches
  }

  it('marks a job as seen', async () => {
    const patches = recordPatches()
    renderPage()
    const first = await card(/Senior Backend Engineer/)

    await userEvent.click(within(first).getByRole('button', { name: '標為已看' }))

    await waitFor(() => expect(within(first).getByText('已看')).toBeInTheDocument())
    expect(patches).toEqual([{ id: '3', status: 'seen' }])
    expect(within(first).getByRole('button', { name: '標為已看' })).toBeDisabled()
  })

  it('adds a job to the shortlist', async () => {
    const patches = recordPatches()
    renderPage()
    const first = await card(/Senior Backend Engineer/)

    await userEvent.click(within(first).getByRole('button', { name: '加入候選' }))

    await waitFor(() => expect(within(first).getByText('候選')).toBeInTheDocument())
    expect(patches).toEqual([{ id: '3', status: 'shortlisted' }])
  })

  it('dismisses a job and drops it from the list', async () => {
    const patches = recordPatches()
    renderPage()
    const first = await card(/Senior Backend Engineer/)

    await userEvent.click(within(first).getByRole('button', { name: '略過' }))

    await waitFor(() => expect(screen.queryByText('Senior Backend Engineer')).toBeNull())
    expect(patches).toEqual([{ id: '3', status: 'dismissed' }])
    expect(screen.getByText(/^2 筆職缺/)).toBeInTheDocument()
  })

  it('keeps a dismissed job in the list, greyed, when dismissed ones are shown', async () => {
    recordPatches()
    renderPage()
    await userEvent.click(await screen.findByLabelText('顯示已略過'))
    const first = await card(/Senior Backend Engineer/)

    await userEvent.click(within(first).getByRole('button', { name: '略過' }))

    await waitFor(() => expect(within(first).getByText('已略過')).toBeInTheDocument())
    expect(first).toHaveClass('job-dismissed')
  })

  it('asks the api for dismissed jobs with the checkbox', async () => {
    const seen: (string | null)[] = []
    server.use(
      http.get('/api/jobs', ({ request }) => {
        seen.push(new URL(request.url).searchParams.get('include_dismissed'))
        return HttpResponse.json(samples.jobs)
      }),
    )
    renderPage()
    await card(/Senior Backend Engineer/)

    await userEvent.click(screen.getByLabelText('顯示已略過'))

    await waitFor(() => expect(seen).toEqual([null, 'true']))
  })

  it('keeps the job and says so when the update fails', async () => {
    server.use(http.patch('/api/jobs/:id', () => HttpResponse.json({ error: { code: 'x', message: 'boom' } }, { status: 500 })))
    renderPage()
    const first = await card(/Senior Backend Engineer/)

    await userEvent.click(within(first).getByRole('button', { name: '加入候選' }))

    expect(await within(first).findByText('更新失敗，請再試一次。')).toBeInTheDocument()
    expect(within(first).getByText('新')).toBeInTheDocument()
    expect(within(first).getByRole('button', { name: '加入候選' })).toBeEnabled()
  })

  it('disables the buttons of a job while its update is in flight', async () => {
    let release: () => void = () => {}
    const gate = new Promise<void>((resolve) => (release = resolve))
    server.use(
      http.patch('/api/jobs/:id', async () => {
        await gate
        return HttpResponse.json({ ...samples.jobs.jobs[0], triage_status: 'seen' })
      }),
    )
    renderPage()
    const first = await card(/Senior Backend Engineer/)

    await userEvent.click(within(first).getByRole('button', { name: '標為已看' }))

    expect(within(first).getByRole('button', { name: '略過' })).toBeDisabled()
    release()
    await waitFor(() => expect(within(first).getByRole('button', { name: '略過' })).toBeEnabled())
  })
})

describe('the import status', () => {
  const status = (patch: Partial<IngestStatus>): IngestStatus => ({ ...samples.ingestStatus, ...patch })

  it('shows the last successful import and no alert when all is well', async () => {
    renderPage()

    expect(await screen.findByText(/上次成功匯入：10\/15 06:41（新增 12 筆）/)).toBeInTheDocument()
    expect(screen.queryByRole('alert')).toBeNull()
  })

  it('warns about the parser failure rate', async () => {
    server.use(
      http.get('/api/ingest/status', () =>
        HttpResponse.json(status({ parser_alert: { failed: 5, total: 12, rate: 0.417 } })),
      ),
    )
    renderPage()

    const alert = await screen.findByText(/12 筆職缺中有 5 筆解析失敗（42%）/)
    expect(alert).toHaveAttribute('role', 'alert')
  })

  it('asks for Gmail re-authorisation', async () => {
    server.use(
      http.get('/api/ingest/status', () =>
        HttpResponse.json(
          status({
            needs_reauth: true,
            last_run: { ...samples.ingestStatus.last_run!, status: 'failed', error: 'run `jobagent gmail auth`' },
          }),
        ),
      ),
    )
    renderPage()

    const alert = await screen.findByText(/Gmail 需要重新授權/)
    expect(alert).toHaveAttribute('role', 'alert')
    expect(within(alert).getByText('jobagent gmail auth')).toBeInTheDocument()
  })

  it('shows both warnings together', async () => {
    server.use(
      http.get('/api/ingest/status', () =>
        HttpResponse.json(status({ needs_reauth: true, parser_alert: { failed: 1, total: 2, rate: 0.5 } })),
      ),
    )
    renderPage()

    await waitFor(() => expect(screen.getAllByRole('alert')).toHaveLength(2))
  })

  it('shows that an import is running and disables the button', async () => {
    server.use(http.get('/api/ingest/status', () => HttpResponse.json(status({ running: true }))))
    renderPage()

    expect(await screen.findByText('匯入進行中…')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '立即匯入' })).toBeDisabled()
  })

  it('starts an import, waits for it and reloads the list when it is done', async () => {
    let polls = 0
    let started = false
    let listCalls = 0
    server.use(
      http.post('/api/ingest/run', () => {
        started = true
        return HttpResponse.json({ started: true }, { status: 202 })
      }),
      http.get('/api/ingest/status', () => {
        if (!started) return HttpResponse.json(samples.ingestStatus)
        polls += 1
        // first the run row is not there yet, then running, then finished with a new run id
        if (polls === 1) return HttpResponse.json(samples.ingestStatus)
        if (polls === 2) return HttpResponse.json(status({ running: true }))
        return HttpResponse.json(status({ last_run: { ...samples.ingestStatus.last_run!, id: 6, new_jobs: 4 } }))
      }),
      http.get('/api/jobs', () => {
        listCalls += 1
        return HttpResponse.json(samples.jobs)
      }),
    )
    renderPage()
    await card(/Senior Backend Engineer/)

    await userEvent.click(screen.getByRole('button', { name: '立即匯入' }))

    expect(await screen.findByText('匯入進行中…')).toBeInTheDocument()
    expect(await screen.findByText(/新增 4 筆/)).toBeInTheDocument()
    await waitFor(() => expect(listCalls).toBe(2))
  })

  it('reloads the list when the import finishes between two polls (id 1 straight to 2)', async () => {
    let started = false
    let listCalls = 0
    const first = { ...samples.ingestStatus.last_run!, id: 1 }
    server.use(
      http.post('/api/ingest/run', () => {
        started = true
        return HttpResponse.json({ started: true }, { status: 202 })
      }),
      http.get('/api/ingest/status', () =>
        HttpResponse.json(
          status({ last_run: started ? { ...first, id: 2, new_jobs: 7 } : first }),
        ),
      ),
      http.get('/api/jobs', () => {
        listCalls += 1
        return HttpResponse.json(samples.jobs)
      }),
    )
    renderPage()
    await card(/Senior Backend Engineer/)
    expect(listCalls).toBe(1)

    await userEvent.click(await screen.findByRole('button', { name: '立即匯入' }))

    await waitFor(() => expect(listCalls).toBe(2))
    expect(await screen.findByText(/新增 7 筆/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '立即匯入' })).toBeEnabled()
    await new Promise((resolve) => setTimeout(resolve, 100))
    expect(listCalls).toBe(2) // reloaded once, not on every poll
  })

  it('gives up when no import ever shows up and says so', async () => {
    let listCalls = 0
    server.use(
      http.post('/api/ingest/run', () => HttpResponse.json({ started: true }, { status: 202 })),
      // the status never changes: the background thread was refused before it recorded a run
      http.get('/api/ingest/status', () =>
        HttpResponse.json(status({ last_run: { ...samples.ingestStatus.last_run!, id: 1 } })),
      ),
      http.get('/api/jobs', () => {
        listCalls += 1
        return HttpResponse.json(samples.jobs)
      }),
    )
    renderPage(150)
    await card(/Senior Backend Engineer/)

    await userEvent.click(await screen.findByRole('button', { name: '立即匯入' }))

    expect(await screen.findByText('匯入進行中…')).toBeInTheDocument()
    expect(await screen.findByText('沒有開始匯入，請稍後再試。')).toBeInTheDocument()
    expect(screen.queryByText('匯入進行中…')).toBeNull()
    expect(screen.getByRole('button', { name: '立即匯入' })).toBeEnabled()
    expect(listCalls).toBe(1) // nothing ran, so nothing to reload
  })

  it('clears the give-up notice when the user tries again', async () => {
    server.use(
      http.post('/api/ingest/run', () => HttpResponse.json({ started: true }, { status: 202 })),
      http.get('/api/ingest/status', () => HttpResponse.json(samples.ingestStatus)),
    )
    renderPage(100)
    await userEvent.click(await screen.findByRole('button', { name: '立即匯入' }))
    expect(await screen.findByText('沒有開始匯入，請稍後再試。')).toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: '立即匯入' }))

    expect(screen.queryByText('沒有開始匯入，請稍後再試。')).toBeNull()
  })

  it('says when another import is already running', async () => {
    server.use(
      http.post('/api/ingest/run', () =>
        HttpResponse.json({ error: { code: 'ingest_running', message: 'x' } }, { status: 409 }),
      ),
    )
    renderPage()
    await userEvent.click(await screen.findByRole('button', { name: '立即匯入' }))

    expect(await screen.findByText('已經有一個匯入正在進行。')).toBeInTheDocument()
  })

  it('says when the import cannot be started', async () => {
    server.use(http.post('/api/ingest/run', () => HttpResponse.json({}, { status: 500 })))
    renderPage()
    await userEvent.click(await screen.findByRole('button', { name: '立即匯入' }))

    expect(await screen.findByText('無法開始匯入，請稍後再試。')).toBeInTheDocument()
  })

  it('does not break the list when the status cannot be read', async () => {
    server.use(http.get('/api/ingest/status', () => HttpResponse.json({}, { status: 500 })))
    renderPage()

    expect(await screen.findByText('無法讀取匯入狀態。')).toBeInTheDocument()
    expect(await card(/Senior Backend Engineer/)).toBeInTheDocument()
  })
})
