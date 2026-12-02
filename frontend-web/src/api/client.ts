// Thin wrapper around fetch for the MailMind API.
// The session token lives in sessionStorage and is sent as X-Session-Token.

const BASE = (import.meta.env.VITE_API_BASE as string | undefined)?.replace(/\/$/, '') ?? ''
const TOKEN_KEY = 'mailmind.session'

export class ApiError extends Error {
  status: number
  constructor(status: number, message: string) {
    super(message)
    this.status = status
  }
}

type Listener = () => void
const unauthorizedListeners = new Set<Listener>()

export const session = {
  get token(): string | null {
    return sessionStorage.getItem(TOKEN_KEY)
  },
  set(token: string) {
    sessionStorage.setItem(TOKEN_KEY, token)
  },
  clear() {
    sessionStorage.removeItem(TOKEN_KEY)
  },
  onUnauthorized(fn: Listener) {
    unauthorizedListeners.add(fn)
    return () => {
      unauthorizedListeners.delete(fn)
    }
  },
}

export function apiUrl(path: string): string {
  return `${BASE}${path}`
}

function describe(status: number, detail: unknown): string {
  if (typeof detail === 'string' && detail) return detail
  if (Array.isArray(detail) && detail[0]?.msg) return String(detail[0].msg)
  if (status === 0) return 'Could not reach the MailMind server. Check that it is running.'
  if (status >= 500) return 'The server ran into a problem. Try again in a moment.'
  if (status === 404) return 'That item no longer exists.'
  return `Request failed (${status}).`
}

type Query = Record<string, string | number | boolean | null | undefined | (string | number)[]>

function withQuery(path: string, query?: Query): string {
  if (!query) return path
  const qs = new URLSearchParams()
  for (const [k, v] of Object.entries(query)) {
    if (v === undefined || v === null || v === '') continue
    if (Array.isArray(v)) v.forEach((x) => qs.append(k, String(x)))
    else qs.append(k, String(v))
  }
  const s = qs.toString()
  return s ? `${path}?${s}` : path
}

async function raw(method: string, path: string, opts: { body?: unknown; query?: Query; signal?: AbortSignal } = {}) {
  const headers: Record<string, string> = { Accept: 'application/json' }
  const token = session.token
  if (token) headers['X-Session-Token'] = token
  if (opts.body !== undefined) headers['Content-Type'] = 'application/json'
  let res: Response
  try {
    res = await fetch(apiUrl(withQuery(path, opts.query)), {
      method,
      headers,
      body: opts.body !== undefined ? JSON.stringify(opts.body) : undefined,
      signal: opts.signal,
    })
  } catch (err) {
    if ((err as Error).name === 'AbortError') throw err
    throw new ApiError(0, describe(0, null))
  }
  if (res.status === 401 && token) {
    session.clear()
    unauthorizedListeners.forEach((fn) => fn())
  }
  if (!res.ok) {
    let detail: unknown = null
    try {
      detail = (await res.json()).detail
    } catch {
      /* body was not JSON */
    }
    let message = describe(res.status, detail)
    if (res.status === 429) {
      const wait = res.headers.get('Retry-After')
      message = `Too many requests. Try again${wait ? ` in ${wait} seconds` : ' shortly'}.`
    }
    const rid = res.headers.get('X-Request-ID')
    if (res.status >= 500 && rid) message += ` (reference ${rid})`
    throw new ApiError(res.status, message)
  }
  return res
}

export const api = {
  async get<T>(path: string, query?: Query, signal?: AbortSignal): Promise<T> {
    return (await raw('GET', path, { query, signal })).json()
  },
  async post<T>(path: string, body?: unknown, query?: Query): Promise<T> {
    return (await raw('POST', path, { body: body ?? {}, query })).json()
  },
  async patch<T>(path: string, body: unknown): Promise<T> {
    return (await raw('PATCH', path, { body })).json()
  },
  async del<T>(path: string, query?: Query): Promise<T> {
    return (await raw('DELETE', path, { query })).json()
  },
  async blob(path: string): Promise<Blob> {
    return (await raw('GET', path)).blob()
  },
}
