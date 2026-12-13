import { useState, useSyncExternalStore } from 'react'
import { isUnauthorized, setToken, subscribeAuth } from '../api/auth'

/**
 * Shown when the api answers 401 (it runs with JOBAGENT_AUTH_MODE=token). The token is kept in
 * this tab only and sent as a header; it is never put in an address or a link.
 */
export function TokenPrompt() {
  const needed = useSyncExternalStore(subscribeAuth, isUnauthorized, () => false)
  const [value, setValue] = useState('')
  if (!needed) return null
  return (
    <form
      className="dk-banner dk-banner-bad"
      role="alert"
      aria-label="輸入存取 token"
      onSubmit={(e) => {
        e.preventDefault()
        if (!value.trim()) return
        setToken(value.trim())
        window.location.reload()
      }}
    >
      <div>
        <b>需要存取 token</b>
        <span>
          這個 API 要求 token（<code>JOBAGENT_API_TOKEN</code>）。token 只存在這個分頁，關掉就消失。
        </span>
        <label>
          Token
          <input
            type="password"
            autoComplete="off"
            value={value}
            onChange={(e) => setValue(e.target.value)}
          />
        </label>
      </div>
      <button type="submit">儲存並重新載入</button>
    </form>
  )
}
