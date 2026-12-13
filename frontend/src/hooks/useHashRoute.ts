import { useCallback, useSyncExternalStore } from 'react'

/** The screens. Hash routing needs no server rewrite rules (nginx serves one index.html). */
export type Route =
  | { name: 'deck' }
  | { name: 'list' }
  | { name: 'candidates' }
  | { name: 'applied' }
  | { name: 'job'; id: number }
  | { name: 'review'; id: number; resumeId: number }
  | { name: 'notfound'; hash: string }

export const DEFAULT_ROUTE: Route = { name: 'deck' }

/** `#/deck`, `#/list`, `#/candidates`, `#/job/12`. An empty hash is the deck. */
export function parseHash(hash: string): Route {
  const path = hash.replace(/^#\/?/, '').replace(/\/+$/, '')
  if (path === '' || path === 'deck') return { name: 'deck' }
  if (path === 'list') return { name: 'list' }
  if (path === 'candidates') return { name: 'candidates' }
  if (path === 'applied') return { name: 'applied' }
  const review = /^job\/(\d+)\/resume\/(\d+)$/.exec(path)
  if (review) return { name: 'review', id: Number(review[1]), resumeId: Number(review[2]) }
  const job = /^job\/(\d+)$/.exec(path)
  if (job) return { name: 'job', id: Number(job[1]) }
  return { name: 'notfound', hash }
}

export function hrefFor(route: Route): string {
  switch (route.name) {
    case 'deck':
      return '#/deck'
    case 'list':
      return '#/list'
    case 'candidates':
      return '#/candidates'
    case 'applied':
      return '#/applied'
    case 'job':
      return `#/job/${route.id}`
    case 'review':
      return `#/job/${route.id}/resume/${route.resumeId}`
    case 'notfound':
      return route.hash
  }
}

function subscribe(onChange: () => void): () => void {
  window.addEventListener('hashchange', onChange)
  return () => window.removeEventListener('hashchange', onChange)
}

/** The current route, kept in step with the address bar (back, forward and reload all work). */
export function useHashRoute(): { route: Route; navigate: (route: Route) => void } {
  const hash = useSyncExternalStore(
    subscribe,
    () => window.location.hash,
    () => '',
  )
  const navigate = useCallback((route: Route) => {
    window.location.hash = hrefFor(route)
  }, [])
  return { route: parseHash(hash), navigate }
}
