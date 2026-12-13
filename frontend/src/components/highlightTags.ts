import type { Job } from '../api/types'

/** The tags a person recognises: what the matched experience is about, without repeats. */
export function highlightTags(job: Job): string[] {
  const items = job.screening?.matched_items ?? []
  const tags = items.flatMap((item) => item.tags)
  const named = tags.length > 0 ? tags : items.flatMap((item) => (item.org ? [item.org] : []))
  return [...new Set(named)]
}
