import { useCallback, useEffect, useState } from 'react'
import { HashRouter, Navigate, Route, Routes } from 'react-router-dom'
import { api, session } from './api/client'
import type { Status } from './api/types'
import { Layout } from './components/Layout'
import { NoticeProvider } from './components/Notice'
import { ErrorState, Loading } from './components/States'
import { AppCtx } from './lib/app'
import { Assistant } from './pages/Assistant'
import { AuthCallback } from './pages/AuthCallback'
import { Deadlines } from './pages/Deadlines'
import { Inbox } from './pages/Inbox'
import { Security } from './pages/Security'
import { Settings } from './pages/Settings'
import { SignIn } from './pages/SignIn'
import { readSupabaseLink } from './lib/supabaseLink'
import { SupabaseLink } from './pages/SupabaseLink'
import { Tasks } from './pages/Tasks'
import { Today } from './pages/Today'

function Authed({ onSignOut }: { onSignOut: (reason?: string) => void }) {
  const [status, setStatus] = useState<Status>()
  const [error, setError] = useState<Error>()
  const refreshStatus = useCallback(() => {
    api
      .get<Status>('/api/auth/status')
      .then((s) => {
        setStatus(s)
        setError(undefined)
      })
      .catch(setError)
  }, [])
  useEffect(refreshStatus, [refreshStatus])

  if (error && !status)
    return (
      <div className="center-page">
        <ErrorState error={error} onRetry={refreshStatus} />
      </div>
    )
  if (!status)
    return (
      <div className="center-page">
        <Loading label="Opening your inbox" rows={3} />
      </div>
    )

  return (
    <AppCtx.Provider value={{ status, refreshStatus, signOut: () => onSignOut() }}>
      <Routes>
        <Route element={<Layout />}>
          <Route index element={<Today />} />
          <Route path="inbox" element={<Inbox view="all" />} />
          <Route path="inbox/:emailId" element={<Inbox view="all" />} />
          <Route path="important" element={<Inbox view="important" />} />
          <Route path="important/:emailId" element={<Inbox view="important" />} />
          <Route path="tasks" element={<Tasks />} />
          <Route path="deadlines" element={<Deadlines />} />
          <Route path="assistant" element={<Assistant />} />
          <Route path="security" element={<Security />} />
          <Route path="settings" element={<Settings />} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Route>
      </Routes>
    </AppCtx.Provider>
  )
}

export default function App() {
  const [token, setToken] = useState(session.token)
  const [reason, setReason] = useState<string>()
  const [emailLink, setEmailLink] = useState(readSupabaseLink)

  useEffect(
    () =>
      session.onUnauthorized(() => {
        setReason('Your session has ended. Please sign in again.')
        setToken(null)
      }),
    [],
  )

  const signIn = useCallback((t: string) => {
    setEmailLink(null)
    session.set(t)
    setReason(undefined)
    setToken(t)
  }, [])
  const signOut = (why?: string) => {
    session.clear()
    setReason(why)
    setToken(null)
  }

  if (emailLink) return <SupabaseLink params={emailLink} onToken={signIn} onDone={() => setEmailLink(null)} />

  return (
    <NoticeProvider>
      <HashRouter>
        <Routes>
          <Route path="/auth/callback" element={<AuthCallback onToken={signIn} />} />
          <Route path="*" element={token ? <Authed key={token} onSignOut={signOut} /> : <SignIn onToken={signIn} reason={reason} />} />
        </Routes>
      </HashRouter>
    </NoticeProvider>
  )
}
