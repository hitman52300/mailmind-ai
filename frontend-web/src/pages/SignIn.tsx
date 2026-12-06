import { useState } from 'react'
import { api, apiUrl, ApiError } from '../api/client'
import { EmailAuth } from '../components/EmailAuth'
import { Loading } from '../components/States'
import { useResource } from '../lib/useResource'

interface AuthConfig {
  app_name: string
  demo_enabled: boolean
  google_configured: boolean
  email_login_enabled?: boolean
  google_login_url: string
}

export function SignIn({ onToken, reason }: { onToken: (t: string) => void; reason?: string }) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string>()
  const config = useResource((s) => api.get<AuthConfig>('/api/auth/config', undefined, s), 'auth-config')

  async function demo() {
    setBusy(true)
    setError(undefined)
    try {
      const r = await api.post<{ session_token: string }>('/api/auth/demo')
      onToken(r.session_token)
    } catch (e) {
      setError((e as ApiError).message)
      setBusy(false)
    }
  }

  const c = config.data
  return (
    <div className="signin">
      <div className="signin-card">
        <p className="signin-mark" aria-hidden="true">
          M
        </p>
        <h1>MailMind</h1>
        <p className="signin-lede">Reads your college inbox, pulls out the deadlines and tasks, and tells you what to do next.</p>

        {reason && <p className="callout callout-warn">{reason}</p>}
        {(error || config.error) && (
          <p className="callout callout-danger" role="alert">
            {error ?? config.error?.message}
          </p>
        )}

        {config.loading && !c ? (
          <Loading rows={2} label="Connecting" />
        ) : (
          <div className="signin-actions">
            {c?.email_login_enabled && (
              <>
                <EmailAuth onToken={onToken} />
                <p className="fine">or</p>
              </>
            )}
            {c?.google_configured && (
              <a className={`btn btn-block ${c.email_login_enabled ? '' : 'btn-primary'}`} href={apiUrl(c.google_login_url || '/api/auth/google/start')}>
                Sign in with Google
              </a>
            )}
            {(c?.demo_enabled ?? true) && (
              <button type="button" className={`btn btn-block ${c?.google_configured || c?.email_login_enabled ? '' : 'btn-primary'}`} onClick={demo} disabled={busy}>
                {busy ? 'Reading the demo inbox…' : 'Try it with a demo inbox'}
              </button>
            )}
            {c && !c.google_configured && !c.email_login_enabled && !c.demo_enabled && <p className="fine">Sign-in is not configured on this server yet.</p>}
            {busy && <p className="fine">The first visit takes a few seconds while 47 sample emails are analysed.</p>}
          </div>
        )}

        <ul className="promises">
          <li>Read-only access. MailMind never sends, deletes or archives mail.</li>
          <li>Links inside emails are never opened for you.</li>
          <li>Calendar events are only created after you confirm each one.</li>
          <li>Your email is never sold, used for ads, or used to train AI models.</li>
        </ul>
      </div>
      <p className="signin-foot">The demo uses sample emails from a fictional college term. No account needed.</p>
      <p className="signin-foot signin-legal">
        <a href={apiUrl('/about')}>About</a> · <a href={apiUrl('/privacy')}>Privacy policy</a> · <a href={apiUrl('/terms')}>Terms of service</a>
      </p>
    </div>
  )
}
