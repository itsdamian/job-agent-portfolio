import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import type { Job } from './api/types'
import { Highlights } from './components/Highlights'
import jobs from './test/samples/jobs.json'

function job(id: number, count: number): Job {
  const sample = jobs.jobs[0] as unknown as Job
  const tags = Array.from({ length: count }, (_, i) => `tag-${i + 1}`)
  return {
    ...sample,
    id,
    screening: {
      ...sample.screening!,
      matched_items: [{ ...sample.screening!.matched_items[0]!, tags }],
    },
  }
}

const chips = () => screen.queryAllByText(/^tag-/)

describe('the matched tags on a card', () => {
  it('shows six and folds the rest into a count that opens them', () => {
    const view = render(<Highlights job={job(1, 16)} />)

    expect(chips()).toHaveLength(6)
    fireEvent.click(screen.getByRole('button', { name: '顯示另外 10 個標籤' }))

    expect(chips()).toHaveLength(16)
    expect(screen.queryByRole('button', { name: /顯示另外/ })).toBeNull()

    view.rerender(<Highlights job={job(2, 16)} />) // the next card starts folded
    expect(chips()).toHaveLength(6)
  })

  it('has no count when everything fits', () => {
    render(<Highlights job={job(1, 6)} />)

    expect(chips()).toHaveLength(6)
    expect(screen.queryByRole('button', { name: /顯示另外/ })).toBeNull()
  })
})
