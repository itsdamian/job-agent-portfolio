import { useSyncExternalStore } from 'react'

/** Whether a media query matches right now, and keeps matching as the window changes (a rotated tablet, a resized window). */
export function useMediaQuery(query: string, whenUnknown = false): boolean {
  return useSyncExternalStore(
    (onChange) => {
      if (typeof window.matchMedia !== 'function') return () => {}
      const list = window.matchMedia(query)
      list.addEventListener('change', onChange)
      return () => list.removeEventListener('change', onChange)
    },
    () => (typeof window.matchMedia === 'function' ? window.matchMedia(query).matches : whenUnknown),
    () => whenUnknown,
  )
}
