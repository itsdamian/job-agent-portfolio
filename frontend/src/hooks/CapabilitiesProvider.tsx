import { useCallback, useEffect, useMemo, useState, type ReactNode } from 'react'
import { fetchCapabilities } from '../api/client'
import type { Capabilities } from '../api/types'
import { CapabilityContext } from './capabilitiesContext'

export function CapabilitiesProvider({ children }: { children: ReactNode }) {
  const [capabilities, setCapabilities] = useState<Capabilities | null>(null)
  const [checking, setChecking] = useState(false)

  useEffect(() => {
    let current = true
    fetchCapabilities()
      .then((value) => current && setCapabilities(value))
      .catch(() => {
        // An older api, or one that is down: say nothing rather than guess.
      })
    return () => {
      current = false
    }
  }, [])

  const recheck = useCallback(async () => {
    setChecking(true)
    try {
      setCapabilities(await fetchCapabilities(true))
    } catch {
      // keep what we had
    } finally {
      setChecking(false)
    }
  }, [])

  const value = useMemo(
    () => ({ capabilities, recheck, checking }),
    [capabilities, recheck, checking],
  )
  return <CapabilityContext.Provider value={value}>{children}</CapabilityContext.Provider>
}
