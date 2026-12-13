import { useState } from 'react'
import { rejectedKeys, useCapabilities } from '../hooks/capabilitiesContext'

/**
 * Says so when the language-model features are off, and why, instead of leaving a person to guess
 * (spec R2.4, R3.3). The daily list itself keeps working either way: only the reasons fall back to
 * a template, and the later "prepare application" steps wait for a key.
 */
export function CapabilityBanner() {
  const { capabilities, recheck, checking } = useCapabilities()
  const [rechecked, setRechecked] = useState(false)
  if (!capabilities) return null

  const rejected = rejectedKeys(capabilities)
  if (rejected.length > 0) {
    return (
      <div className="dk-banner dk-banner-bad" role="alert">
        <div>
          <b>API key 被拒絕</b>
          <span>
            更新 <code>.env</code> 裡的 <code>{rejected.join('、')}</code>{' '}
            後重新啟動。在那之前，初篩理由使用模板，「準備投遞」暫停。
            {rechecked && !checking && ' 剛剛重新檢查過，key 仍然被拒絕。'}
          </span>
        </div>
        <button
          type="button"
          onClick={() => {
            setRechecked(true)
            void recheck()
          }}
          disabled={checking}
        >
          {checking ? '檢查中…' : '重新檢查'}
        </button>
      </div>
    )
  }

  if (!capabilities.llm_enabled) {
    const main = capabilities.features.find((f) => f.id === 'jd_parse')
    const missing = main && main.missing.length > 0 ? main.missing.join('、') : 'ANTHROPIC_API_KEY'
    return (
      <div className="dk-banner dk-banner-info" role="status">
        <div>
          <b>LLM 功能未啟用</b>
          <span>
            目前理由由模板產生，分數與篩選照常運作。設定 <code>{missing}</code>{' '}
            後可使用 AI 理由與「準備投遞」。
          </span>
        </div>
      </div>
    )
  }
  return null
}
