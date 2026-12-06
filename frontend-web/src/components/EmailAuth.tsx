import { useState, type FormEvent } from 'react'
import { api, ApiError } from '../api/client'

type Mode = 'login' | 'signup' | 'forgot'

/** Email + password accounts (Supabase Auth, through the MailMind API). */
export function EmailAuth({ onToken }: { onToken: (t: string) => void }) {
  const [mode, setMode] = useState<Mode>('login')
  const [name, setName] = useState('')
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string>()
  const [info, setInfo] = useState<string>()

  function switchTo(m: Mode) {
    setMode(m)
    setError(undefined)
    setInfo(undefined)
  }

  async function submit(e: FormEvent) {
    e.preventDefault()
    setBusy(true)
    setError(undefined)
    setInfo(undefined)
    try {
      if (mode === 'forgot') {
        await api.post('/api/auth/password/forgot', { email })
        setInfo('If an account exists for that address, a reset link is on its way. Check your inbox.')
      } else if (mode === 'signup') {
        const r = await api.post<{ session_token?: string; confirmation_required?: boolean }>('/api/auth/signup', { name, email, password })
        if (r.session_token) onToken(r.session_token)
        else setInfo(`We sent a confirmation link to ${email}. Open it to finish creating your account.`)
      } else {
        const r = await api.post<{ session_token: string }>('/api/auth/login', { email, password })
        onToken(r.session_token)
      }
    } catch (err) {
      setError((err as ApiError).message)
    } finally {
      setBusy(false)
    }
  }

  const title = mode === 'signup' ? 'Create account' : mode === 'forgot' ? 'Send reset link' : 'Log in'
  return (
    <form className="prefs" onSubmit={submit} aria-label={title}>
      {error && (
        <p className="callout callout-danger" role="alert">
          {error}
        </p>
      )}
      {info && (
        <p className="callout" role="status">
          {info}
        </p>
      )}
      {mode === 'signup' && (
        <div className="field">
          <label htmlFor="ea-name">Name</label>
          <input id="ea-name" className="input" autoComplete="name" value={name} onChange={(e) => setName(e.target.value)} maxLength={200} />
        </div>
      )}
      <div className="field">
        <label htmlFor="ea-email">Email</label>
        <input id="ea-email" className="input" type="email" autoComplete="email" required value={email} onChange={(e) => setEmail(e.target.value)} />
      </div>
      {mode !== 'forgot' && (
        <div className="field">
          <label htmlFor="ea-password">Password</label>
          <input
            id="ea-password"
            className="input"
            type="password"
            autoComplete={mode === 'signup' ? 'new-password' : 'current-password'}
            required
            minLength={mode === 'signup' ? 8 : 1}
            value={password}
            onChange={(e) => setPassword(e.target.value)}
          />
          {mode === 'signup' && <span className="field-help">At least 8 characters.</span>}
        </div>
      )}
      <button type="submit" className="btn btn-primary btn-block" disabled={busy}>
        {busy ? 'Please wait…' : title}
      </button>
      <p className="fine">
        {mode === 'login' ? (
          <>
            New here?{' '}
            <button type="button" className="link-btn" onClick={() => switchTo('signup')}>
              Create an account
            </button>{' '}
            ·{' '}
            <button type="button" className="link-btn" onClick={() => switchTo('forgot')}>
              Forgot password?
            </button>
          </>
        ) : (
          <>
            {mode === 'signup' ? 'Already have an account? ' : ''}
            <button type="button" className="link-btn" onClick={() => switchTo('login')}>
              Back to log in
            </button>
          </>
        )}
      </p>
    </form>
  )
}
