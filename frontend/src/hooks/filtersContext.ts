import { createContext, useContext, useMemo, useState } from 'react'

/** The filters the card deck and the list share (spec R9.1): switching view keeps them. */
export interface Filters {
  days: 1 | 7
  includeFiltered: boolean
  includeDismissed: boolean
  minScore: number
}

export const DEFAULT_FILTERS: Filters = {
  days: 1,
  includeFiltered: false,
  includeDismissed: false,
  minScore: 0,
}

export interface FilterStore {
  filters: Filters
  setFilters: (patch: Partial<Filters>) => void
}

export const FilterContext = createContext<FilterStore | null>(null)

/** A store that lives in the calling component. The provider uses it; so does a page without one. */
export function useFilterStore(): FilterStore {
  const [filters, setAll] = useState<Filters>(DEFAULT_FILTERS)
  return useMemo(
    () => ({ filters, setFilters: (patch) => setAll((current) => ({ ...current, ...patch })) }),
    [filters],
  )
}

/**
 * The shared filters. Without a provider (a page rendered on its own, as the tests do) the page
 * keeps its own, so nothing depends on where it is mounted.
 */
export function useFilters(): FilterStore {
  const own = useFilterStore()
  return useContext(FilterContext) ?? own
}
