import { useEffect, useState } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'

/** Landing route for Google sign-in: the API redirects to #/auth/callback?token=… (or ?error=…). */
export function AuthCallback({ onToken }: { onToken: (t: string) => void }) {
  const [params] = useSearchParams()
  const navigate = useNavigate()
  const [error, setError] = useState<string>()

  useEffect(() => {
    const token = params.get('token')
    const err = params.get('error')
    // Remove the token from the address bar and history straight away.
    window.history.replaceState(null, '', `${window.location.pathname}#/`)
    if (token) {
      onToken(token)
      navigate('/', { replace: true, state: { justSignedIn: true } })
    } else {
      setError(err ? `Google sign-in did not finish: ${err}` : 'Google sign-in did not return a session.')
    }
  }, [params, onToken, navigate])

  return (
    <div className="signin">
      <div className="signin-card">
        <h1>MailMind</h1>
        {error ? (
          <>
            <p className="callout callout-danger">{error}</p>
            <Link className="btn btn-block" to="/">
              Back to sign in
            </Link>
          </>
        ) : (
          <p>Finishing sign-in…</p>
        )}
      </div>
    </div>
  )
}
