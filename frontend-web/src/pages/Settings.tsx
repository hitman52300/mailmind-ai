import { useEffect, useState } from 'react'
import { api, apiUrl, ApiError } from '../api/client'
import { CATEGORIES } from '../api/types'
import { PageHead, SectionHead } from '../components/Bits'
import { Dialog } from '../components/Dialog'
import { useNotify } from '../components/Notice'
import { Async } from '../components/States'
import { useApp } from '../lib/app'
import { connectGmail } from '../lib/gmail'
import { useResource } from '../lib/useResource'

interface Prefs {
  important_senders: string[]
  important_categories: string[]
  timezone: string
  briefing_frequency: 'daily' | 'twice' | 'weekly' | 'off'
  notify_critical: boolean
}

export function Settings() {
  const { status, signOut, refreshStatus } = useApp()
  const notify = useNotify()
  const prefs = useResource((s) => api.get<{ preferences: Prefs }>('/api/settings', undefined, s), 'settings')
  const [confirm, setConfirm] = useState<null | 'data' | 'account'>(null)

  async function logout() {
    try {
      await api.post('/api/auth/logout')
    } catch {
      /* the token is dropped locally either way */
    }
    signOut()
  }

  async function disconnect() {
    try {
      await api.post('/api/auth/disconnect')
      notify('Gmail disconnected and stored access removed.')
      refreshStatus()
    } catch (e) {
      notify((e as ApiError).message, 'error')
    }
  }

  async function connect() {
    try {
      await connectGmail()
    } catch (e) {
      notify((e as ApiError).message, 'error')
    }
  }

  if (!status) return null
  return (
    <div className="page page-narrow">
      <PageHead title="Settings" />

      <section className="settings-block">
        <SectionHead title="Account" />
        <dl className="facts">
          <dt>Name</dt>
          <dd>{status.user.name}</dd>
          <dt>Email</dt>
          <dd>{status.user.email}</dd>
          <dt>Mode</dt>
          <dd>{status.mode === 'demo' ? 'Demo inbox (sample data)' : 'Your Gmail'}</dd>
          <dt>Gmail</dt>
          <dd>{status.gmail_connected ? `Connected, read-only${status.gmail_address ? ` (${status.gmail_address})` : ''}` : 'Not connected'}</dd>
          <dt>Last checked</dt>
          <dd>
            {status.sync.last_sync ?? 'Never'}
            {status.sync.status === 'error' && <span className="text-danger"> · {status.sync.error}</span>}
          </dd>
        </dl>
        <div className="button-row">
          {status.gmail_connected ? (
            <button type="button" className="btn" onClick={disconnect}>
              Disconnect Gmail
            </button>
          ) : (
            status.oauth_configured &&
            status.mode !== 'demo' && (
              <button type="button" className="btn btn-primary" onClick={connect}>
                Connect Gmail
              </button>
            )
          )}
          <button type="button" className="btn" onClick={logout}>
            Sign out
          </button>
        </div>
      </section>

      <section className="settings-block">
        <SectionHead title="Preferences" />
        <Async res={prefs} rows={4}>
          {(p) => <PrefsForm initial={p.preferences} onSaved={(np) => prefs.setData(() => ({ preferences: np }))} />}
        </Async>
      </section>

      <section className="settings-block">
        <SectionHead title="How MailMind is running" />
        <dl className="facts">
          <dt>Language model</dt>
          <dd>{status.llm_available ? status.llm : `Not connected. Using rule-based analysis${status.llm !== 'none' ? ` (${status.llm} is unreachable)` : ''}.`}</dd>
          <dt>Search</dt>
          <dd>
            {status.embedder}, {status.vector_store}
          </dd>
          <dt>Calendar</dt>
          <dd>{status.calendar_write_enabled ? 'Can add events to Google Calendar after you confirm each one' : 'Saves events locally and as .ics files'}</dd>
          <dt>Time zone</dt>
          <dd>{status.timezone}</dd>
        </dl>
      </section>

      <section className="settings-block danger-zone">
        <SectionHead title="Your data" />
        <p>Deleting removes every stored email, deadline, task and conversation from MailMind. Your Gmail is not touched.</p>
        <p className="fine">
          How your Google data is used: <a href={apiUrl('/privacy')}>Privacy policy</a> · <a href={apiUrl('/terms')}>Terms of service</a>. You can also
          remove MailMind's access from your <a href="https://myaccount.google.com/connections" target="_blank" rel="noreferrer">Google Account</a>.
        </p>
        <div className="button-row">
          <button type="button" className="btn btn-danger-quiet" onClick={() => setConfirm('data')}>
            Delete my MailMind data
          </button>
          <button type="button" className="btn btn-danger-quiet" onClick={() => setConfirm('account')}>
            Delete my account
          </button>
        </div>
      </section>

      <DeleteDialog kind={confirm} onClose={() => setConfirm(null)} onDeleted={(k) => (k === 'account' ? signOut() : (refreshStatus(), notify('Your MailMind data was deleted.')))} />
    </div>
  )
}

function PrefsForm({ initial, onSaved }: { initial: Prefs; onSaved: (p: Prefs) => void }) {
  const notify = useNotify()
  const [p, setP] = useState(initial)
  const [senderText, setSenderText] = useState(initial.important_senders.join('\n'))
  const [busy, setBusy] = useState(false)

  async function save(e: React.FormEvent) {
    e.preventDefault()
    setBusy(true)
    try {
      const body = {
        ...p,
        important_senders: senderText
          .split(/[\n,]/)
          .map((s) => s.trim())
          .filter(Boolean)
          .slice(0, 50),
      }
      const r = await api.patch<{ preferences: Prefs }>('/api/settings', body)
      onSaved(r.preferences)
      notify('Preferences saved.')
    } catch (err) {
      notify((err as ApiError).message, 'error')
    } finally {
      setBusy(false)
    }
  }

  const toggleCat = (c: string) =>
    setP((x) => ({ ...x, important_categories: x.important_categories.includes(c) ? x.important_categories.filter((y) => y !== c) : [...x.important_categories, c] }))

  return (
    <form className="prefs" onSubmit={save}>
      <div className="field">
        <label htmlFor="p-senders">Senders who always matter</label>
        <p className="field-help">One address or domain per line. Mail from them is ranked higher.</p>
        <textarea id="p-senders" className="textarea" rows={3} value={senderText} placeholder={'hod.cse@college.edu\nplacements@college.edu'} onChange={(e) => setSenderText(e.target.value)} />
      </div>
      <fieldset className="field">
        <legend>Categories that matter most</legend>
        <div className="checks">
          {CATEGORIES.filter((c) => c !== 'Spam or Unimportant').map((c) => (
            <label key={c} className="check-label">
              <input type="checkbox" checked={p.important_categories.includes(c)} onChange={() => toggleCat(c)} /> {c}
            </label>
          ))}
        </div>
      </fieldset>
      <div className="field-row">
        <div className="field">
          <label htmlFor="p-brief">Briefing</label>
          <select id="p-brief" className="select" value={p.briefing_frequency} onChange={(e) => setP({ ...p, briefing_frequency: e.target.value as Prefs['briefing_frequency'] })}>
            <option value="daily">Every morning</option>
            <option value="twice">Morning and evening</option>
            <option value="weekly">Weekly</option>
            <option value="off">Off</option>
          </select>
        </div>
        <div className="field">
          <label htmlFor="p-tz">Time zone</label>
          <input id="p-tz" className="input" value={p.timezone} onChange={(e) => setP({ ...p, timezone: e.target.value })} placeholder="Asia/Kolkata" />
        </div>
      </div>
      <label className="check-label">
        <input type="checkbox" checked={p.notify_critical} onChange={(e) => setP({ ...p, notify_critical: e.target.checked })} /> Notify me about critical emails
      </label>
      <div className="form-actions">
        <button type="submit" className="btn btn-primary" disabled={busy}>
          {busy ? 'Saving…' : 'Save preferences'}
        </button>
      </div>
    </form>
  )
}

function DeleteDialog({ kind, onClose, onDeleted }: { kind: null | 'data' | 'account'; onClose: () => void; onDeleted: (k: 'data' | 'account') => void }) {
  const notify = useNotify()
  const [typed, setTyped] = useState('')
  const [busy, setBusy] = useState(false)
  useEffect(() => {
    setTyped('')
  }, [kind])

  async function go() {
    if (!kind) return
    setBusy(true)
    try {
      await api.del('/api/auth/account', { confirm: true, keep_account: kind === 'data' ? true : undefined })
      onClose()
      onDeleted(kind)
    } catch (e) {
      notify((e as ApiError).message, 'error')
    } finally {
      setBusy(false)
    }
  }

  return (
    <Dialog
      open={!!kind}
      onClose={onClose}
      title={kind === 'account' ? 'Delete your account?' : 'Delete your MailMind data?'}
      footer={
        <>
          <span className="spacer" />
          <button type="button" className="btn btn-quiet" onClick={onClose}>
            Cancel
          </button>
          <button type="button" className="btn btn-danger" disabled={typed.trim().toLowerCase() !== 'delete' || busy} onClick={go}>
            {busy ? 'Deleting…' : 'Delete permanently'}
          </button>
        </>
      }
    >
      <p>
        {kind === 'account'
          ? 'This removes your account, Gmail access and everything MailMind stored. You will be signed out.'
          : 'This removes every stored email, deadline, task and conversation. You stay signed in and can fetch your mail again.'}{' '}
        This cannot be undone.
      </p>
      <label htmlFor="confirm-del" className="field-help">
        Type <strong>delete</strong> to confirm.
      </label>
      <input id="confirm-del" className="input" value={typed} onChange={(e) => setTyped(e.target.value)} autoComplete="off" />
    </Dialog>
  )
}
