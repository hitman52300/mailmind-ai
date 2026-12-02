import { useEffect, useRef, useState } from 'react'
import { NavLink, Outlet, useLocation } from 'react-router-dom'
import { api, ApiError } from '../api/client'
import type { Dashboard } from '../api/types'
import { useApp } from '../lib/app'
import { useResource } from '../lib/useResource'
import { useNotify } from './Notice'

const NAV = [
  { to: '/', label: 'Today', end: true },
  { to: '/inbox', label: 'Inbox' },
  { to: '/important', label: 'Important' },
  { to: '/tasks', label: 'Tasks' },
  { to: '/deadlines', label: 'Deadlines' },
  { to: '/assistant', label: 'Ask MailMind' },
  { to: '/security', label: 'Security' },
]

export function Layout() {
  const { status, refreshStatus } = useApp()
  const notify = useNotify()
  const loc = useLocation()
  const [menuOpen, setMenuOpen] = useState(false)
  const [syncing, setSyncing] = useState(false)
  const counts = useResource((s) => api.get<Dashboard>('/api/emails/dashboard', undefined, s), `nav-${status?.sync.last_sync}`)

  useEffect(() => {
    setMenuOpen(false)
  }, [loc.pathname])

  // A fresh Gmail account has never been fetched: do it once, straight away.
  const autoSynced = useRef(false)
  useEffect(() => {
    if (status?.sync.status === 'never' && !autoSynced.current) {
      autoSynced.current = true
      void sync()
    }
  })

  async function sync() {
    setSyncing(true)
    try {
      const r = await api.post<{ ok?: boolean; stored?: number; error?: string }>('/api/emails/sync')
      if (r.ok === false) notify(r.error || 'Could not check for new mail.', 'error')
      else notify(r.stored ? `${r.stored} new ${r.stored === 1 ? 'email' : 'emails'} analysed.` : 'No new mail.')
      refreshStatus()
      counts.reload()
    } catch (e) {
      notify((e as ApiError).message, 'error')
    } finally {
      setSyncing(false)
    }
  }

  const st = counts.data?.stats
  const badge: Record<string, number | undefined> = {
    '/important': st?.critical,
    '/tasks': st?.pending_tasks,
    '/security': st ? st.spam + st.suspicious : undefined,
  }

  return (
    <div className={`shell ${menuOpen ? 'menu-open' : ''}`}>
      <a href="#main" className="skip-link">
        Skip to content
      </a>
      <aside className="sidebar" aria-label="Main">
        <div className="brand">
          <span className="brand-mark" aria-hidden="true">
            M
          </span>
          <span className="brand-name">MailMind</span>
          <button type="button" className="menu-btn" aria-expanded={menuOpen} aria-controls="primary-nav" onClick={() => setMenuOpen((o) => !o)}>
            {menuOpen ? 'Close' : 'Menu'}
          </button>
        </div>
        <nav id="primary-nav" className="nav">
          <ul>
            {NAV.map((n) => (
              <li key={n.to}>
                <NavLink to={n.to} end={n.end} className={({ isActive }) => `nav-link ${isActive ? 'active' : ''}`}>
                  <span>{n.label}</span>
                  {badge[n.to] ? <span className="nav-count">{badge[n.to]}</span> : null}
                </NavLink>
              </li>
            ))}
          </ul>
          <div className="nav-foot">
            <button type="button" className="btn btn-block" onClick={sync} disabled={syncing}>
              {syncing || status?.sync.status === 'running' ? 'Checking for mail…' : 'Check for new mail'}
            </button>
            <p className="sync-line">
              {status?.sync.status === 'error' ? <span className="text-danger">Last check failed: {status.sync.error}</span> : status?.sync.last_sync ? `Last checked ${status.sync.last_sync}` : 'Not checked yet'}
            </p>
            <NavLink to="/settings" className={({ isActive }) => `nav-link nav-settings ${isActive ? 'active' : ''}`}>
              <span className="who">
                <span className="who-name">{status?.user.name ?? 'Account'}</span>
                <span className="who-mail">{status?.user.email}</span>
              </span>
            </NavLink>
          </div>
        </nav>
      </aside>
      <main id="main" className="main" tabIndex={-1}>
        {status?.mode === 'demo' && (
          <div className="demo-strip">
            Demo inbox. The clock is fixed at {status.now} so the sample deadlines line up.
          </div>
        )}
        <Outlet />
      </main>
    </div>
  )
}
