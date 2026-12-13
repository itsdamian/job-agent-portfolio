import type { ReactNode } from 'react'
import { FilterContext, useFilterStore } from './filtersContext'

export function FiltersProvider({ children }: { children: ReactNode }) {
  const store = useFilterStore()
  return <FilterContext.Provider value={store}>{children}</FilterContext.Provider>
}
