import { api } from '../api/client'

/**
 * Connect (or reconnect) the signed-in account's Gmail.
 * The API answers with Google's consent URL and sets an HttpOnly anti-CSRF cookie on this browser,
 * so the page then navigates there itself; Google sends the browser back to #/auth/callback.
 */
export async function connectGmail(): Promise<void> {
  const r = await api.get<{ authorization_url: string }>('/api/auth/google/login')
  window.location.assign(r.authorization_url)
}
