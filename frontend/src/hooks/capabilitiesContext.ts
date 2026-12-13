import { createContext, useContext } from 'react'
import type { Capabilities, FeatureStatus } from '../api/types'

export interface CapabilityStore {
  /** null until the first answer, and when the api has no such endpoint (an older api). */
  capabilities: Capabilities | null
  /** Ask the vendors whether the API keys are accepted (a free request), then refresh. */
  recheck: () => Promise<void>
  checking: boolean
}

export const CapabilityContext = createContext<CapabilityStore>({
  capabilities: null,
  recheck: async () => {},
  checking: false,
})

export function useCapabilities(): CapabilityStore {
  return useContext(CapabilityContext)
}

/** The status of one feature; null while unknown, so nothing is blocked before the api has answered. */
export function featureOf(capabilities: Capabilities | null, id: string): FeatureStatus | null {
  return capabilities?.features.find((f) => f.id === id) ?? null
}

/** The API key variables a real call or an online check found rejected. */
export function rejectedKeys(capabilities: Capabilities | null): string[] {
  return Object.entries(capabilities?.keys ?? {})
    .filter(([, status]) => status === 'rejected')
    .map(([variable]) => variable)
}
