import { useEffect, useState } from 'react'
import { fetchLlmUsage } from '../api/client'
import type { LlmUsage } from '../api/types'

const usd = (value: string) => Number(value).toFixed(2)

/** Today's model spend against the daily cap. Silent when the api cannot say (an older api). */
export function CostPill() {
  const [usage, setUsage] = useState<LlmUsage | null>(null)

  useEffect(() => {
    let current = true
    fetchLlmUsage()
      .then((value) => current && setUsage(value))
      .catch(() => {})
    return () => {
      current = false
    }
  }, [])

  if (!usage) return null
  const atCap = Number(usage.remaining_usd) <= 0
  return (
    <span
      className={`dk-pill${atCap ? ' dk-pill-warn' : ''}`}
      title="今天花在語言模型上的費用，與每日上限"
    >
      今日 US${usd(usage.spent_usd)} / {usd(usage.budget_usd)}
      {atCap ? '（已達上限）' : ''}
    </span>
  )
}
