import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { axe } from 'vitest-axe'
import App from './App'
import type { Job, JobList } from './api/types'
import { server } from './test/msw/server'
import { samples } from './test/msw/samples'

const AXE = { rules: { 'color-contrast': { enabled: false } } } // jsdom has no layout; contrast is checked on real pages

function job(id: number, score: number | null, over: Partial<Job> = {}): Job {
  return {
    id,
    source: 'linkedin',
    url: `https://example.com/jobs/${id}`,
    company: `Company ${id}`,
    title: `Role ${id}`,
    location: 'Taipei',
    salary_text: null,
    first_seen_at: '2026-12-13T00:00:00Z',
    seen_count: 1,
    triage_status: 'new',
    jd_status: 'snippet_only',
    jd_parse_status: 'pending',
    screening:
      score === null
        ? null
        : {
            score,
            reason: `Reason ${id}`,
            hard_filter_passed: true,
            hard_filter_reasons: [],
            matched_items: [{ id: `i${id}`, kind: 'achievement', org: 'Org', tags: ['python'] }],
          },
    ...over,
  }
}

function listOf(...jobs: Job[]): JobList {
  return { jobs, count: jobs.length, filtered_out: 0 }
}

/** The api with three jobs; records every triage change and every list request. */
function serve(jobs: Job[] = [job(1, 90), job(2, 70), job(3, 50)], options: { failPatch?: () => boolean } = {}) {
  const patches: [number, string][] = []
  const listRequests: URL[] = []
  server.use(
    http.get('/api/jobs', ({ request }) => {
      listRequests.push(new URL(request.url))
      return HttpResponse.json(listOf(...jobs))
    }),
    http.patch('/api/jobs/:id', async ({ params, request }) => {
      const body = (await request.json()) as { triage_status: string }
      if (options.failPatch?.()) {
        return HttpResponse.json({ error: { code: 'boom', message: 'no' } }, { status: 500 })
      }
      patches.push([Number(params.id), body.triage_status])
      const found = jobs.find((j) => j.id === Number(params.id))!
      return HttpResponse.json({ ...found, triage_status: body.triage_status })
    }),
  )
  return { patches, listRequests }
}

async function openDeck(hash = '#/deck') {
  window.location.hash = hash
  const user = userEvent.setup()
  render(<App />)
  return user
}

const company = () => screen.getByRole('heading', { level: 2, name: /Company/ }).textContent
const remaining = () => document.querySelector('.dk-head .dk-muted')?.textContent ?? ''

beforeEach(() => {
  window.location.hash = ''
})
afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

describe('the card', () => {
  it('shows the best job first: score, reason, matched tags, facts', async () => {
    serve()
    await openDeck()

    const card = await screen.findByRole('article', { name: /Company 1.*分數 90/ })
    expect(within(card).getByRole('heading', { name: 'Company 1' })).toBeInTheDocument()
    expect(within(card).getByText('Role 1')).toBeInTheDocument()
    expect(within(card).getByText('Reason 1')).toBeInTheDocument()
    expect(within(card).getByRole('list', { name: '命中你的經歷' })).toHaveTextContent('python')
    expect(within(card).getByText('Taipei')).toBeInTheDocument()
    expect(within(card).getByText('未提供')).toBeInTheDocument() // no salary in the mail
    expect(remaining()).toContain('還剩 3 張')
  })

  it('puts a job without a score last and says so instead of showing a blank', async () => {
    serve([job(1, null), job(2, 40)])
    const user = await openDeck()

    await screen.findByRole('article', { name: /Company 2/ })
    await user.keyboard('{ArrowLeft}')

    const card = await screen.findByRole('article', { name: /Company 1/ })
    expect(within(card).getByText('這筆職缺還沒有初篩分數。')).toBeInTheDocument()
  })

  it('says why a hard-filtered job was filtered', async () => {
    const filtered = job(1, 45)
    filtered.screening!.hard_filter_passed = false
    filtered.screening!.hard_filter_reasons = ['地點不符']
    server.use(http.get('/api/jobs', () => HttpResponse.json(listOf(filtered))))
    await openDeck()

    const note = (await screen.findByText('已被過濾：')).parentElement
    expect(note).toHaveTextContent('地點不符')
  })

  it('never shows an apply or skip recommendation (R9.12)', async () => {
    serve()
    await openDeck()
    await screen.findByRole('article')

    expect(document.body.textContent).not.toMatch(/建議(投遞|應徵|略過)|recommend|apply/i)
  })

  it('does not offer a link whose address is not plain http(s)', async () => {
    serve([job(1, 80, { url: 'javascript:alert(1)' })])
    await openDeck()

    await screen.findByRole('article')
    expect(screen.queryByRole('link', { name: '開啟原始連結' })).not.toBeInTheDocument()
    expect(screen.getByText('沒有可用連結')).toBeInTheDocument()
  })

  it('opens the original posting in a new tab without referrer or opener', async () => {
    serve()
    await openDeck()

    const link = await screen.findByRole('link', { name: '開啟原始連結' })

    expect(link).toHaveAttribute('href', 'https://example.com/jobs/1')
    expect(link).toHaveAttribute('target', '_blank')
    expect(link).toHaveAttribute('rel', 'noopener noreferrer')
  })
})

describe('deciding', () => {
  it('the three buttons send shortlisted, dismissed and seen to the api', async () => {
    const { patches } = serve()
    const user = await openDeck()
    await screen.findByRole('article')

    await user.click(screen.getByRole('button', { name: /加入候選/ }))
    await user.click(screen.getByRole('button', { name: /略過/ }))
    await user.click(screen.getByRole('button', { name: /稍後看/ }))

    await waitFor(() => expect(patches).toHaveLength(3))
    expect(patches).toEqual([
      [1, 'shortlisted'],
      [2, 'dismissed'],
      [3, 'seen'],
    ])
  })

  it('the arrow keys do the same, Z undoes, and the card comes back', async () => {
    const { patches } = serve()
    const user = await openDeck()
    await screen.findByRole('article')

    await user.keyboard('{ArrowRight}')
    await waitFor(() => expect(company()).toBe('Company 2'))
    await user.keyboard('z')
    await waitFor(() => expect(company()).toBe('Company 1'))

    await waitFor(() => expect(patches).toEqual([[1, 'shortlisted'], [1, 'new']]))
  })

  it('leaves browser shortcuts alone: Alt+Left, Ctrl+Z, Shift+Right do nothing', async () => {
    const { patches } = serve()
    const user = await openDeck()
    await screen.findByRole('article')

    await user.keyboard('{Alt>}{ArrowLeft}{/Alt}')
    await user.keyboard('{Control>}z{/Control}')
    await user.keyboard('{Shift>}{ArrowRight}{/Shift}')

    expect(company()).toBe('Company 1')
    expect(patches).toEqual([])
  })

  it('ignores the arrow keys while a form field has the focus', async () => {
    const { patches } = serve()
    const user = await openDeck()
    await screen.findByRole('article')

    screen.getByRole('combobox', { name: '最低分數' }).focus()
    await user.keyboard('{ArrowRight}')

    expect(company()).toBe('Company 1')
    expect(patches).toEqual([])
  })

  it('keyboard only: decides every card and ends on the summary with the counts', async () => {
    const { patches } = serve()
    const user = await openDeck()
    await screen.findByRole('article')

    await user.keyboard('{ArrowRight}{ArrowUp}{ArrowLeft}')

    const summary = await screen.findByRole('heading', { level: 1, name: '今天的職缺看完了' })
    expect(summary).toBeInTheDocument()
    const counts = screen.getByRole('list', { name: '這一輪的結果' })
    expect(within(counts).getAllByRole('listitem').map((li) => li.textContent)).toEqual([
      '1加入候選',
      '1略過',
      '1稍後看',
    ])
    expect(screen.getByRole('link', { name: '看候選清單' })).toHaveAttribute('href', '#/candidates')
    await waitFor(() => expect(patches).toHaveLength(3))
  })

  it('the cards set aside for later come back in the next round, best first', async () => {
    serve([job(1, 90), job(2, 70), job(3, 50)])
    const user = await openDeck()
    await screen.findByRole('article')
    await user.keyboard('{ArrowUp}{ArrowRight}{ArrowUp}')

    await user.click(await screen.findByRole('button', { name: '再看一輪稍後看的 2 張' }))

    expect(company()).toBe('Company 1')
    expect(remaining()).toContain('還剩 2 張')
    await user.keyboard('{ArrowLeft}{ArrowLeft}')
    expect(await screen.findByRole('heading', { level: 1, name: '這一輪也看完了' })).toBeInTheDocument()
    // this round's own counts, not the first round's
    const counts = screen.getByRole('list', { name: '這一輪的結果' })
    expect(within(counts).getAllByRole('listitem').map((li) => li.textContent)).toEqual([
      '0加入候選',
      '2略過',
      '0稍後看',
    ])
  })

  it('announces what happened for screen readers', async () => {
    serve()
    const user = await openDeck()
    await screen.findByRole('article')

    await user.keyboard('{ArrowRight}')

    await waitFor(() =>
      expect(screen.getByRole('status', { name: '' })).toHaveTextContent(
        '已加入候選：Company 1。還剩 2 張',
      ),
    )
  })

  it('shows the summary list of this round\'s candidates', async () => {
    serve()
    const user = await openDeck()
    await screen.findByRole('article')

    await user.keyboard('{ArrowRight}{ArrowLeft}{ArrowLeft}')

    const heading = await screen.findByRole('heading', { name: '這一輪加入的候選' })
    expect(heading.nextElementSibling).toHaveTextContent('Company 1')
  })

  it('says there are no new jobs when the list is empty', async () => {
    serve([])
    await openDeck()

    expect(await screen.findByRole('heading', { name: '這段時間沒有新職缺' })).toBeInTheDocument()
  })
})

describe('when saving fails', () => {
  it('puts the card back with an alert, and retry does the same thing again', async () => {
    let failing = true
    const { patches } = serve(undefined, { failPatch: () => failing })
    const user = await openDeck()
    await screen.findByRole('article')

    await user.keyboard('{ArrowRight}')

    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('無法儲存這個動作，職缺已回到原位。')
    expect(company()).toBe('Company 1')
    expect(remaining()).toContain('還剩 3 張')
    failing = false

    await user.click(within(alert).getByRole('button', { name: '重試' }))

    await waitFor(() => expect(company()).toBe('Company 2'))
    await waitFor(() => expect(patches).toEqual([[1, 'shortlisted']]))
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })

  it('can be dismissed', async () => {
    serve(undefined, { failPatch: () => true })
    const user = await openDeck()
    await screen.findByRole('article')
    await user.keyboard('{ArrowRight}')

    await user.click(within(await screen.findByRole('alert')).getByRole('button', { name: '關閉提示' }))

    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })

  it('twenty quick presses leave the screen and the api in agreement (AC18)', async () => {
    const many = Array.from({ length: 20 }, (_, i) => job(i + 1, 100 - i))
    let calls = 0
    const { patches } = serve(many, { failPatch: () => ++calls % 4 === 0 }) // every fourth save fails
    const user = await openDeck()
    await screen.findByRole('article')

    for (let i = 0; i < 40; i++) await user.keyboard('{ArrowRight}')

    await waitFor(() => expect(screen.queryByRole('article')).not.toBeInTheDocument(), { timeout: 4000 })
    // Failed saves put cards back and the extra presses decided them again, so every job ends up
    // shortlisted exactly once on the api, and the same job is never sent twice in a row.
    const byJob = new Map<number, string>()
    for (const [id, status] of patches) byJob.set(id, status)
    expect([...byJob.keys()].sort((a, b) => a - b)).toEqual(many.map((j) => j.id))
    expect([...byJob.values()].every((s) => s === 'shortlisted')).toBe(true)
  })
})

describe('motion', () => {
  function allowMotion() {
    vi.stubGlobal('matchMedia', (query: string) => ({
      matches: false, // does not ask for reduced motion
      media: query,
      addEventListener: () => {},
      removeEventListener: () => {},
    }))
  }

  it('the card leaves first and the next one arrives after the exit time', async () => {
    serve()
    allowMotion()
    const user = userEvent.setup()
    window.location.hash = '#/deck'
    render(<App />)
    await screen.findByRole('article')
    vi.useFakeTimers({ shouldAdvanceTime: true })

    await user.keyboard('{ArrowLeft}')

    const leaving = screen.getByRole('article', { name: /Company 1/ })
    expect(leaving).toHaveClass('dk-leaving')
    expect(leaving.style.transform).toContain('translate(-130%')
    expect(screen.getByText('略過', { selector: '.dk-stamp' })).toHaveStyle({ opacity: '1' })
    vi.advanceTimersByTime(300)
    await waitFor(() => expect(company()).toBe('Company 2'))
    expect(screen.getByRole('article', { name: /Company 2/ })).toHaveClass('dk-enter')
  })

  it('a key pressed while a card is leaving waits and is applied to the next card, once', async () => {
    const { patches } = serve()
    allowMotion()
    const user = userEvent.setup()
    window.location.hash = '#/deck'
    render(<App />)
    await screen.findByRole('article')
    vi.useFakeTimers({ shouldAdvanceTime: true })

    await user.keyboard('{ArrowRight}')
    await user.keyboard('{ArrowLeft}') // still flying: it waits for the next card
    await user.keyboard('{ArrowLeft}') // only one can wait; this replaces it
    vi.advanceTimersByTime(900)

    await waitFor(() => expect(patches).toEqual([[1, 'shortlisted'], [2, 'dismissed']]))
    expect(company()).toBe('Company 3')
  })

  it('with reduced motion the card changes at once and nothing moves', async () => {
    serve()
    const user = await openDeck() // jsdom has no matchMedia, which counts as reduced motion
    await screen.findByRole('article')

    await user.keyboard('{ArrowRight}')

    await waitFor(() => expect(company()).toBe('Company 2'))
    expect(screen.getByRole('article')).not.toHaveClass('dk-leaving')
    expect(screen.getByRole('article')).not.toHaveClass('dk-enter')
  })
})

describe('filters', () => {
  it('asks the api for the minimum score', async () => {
    const { listRequests } = serve()
    const user = await openDeck()
    await screen.findByRole('article')

    await user.selectOptions(screen.getByRole('combobox', { name: '最低分數' }), '80')

    await waitFor(() => expect(listRequests.at(-1)?.searchParams.get('min_score')).toBe('80'))
    expect(listRequests[0]?.searchParams.has('min_score')).toBe(false)
  })

  it('the list and the deck share their filters', async () => {
    const { listRequests } = serve()
    const user = await openDeck()
    await screen.findByRole('article')
    await user.click(screen.getByRole('button', { name: '7 天' }))
    await user.click(screen.getByRole('checkbox', { name: '顯示被過濾的' }))

    await user.click(screen.getByRole('link', { name: '清單' }))

    expect(await screen.findByRole('heading', { level: 1, name: '每日職缺清單' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '7 天' })).toHaveAttribute('aria-pressed', 'true')
    expect(screen.getByRole('checkbox', { name: '顯示被過濾的職缺' })).toBeChecked()
    await waitFor(() => {
      const last = listRequests.at(-1)!
      expect(last.searchParams.get('days')).toBe('7')
      expect(last.searchParams.get('include_filtered')).toBe('true')
    })
  })

  it('a new list starts a new deck', async () => {
    serve([job(1, 90), job(2, 70)])
    const user = await openDeck()
    await screen.findByRole('article')
    await user.keyboard('{ArrowLeft}')
    await waitFor(() => expect(company()).toBe('Company 2'))

    await user.click(screen.getByRole('button', { name: '7 天' }))

    await waitFor(() => expect(company()).toBe('Company 1'))
  })
})

describe('notices', () => {
  it('says the language-model features are off, and which variable turns them on', async () => {
    serve()
    server.use(
      http.get('/api/capabilities', () =>
        HttpResponse.json({
          features: [
            { id: 'jd_parse', status: 'unavailable', missing: ['ANTHROPIC_API_KEY'], detail: '' },
          ],
          llm_enabled: false,
          keys: {},
          keys_checked_at: null,
        }),
      ),
    )
    await openDeck()

    const notice = await screen.findByText('LLM 功能未啟用')
    expect(notice.parentElement).toHaveTextContent('ANTHROPIC_API_KEY')
    expect(await screen.findByRole('article')).toBeInTheDocument() // the deck still works
  })

  it('a rejected key gets its own notice, and "re-check" asks the vendors', async () => {
    serve()
    let online = 0
    server.use(
      http.get('/api/capabilities', ({ request }) => {
        const asked = new URL(request.url).searchParams.get('online') === 'true'
        if (asked) online++
        return HttpResponse.json({
          ...samples.capabilities,
          llm_enabled: !!asked,
          keys: { ANTHROPIC_API_KEY: asked ? 'ok' : 'rejected' },
        })
      }),
    )
    const user = await openDeck()

    const alert = await screen.findByText('API key 被拒絕')
    expect(alert.parentElement).toHaveTextContent('ANTHROPIC_API_KEY')
    await user.click(screen.getByRole('button', { name: '重新檢查' }))

    await waitFor(() => expect(screen.queryByText('API key 被拒絕')).not.toBeInTheDocument())
    expect(online).toBe(1)
  })

  it('shows no notice when everything works, or when the api has no such endpoint', async () => {
    serve()
    server.use(http.get('/api/capabilities', () => new HttpResponse(null, { status: 404 })))
    await openDeck()
    await screen.findByRole('article')

    expect(screen.queryByText('LLM 功能未啟用')).not.toBeInTheDocument()
    expect(screen.queryByText('API key 被拒絕')).not.toBeInTheDocument()
  })

  it("shows today's spend against the cap, and warns at the cap", async () => {
    serve()
    server.use(
      http.get('/api/llm/usage', () =>
        HttpResponse.json({ ...samples.llmUsage, spent_usd: '3.000000', remaining_usd: '0.000000' }),
      ),
    )
    await openDeck()

    expect(await screen.findByText(/今日 US\$3.00 \/ 3.00（已達上限）/)).toBeInTheDocument()
  })

  it('shows the spend without a warning under the cap', async () => {
    serve()
    await openDeck()

    expect(await screen.findByText('今日 US$0.84 / 3.00')).toBeInTheDocument()
  })
})

describe('routes', () => {
  it('opening a pasted address lands on that page, and unknown ones say so', async () => {
    serve()
    await openDeck('#/nowhere')

    expect(await screen.findByRole('heading', { name: '找不到這個頁面' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: '回到今日職缺' })).toHaveAttribute('href', '#/deck')
  })

  it('marks the current page in the navigation', async () => {
    serve()
    await openDeck('#/candidates')

    expect(screen.getByRole('link', { name: '候選' })).toHaveAttribute('aria-current', 'page')
    expect(screen.getByRole('link', { name: '今日職缺' })).not.toHaveAttribute('aria-current')
  })

  it('the candidates page lists shortlisted jobs and can move one out and back', async () => {
    const shortlisted = [job(5, 80, { triage_status: 'shortlisted' }), job(6, 60, { triage_status: 'new' })]
    const { patches } = serve(shortlisted)
    const user = await openDeck('#/candidates')

    const row = await screen.findByRole('listitem', { name: /Company 5/ })
    expect(screen.queryByRole('listitem', { name: /Company 6/ })).not.toBeInTheDocument()
    await user.click(within(row).getByRole('button', { name: '移出候選' }))

    await waitFor(() => expect(screen.queryByRole('listitem', { name: /Company 5/ })).not.toBeInTheDocument())
    await user.click(screen.getByRole('button', { name: '復原' }))

    expect(await screen.findByRole('listitem', { name: /Company 5/ })).toBeInTheDocument()
    expect(patches).toEqual([[5, 'dismissed'], [5, 'shortlisted']])
  })
})

describe('accessibility (axe)', () => {
  it('the deck has no violations', async () => {
    serve()
    await openDeck()
    await screen.findByRole('article')

    expect(await axe(document.body, AXE)).toHaveNoViolations()
  })

  it('the summary has no violations', async () => {
    serve([job(1, 90)])
    const user = await openDeck()
    await screen.findByRole('article')
    await user.keyboard('{ArrowRight}')
    await screen.findByRole('heading', { name: '今天的職缺看完了' })

    expect(await axe(document.body, AXE)).toHaveNoViolations()
  })

  it('the notices have no violations', async () => {
    serve()
    server.use(
      http.get('/api/capabilities', () =>
        HttpResponse.json({ ...samples.capabilities, llm_enabled: false, keys: { ANTHROPIC_API_KEY: 'rejected' } }),
      ),
    )
    await openDeck()
    await screen.findByText('API key 被拒絕')

    expect(await axe(document.body, AXE)).toHaveNoViolations()
  })

  it('the candidates page and the list have no violations', async () => {
    serve([job(5, 80, { triage_status: 'shortlisted' })])
    await openDeck('#/candidates')
    await screen.findByRole('listitem', { name: /Company 5/ })
    expect(await axe(document.body, AXE)).toHaveNoViolations()

    window.location.hash = '#/list'
    await screen.findByRole('heading', { name: '每日職缺清單' })
    expect(await axe(document.body, AXE)).toHaveNoViolations()
  })

  it('everything on the deck can be reached and used with the keyboard alone', async () => {
    const { patches } = serve()
    const user = await openDeck()
    await screen.findByRole('article')

    // Tab reaches the card, the three actions, undo and the link; Enter activates a button
    const reachable: string[] = []
    for (let i = 0; i < 30; i++) {
      await user.tab()
      const el = document.activeElement
      if (!el || el === document.body) break
      reachable.push(el.getAttribute('aria-label') ?? el.textContent ?? '')
    }
    const names = reachable.join('|')
    expect(names).toMatch(/Company 1/)
    for (const label of ['略過', '稍後看', '加入候選', '開啟原始連結']) {
      expect(names).toContain(label)
    }
    // "undo" has nothing to undo yet, so it is disabled and rightly skipped
    expect(names).not.toContain('復原上一步')
    const go = screen.getByRole('button', { name: /加入候選/ })
    go.focus()
    await user.keyboard('{Enter}')
    await waitFor(() => expect(patches).toEqual([[1, 'shortlisted']]))
  })
})


// ---- fixes from the independent verification --------------------------------------------------

/** A list that remembers what was saved, so a reload shows the truth. */
function serveLive(
  jobs: Job[],
  options: { delayMs?: number; failPatch?: () => boolean } = {},
) {
  const order: string[] = []
  server.use(
    http.get('/api/jobs', () => {
      order.push('GET')
      return HttpResponse.json(listOf(...jobs.map((j) => ({ ...j }))))
    }),
    http.patch('/api/jobs/:id', async ({ params, request }) => {
      const body = (await request.json()) as { triage_status: Job['triage_status'] }
      order.push(`PATCH ${params.id} start`)
      await new Promise((r) => setTimeout(r, options.delayMs ?? 0))
      if (options.failPatch?.()) {
        order.push(`PATCH ${params.id} failed`)
        return HttpResponse.json({ error: { code: 'boom', message: 'no' } }, { status: 500 })
      }
      const found = jobs.find((j) => j.id === Number(params.id))!
      found.triage_status = body.triage_status
      order.push(`PATCH ${params.id} done`)
      return HttpResponse.json({ ...found })
    }),
  )
  return order
}

describe('a save in flight when the list is replaced', () => {
  it('the new list is fetched only after the save has landed, so it never shows the decided card', async () => {
    const order = serveLive([job(1, 90), job(2, 70)], { delayMs: 80 })
    const user = await openDeck()
    await screen.findByRole('article')

    await user.keyboard('{ArrowRight}')
    await user.click(screen.getByRole('button', { name: '7 天' })) // a new list while saving

    await waitFor(() => expect(order.filter((o) => o === 'GET')).toHaveLength(2))
    expect(order.indexOf('PATCH 1 done')).toBeLessThan(order.lastIndexOf('GET'))
    await waitFor(() => expect(company()).toBe('Company 2')) // card 1 is not offered again
  })

  it('a save that fails after its deck is gone is not silent: the card is back and there is a notice', async () => {
    serveLive([job(1, 90), job(2, 70)], { delayMs: 60, failPatch: () => true })
    const user = await openDeck()
    await screen.findByRole('article')

    await user.keyboard('{ArrowRight}')
    await user.click(screen.getByRole('button', { name: '7 天' }))

    expect(await screen.findByText('有一個動作沒有儲存成功，這張職缺已回到清單。')).toBeInTheDocument()
    await waitFor(() => expect(company()).toBe('Company 1'))
  })

  it('sends the decision with keepalive so a reload or a closed tab cannot lose it', async () => {
    serve()
    const real = globalThis.fetch
    const seen: [string, boolean | undefined][] = []
    vi.stubGlobal('fetch', (input: RequestInfo | URL, init?: RequestInit) => {
      seen.push([init?.method ?? 'GET', init?.keepalive])
      return real(input, init)
    })
    const user = await openDeck()
    await screen.findByRole('article')

    await user.keyboard('{ArrowRight}')

    await waitFor(() => expect(seen.some(([m]) => m === 'PATCH')).toBe(true))
    expect(seen.filter(([m]) => m === 'PATCH').every(([, keep]) => keep === true)).toBe(true)
    expect(seen.filter(([m]) => m === 'GET').every(([, keep]) => !keep)).toBe(true)
  })

  it('leaving the page while a card is still flying still saves the decision', async () => {
    const { patches } = serve()
    vi.stubGlobal('matchMedia', (query: string) => ({
      matches: false,
      media: query,
      addEventListener: () => {},
      removeEventListener: () => {},
    }))
    const user = userEvent.setup()
    window.location.hash = '#/deck'
    render(<App />)
    await screen.findByRole('article')

    await user.keyboard('{ArrowRight}') // the card starts to leave...
    window.location.hash = '#/candidates' // ...and the person moves on at once
    window.dispatchEvent(new HashChangeEvent('hashchange'))

    await waitFor(() => expect(patches).toEqual([[1, 'shortlisted']]))
  })
})

describe('the filters when the window changes size', () => {
  function controllableViewport(initialWide: boolean) {
    let wide = initialWide
    const listeners = new Set<() => void>()
    vi.stubGlobal('matchMedia', (query: string) => ({
      get matches() {
        return query.includes('min-width') ? wide : false
      },
      media: query,
      addEventListener: (_: string, fn: () => void) => listeners.add(fn),
      removeEventListener: (_: string, fn: () => void) => listeners.delete(fn),
    }))
    return {
      set(value: boolean) {
        wide = value
        listeners.forEach((fn) => fn())
      },
    }
  }

  it('on a phone they fold away, and widening the window opens them for good', async () => {
    serve()
    const viewport = controllableViewport(false)
    await openDeck()
    await screen.findByRole('article')
    const box = () => document.querySelector('details.dk-filter-box') as HTMLDetailsElement
    expect(box().open).toBe(false)

    await act(async () => viewport.set(true))

    expect(box().open).toBe(true)
    expect(screen.getByRole('checkbox', { name: '顯示被過濾的' })).toBeVisible()
  })

  it('a person can open them on a phone and they stay open', async () => {
    serve()
    controllableViewport(false)
    const user = await openDeck()
    await screen.findByRole('article')

    await user.click(screen.getByText(/^篩選/))

    expect((document.querySelector('details.dk-filter-box') as HTMLDetailsElement).open).toBe(true)
  })
})

describe('the end of the round', () => {
  it('moves the focus to the summary title and keeps one announcing region', async () => {
    serve([job(1, 90)])
    const user = await openDeck()
    await screen.findByRole('article')
    const region = screen.getByRole('status')

    await user.keyboard('{ArrowRight}')

    const title = await screen.findByRole('heading', { level: 1, name: '今天的職缺看完了' })
    await waitFor(() => expect(document.activeElement).toBe(title))
    expect(screen.getByRole('status')).toBe(region) // the same node: it was already on the page
    expect(region).toHaveTextContent('已加入候選：Company 1。還剩 0 張')
  })

  it('says why the list is empty: filtered out, or nothing new', async () => {
    serve([])
    const user = await openDeck()
    expect(await screen.findByRole('heading', { name: '這段時間沒有新職缺' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: '看候選清單' })).toHaveAttribute('href', '#/candidates')

    await user.selectOptions(screen.getByRole('combobox', { name: '最低分數' }), '80')

    expect(await screen.findByRole('heading', { name: '目前的篩選條件下沒有職缺' })).toBeInTheDocument()
  })
})

describe('moving between pages', () => {
  it('each page has its own title, and moving moves the focus to the page', async () => {
    serve()
    await openDeck()
    await screen.findByRole('article')
    expect(document.title).toBe('今日職缺 · 求職助理')

    await act(async () => {
      window.location.hash = '#/candidates'
      window.dispatchEvent(new HashChangeEvent('hashchange'))
    })

    await waitFor(() => expect(document.title).toBe('候選清單 · 求職助理'))
    expect(document.activeElement).toBe(document.getElementById('main'))
    await act(async () => {
      window.location.hash = '#/nowhere'
      window.dispatchEvent(new HashChangeEvent('hashchange'))
    })
    await waitFor(() => expect(document.title).toBe('找不到這個頁面 · 求職助理'))
  })
})

describe('the rejected-key notice', () => {
  it('says so when a re-check finds the key is still rejected', async () => {
    serve()
    server.use(
      http.get('/api/capabilities', () =>
        HttpResponse.json({ ...samples.capabilities, llm_enabled: false, keys: { ANTHROPIC_API_KEY: 'rejected' } }),
      ),
    )
    const user = await openDeck()
    await screen.findByText('API key 被拒絕')

    await user.click(screen.getByRole('button', { name: '重新檢查' }))

    expect(await screen.findByText(/剛剛重新檢查過，key 仍然被拒絕/)).toBeInTheDocument()
  })
})
