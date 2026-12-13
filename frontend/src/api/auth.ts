// The api's optional bearer token (JOBAGENT_AUTH_MODE=token). It lives in sessionStorage only (gone
// when the tab closes) and is sent as an Authorization header: never in a URL, never in a link.

const KEY = 'jobagent_token'
const listeners = new Set<() => void>()
let rejected = false

export function getToken(): string | null {
  try {
    return window.sessionStorage.getItem(KEY)
  } catch {
    return null
  }
}

export function setToken(token: string | null): void {
  try {
    if (token) window.sessionStorage.setItem(KEY, token)
    else window.sessionStorage.removeItem(KEY)
  } catch {
    // storage unavailable: the token is simply not kept
  }
  rejected = false
  listeners.forEach((fn) => fn())
}

/** The api answered 401: a token is needed (or the one we have is wrong). */
export function markUnauthorized(): void {
  rejected = true
  listeners.forEach((fn) => fn())
}

export function isUnauthorized(): boolean {
  return rejected
}

export function subscribeAuth(fn: () => void): () => void {
  listeners.add(fn)
  return () => listeners.delete(fn)
}

export function authHeaders(): Record<string, string> {
  const token = getToken()
  return token ? { Authorization: `Bearer ${token}` } : {}
}
