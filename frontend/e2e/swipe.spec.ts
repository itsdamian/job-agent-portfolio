import { expect, test, type Page } from '@playwright/test'
import { mockApi } from './api.ts'

interface Point {
  x: number
  y: number
}

/** A real finger on the touch project (so `touch-action` applies), the mouse on the desktop one. */
async function drag(page: Page, from: Point, to: Point, touch: boolean) {
  const steps = 8
  const at = (i: number) => ({
    x: from.x + ((to.x - from.x) * i) / steps,
    y: from.y + ((to.y - from.y) * i) / steps,
  })
  if (!touch) {
    await page.mouse.move(from.x, from.y)
    await page.mouse.down()
    await page.mouse.move(to.x, to.y, { steps })
    await page.mouse.up()
    return
  }
  const cdp = await page.context().newCDPSession(page)
  const send = (type: 'touchStart' | 'touchMove' | 'touchEnd', points: Point[]) =>
    cdp.send('Input.dispatchTouchEvent', { type, touchPoints: points })
  await send('touchStart', [from])
  for (let i = 1; i <= steps; i += 1) await send('touchMove', [at(i)])
  await send('touchEnd', [])
  await cdp.detach()
}

const GESTURES = [
  { name: 'right shortlists', area: 'card', dx: 0.6, dy: 0, sends: 'shortlisted' },
  { name: 'left dismisses', area: 'card', dx: -0.6, dy: 0, sends: 'dismissed' },
  { name: 'up from the score looks again later', area: 'score', dx: 0, dy: -0.6, sends: 'seen' },
]

for (const gesture of GESTURES) {
  test(`swiping ${gesture.name}`, async ({ page, hasTouch }) => {
    const api = await mockApi(page)
    await page.goto('/#/deck')
    const score = page.locator('[data-swipe-up]').first()
    await expect(score).toBeVisible()
    // The card is what holds the score area; its title is a safe place to put a finger.
    const title = page.getByRole('heading', { level: 2 }).first()
    const start = await (gesture.area === 'score' ? score : title).boundingBox()
    // Well past the third of the card a swipe needs, starting on the side it moves away from.
    const along = gesture.dx < 0 ? 0.8 : 0.2
    const from = { x: start!.x + start!.width * along, y: start!.y + start!.height / 2 }
    const card = (await title.boundingBox())!.width
    const to = { x: from.x + gesture.dx * card, y: Math.max(1, from.y + gesture.dy * card) }

    await drag(page, from, to, !!hasTouch)

    await expect.poll(() => api.triaged).toEqual([[99, gesture.sends]])
  })
}

test('a short drag changes nothing', async ({ page, hasTouch }) => {
  const api = await mockApi(page)
  await page.goto('/#/deck')
  const box = (await page.getByRole('heading', { level: 2 }).first().boundingBox())!
  const from = { x: box.x + 40, y: box.y + box.height / 2 }

  await drag(page, from, { x: from.x + 30, y: from.y }, !!hasTouch)
  await page.waitForTimeout(400)

  expect(api.triaged).toEqual([])
})
