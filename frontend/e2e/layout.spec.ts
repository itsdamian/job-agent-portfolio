import { expect, test, type Page } from '@playwright/test'
import { mockApi } from './api.ts'

/** Nothing may stick out sideways: neither the page nor anything on it that is not meant to. */
async function expectNoSidewaysScroll(page: Page) {
  const overflow = await page.evaluate(() => {
    const width = document.documentElement.clientWidth
    const guilty: string[] = []
    if (document.documentElement.scrollWidth > width) guilty.push('the page scrolls sideways')
    for (const el of document.querySelectorAll<HTMLElement>('main *, header *, nav *')) {
      const box = el.getBoundingClientRect()
      if (box.width === 0 || (box.right <= width + 1 && box.left >= -1)) continue
      // inside something that scrolls or clips on purpose it is not visible overflow
      let parent = el.parentElement
      while (parent && parent !== document.body) {
        if (getComputedStyle(parent).overflowX !== 'visible') break
        parent = parent.parentElement
      }
      if (parent === document.body) guilty.push(`${el.tagName}.${el.className}`)
    }
    return guilty.slice(0, 5)
  })
  expect(overflow).toEqual([])
}

/** Text that a clipping box cuts off is invisible to the check above: catch it here. */
async function expectTitlesWhole(page: Page) {
  const cut = await page.evaluate(() =>
    [...document.querySelectorAll<HTMLElement>('main h1, main h2, main h3')]
      // 1px wide is a heading only a screen reader gets
      .filter((el) => {
        if (el.clientWidth <= 1) return false
        // cut off by its own box, or widened past the screen inside a box that clips it
        const right = el.getBoundingClientRect().right
        return el.scrollWidth > el.clientWidth + 1 || right > document.documentElement.clientWidth + 1
      })
      .map((el) => el.textContent?.slice(0, 40)),
  )
  expect(cut).toEqual([])
}

const SCREENS = [
  { name: 'deck', hash: '#/deck', shows: '', shortlisted: false },
  { name: 'list', hash: '#/list', shows: 'Sample Data Co.', shortlisted: false },
  { name: 'candidates', hash: '#/candidates', shows: 'Sample Data Co.', shortlisted: true },
  { name: 'applied', hash: '#/applied', shows: '2026/12/20', shortlisted: false },
]

for (const screen of SCREENS) {
  test(`${screen.name} fits the screen`, async ({ page }, info) => {
    const api = await mockApi(page, { shortlisted: screen.shortlisted })
    await page.goto(`/${screen.hash}`)
    // the deck's button labels are hidden on a phone: ask for the control, not its text
    await expect(
      screen.name === 'deck'
        ? page.getByRole('button', { name: /加入候選/ })
        : page.getByText(screen.shows).first(),
    ).toBeVisible()
    await page.evaluate(() => document.fonts.ready)

    await info.attach(screen.name, {
      body: await page.screenshot({ fullPage: true }),
      contentType: 'image/png',
    })
    await expectNoSidewaysScroll(page)
    await expectTitlesWhole(page)
    expect(api.unknown).toEqual([])
  })
}

test('the navigation tabs sit in one row on a phone', async ({ page }) => {
  test.skip(page.viewportSize()!.width >= 900, 'a side column on a wide screen')
  await mockApi(page)
  await page.goto('/#/deck')
  const tops = await page
    .getByRole('navigation', { name: '主要' })
    .getByRole('link')
    .evaluateAll((links) => links.map((a) => Math.round(a.getBoundingClientRect().top)))
  expect(tops.length).toBeGreaterThan(1)
  expect(new Set(tops).size).toBe(1)
})

// Two style rules once shared a class, which squeezed the card's values to a few characters wide.
test('a salary reads on the card without being chopped up', async ({ page }) => {
  await mockApi(page)
  await page.goto('/#/deck')
  // the second card carries an ordinary salary; the first one is the stress case
  await page.getByRole('button', { name: /加入候選/ }).click()
  const value = page.locator('.dk-pass .dk-facts dd', { hasText: 'per month' })
  await expect(value).toHaveText('NT$90,000 - 120,000 per month')
  const lines = await value.evaluate(
    (el) => el.getBoundingClientRect().height / parseFloat(getComputedStyle(el).lineHeight),
  )
  expect(lines).toBeLessThan(2.5)
})
