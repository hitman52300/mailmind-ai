import { useEffect, useRef, useState, type ReactNode } from 'react'
import { NavLink, Outlet, useLocation } from 'react-router-dom'
import { api, ApiError } from '../api/client'
import type { Dashboard } from '../api/types'
import { useApp } from '../lib/app'
import { useResource } from '../lib/useResource'
import { useNotify } from './Notice'

// Thin 1.5px line icons, drawn on a 24px grid.
const ICONS: Record<string, ReactNode> = {
  today: <path d="M12 3v2M12 19v2M4.2 4.2l1.4 1.4M18.4 18.4l1.4 1.4M3 12h2M19 12h2M4.2 19.8l1.4-1.4M18.4 5.6l1.4-1.4M16 12a4 4 0 1 1-8 0 4 4 0 0 1 8 0Z" />,
  inbox: <path d="M3 13h5l1.5 3h5L16 13h5M5.5 5h13L21 13v5a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1v-5l2.5-8Z" />,
  important: <path d="m12 3.5 2.6 5.3 5.9.8-4.3 4.1 1 5.8L12 16.8l-5.2 2.7 1-5.8-4.3-4.1 5.9-.8L12 3.5Z" />,
  tasks: <path d="M9 6h11M9 12h11M9 18h11M4 6l1 1 2-2M4 12l1 1 2-2M4 18l1 1 2-2" />,
  deadlines: <path d="M4 7a2 2 0 0 1 2-2h12a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V7ZM4 10h16M8 3v4M16 3v4" />,
  assistant: <path d="M12 3l1.8 4.6L18.5 9.5l-4.7 1.9L12 16l-1.8-4.6L5.5 9.5l4.7-1.9L12 3ZM18.5 15.5l.8 2 2 .8-2 .8-.8 2-.8-2-2-.8 2-.8.8-2Z" />,
  security: <path d="M12 3 4.5 6v5.5c0 4.5 3.2 8.3 7.5 9.5 4.3-1.2 7.5-5 7.5-9.5V6L12 3Zm-3 9 2 2 4-4" />,
}

const NAV = [
  { to: '/', label: 'Today', icon: 'today', end: true },
  { to: '/inbox', label: 'Inbox', icon: 'inbox' },
  { to: '/important', label: 'Important', icon: 'important' },
  { to: '/tasks', label: 'Tasks', icon: 'tasks' },
  { to: '/deadlines', label: 'Deadlines', icon: 'deadlines' },
  { to: '/assistant', label: 'Ask MailMind', icon: 'assistant' },
  { to: '/security', label: 'Security', icon: 'security' },
]

function NavIcon({ name }: { name: string }) {
  return (
    <svg className="nav-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.5} strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      {ICONS[name]}
    </svg>
  )
}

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
          <span className="brand-name">
            Mail<em>Mind</em>
          </span>
          <button type="button" className="menu-btn" aria-expanded={menuOpen} aria-controls="primary-nav" onClick={() => setMenuOpen((o) => !o)}>
            {menuOpen ? 'Close' : 'Menu'}
          </button>
        </div>
        <nav id="primary-nav" className="nav">
          <p className="nav-label" aria-hidden="true">
            Workspace
          </p>
          <ul>
            {NAV.map((n) => (
              <li key={n.to}>
                <NavLink to={n.to} end={n.end} className={({ isActive }) => `nav-link ${isActive ? 'active' : ''}`}>
                  <NavIcon name={n.icon} />
                  <span className="nav-text">{n.label}</span>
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
              <span className="avatar" aria-hidden="true">
                {(status?.user.name ?? 'A').trim().charAt(0).toUpperCase()}
              </span>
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
