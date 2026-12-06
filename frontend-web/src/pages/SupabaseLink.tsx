import { useEffect, useRef, useState, type FormEvent } from 'react'
import { api, ApiError } from '../api/client'

/** Finishes email confirmation (signs in) or a password reset (asks for a new password). */
export function SupabaseLink({ params, onToken, onDone }: { params: URLSearchParams; onToken: (t: string) => void; onDone: () => void }) {
  const accessToken = params.get('access_token') ?? ''
  const isRecovery = params.get('type') === 'recovery'
  const linkError = params.get('error_description') ?? params.get('error')
  const [error, setError] = useState<string | undefined>(linkError ? `This link did not work: ${linkError}` : undefined)
  const [password, setPassword] = useState('')
  const [busy, setBusy] = useState(false)
  const started = useRef(false)

  useEffect(() => {
    // Take the token out of the address bar and history straight away.
    window.history.replaceState(null, '', `${window.location.pathname}#/`)
    if (started.current || linkError || isRecovery || !accessToken) return
    started.current = true
    api
      .post<{ session_token: string }>('/api/auth/supabase/session', { access_token: accessToken })
      .then((r) => onToken(r.session_token))
      .catch((e) => setError((e as ApiError).message))
  }, [accessToken, isRecovery, linkError, onToken])

  async function savePassword(e: FormEvent) {
    e.preventDefault()
    setBusy(true)
    setError(undefined)
    try {
      const r = await api.post<{ session_token: string }>('/api/auth/password/reset', { access_token: accessToken, password })
      onToken(r.session_token)
    } catch (err) {
      setError((err as ApiError).message)
      setBusy(false)
    }
  }

  return (
    <div className="signin">
      <div className="signin-card" style={{ width: 'min(420px, calc(100vw - 40px))' }}>
        <h1>MailMind</h1>
        {error && (
          <p className="callout callout-danger" role="alert">
            {error}
          </p>
        )}
        {isRecovery && !linkError ? (
          <form className="prefs" onSubmit={savePassword}>
            <div className="field">
              <label htmlFor="new-password">New password</label>
              <input
                id="new-password"
                className="input"
                type="password"
                autoComplete="new-password"
                required
                minLength={8}
                value={password}
                onChange={(e) => setPassword(e.target.value)}
              />
              <span className="field-help">At least 8 characters.</span>
            </div>
            <button type="submit" className="btn btn-primary btn-block" disabled={busy}>
              {busy ? 'Saving…' : 'Set password and sign in'}
            </button>
          </form>
        ) : (
          !error && <p>Confirming your email…</p>
        )}
        {error && (
          <button type="button" className="btn btn-block" onClick={onDone}>
            Back to sign in
          </button>
        )}
      </div>
    </div>
  )
}
