import { useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { api, ApiError } from '../api/client'
import { CATEGORIES, type DraftReply, type EmailDetail } from '../api/types'
import { useApp } from '../lib/app'
import { humanType, pct, senderAddress, senderName } from '../lib/format'
import { useResource } from '../lib/useResource'
import { PriorityMark, Tag, securityTone } from './Bits'
import { useCalendarFlow } from './CalendarFlow'
import { useNotify } from './Notice'
import { Async } from './States'

const INTENTS: [string, string][] = [
  ['professional', 'General reply'],
  ['accept', 'Accept'],
  ['decline', 'Decline'],
  ['clarify', 'Ask for clarification'],
  ['follow_up', 'Follow up'],
]

const FACTOR_LABELS: Record<string, string> = {
  sender_relevance: 'Sender',
  content_relevance: 'Content',
  urgency: 'Urgency',
  action_required: 'Action needed',
  deadline_proximity: 'Deadline nearness',
  consequence: 'Consequence',
  new_opportunity: 'Opportunity',
}

export function EmailReader({ id, backTo, onRead }: { id: number; backTo: string; onRead?: (id: number) => void }) {
  const res = useResource((s) => api.get<EmailDetail>(`/api/emails/${id}`, undefined, s), `email-${id}`)
  const [panel, setPanel] = useState<'none' | 'reply' | 'correct'>('none')

  // Mark as read once, the first time it is opened. Failure here is harmless, so it is not reported.
  const marked = useRef(false)
  const onReadRef = useRef(onRead)
  useEffect(() => {
    onReadRef.current = onRead
  })
  const unread = res.data ? !res.data.is_read : false
  useEffect(() => {
    if (!unread || marked.current) return
    marked.current = true
    api.patch(`/api/emails/${id}`, { is_read: true }).then(() => onReadRef.current?.(id), () => {})
  }, [unread, id])

  return (
    <article className="message">
      <div className="message-bar">
        <Link to={backTo} className="btn btn-quiet btn-small back-btn">
          ← Back
        </Link>
        <span className="spacer" />
        <button type="button" className={`btn btn-small ${panel === 'reply' ? 'pressed' : ''}`} aria-expanded={panel === 'reply'} onClick={() => setPanel(panel === 'reply' ? 'none' : 'reply')}>
          Draft a reply
        </button>
        <button type="button" className={`btn btn-small ${panel === 'correct' ? 'pressed' : ''}`} aria-expanded={panel === 'correct'} onClick={() => setPanel(panel === 'correct' ? 'none' : 'correct')}>
          Correct label
        </button>
      </div>
      <Async res={res} rows={10}>
        {(m) => (
          <div className="message-scroll">
            {panel === 'reply' && <ReplyPanel email={m} onClose={() => setPanel('none')} />}
            {panel === 'correct' && (
              <CorrectPanel
                email={m}
                onDone={(updated) => {
                  // The correct endpoint returns the email without its dates and tasks, so keep ours.
                  res.setData((prev) => (prev ? { ...prev, ...updated } : updated))
                  setPanel('none')
                }}
              />
            )}
            <MessageBody m={m} onChanged={res.reload} />
          </div>
        )}
      </Async>
    </article>
  )
}

function MessageBody({ m, onChanged }: { m: EmailDetail; onChanged: () => void }) {
  const cal = useCalendarFlow(onChanged)
  const risky = m.security === 'Phishing' || m.security === 'Suspicious'
  const [showFactors, setShowFactors] = useState(false)

  return (
    <>
      <header className="message-head">
        <h1>{m.subject || '(no subject)'}</h1>
        <div className="message-from">
          <span className="from-name">{senderName(m.sender)}</span> <span className="from-addr">&lt;{senderAddress(m.sender)}&gt;</span>
        </div>
        <div className="message-meta">
          {m.recipient && <span>To {senderName(m.recipient)}</span>}
          <span>{m.received_human}</span>
        </div>
        <div className="message-tags">
          <PriorityMark priority={m.priority} withLabel />
          <Tag>{m.category}</Tag>
          {m.security !== 'Legitimate' && <Tag tone={securityTone(m.security)}>{m.security}</Tag>}
          {(m.user_category_override || m.user_security_override) && <Tag tone="accent">Corrected by you</Tag>}
        </div>
      </header>

      {m.security !== 'Legitimate' && m.security !== 'Promotional' && (
        <div className={`callout ${m.security === 'Phishing' ? 'callout-danger' : 'callout-warn'}`} role="note">
          <p className="callout-title">
            {m.security === 'Phishing' ? 'This looks like a phishing attempt.' : `Marked as ${m.security.toLowerCase()}.`} {m.risk_level !== 'None' && `Risk: ${m.risk_level}.`}
          </p>
          <p>{m.security_recommendation}</p>
          {(m.security_reasons ?? []).length > 0 && (
            <ul>
              {(m.security_reasons ?? []).map((r, i) => (
                <li key={i}>{r}</li>
              ))}
            </ul>
          )}
        </div>
      )}

      {m.processing_error && <p className="callout callout-warn">MailMind could not fully analyse this email: {m.processing_error}</p>}

      <section className="reading" aria-label="MailMind's reading">
        <p className="reading-label">In short</p>
        <p className="reading-summary">{m.summary}</p>
        {m.required_action && m.required_action !== 'Do not act on this email.' && (
          <p className="reading-action">
            <span className="reading-label-inline">You need to</span> {m.required_action}
          </p>
        )}
        {(m.importance_reasons ?? []).length > 0 && (
          <div className="reading-why">
            <p className="reading-label">
              Why it is {m.priority.toLowerCase()} priority <span className="score">score {m.importance_score}/100</span>
            </p>
            <ul>
              {(m.importance_reasons ?? []).map((r, i) => (
                <li key={i}>{r}</li>
              ))}
            </ul>
            <button type="button" className="link-btn" aria-expanded={showFactors} onClick={() => setShowFactors((s) => !s)}>
              {showFactors ? 'Hide the breakdown' : 'Show the breakdown'}
            </button>
            {showFactors && (
              <table className="factors">
                <tbody>
                  {Object.entries(m.importance_factors ?? {}).map(([k, v]) => (
                    <tr key={k}>
                      <th scope="row">{FACTOR_LABELS[k] ?? humanType(k)}</th>
                      <td>
                        <span className="bar" aria-hidden="true">
                          <span style={{ width: `${Math.max(0, Math.min(100, v))}%` }} />
                        </span>
                      </td>
                      <td className="num">{Math.round(v)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
            <p className="fine">
              {m.classification_reason} (confidence {pct(m.category_confidence)})
            </p>
          </div>
        )}
      </section>

      {((m.deadlines ?? []).length > 0 || (m.tasks ?? []).length > 0) && (
        <section className="extracted" aria-label="Dates and tasks found in this email">
          {(m.deadlines ?? []).length > 0 && (
            <>
              <p className="reading-label">Dates</p>
              <ul className="extracted-list">
                {(m.deadlines ?? []).map((d) => (
                  <li key={d.id} className={d.status === 'Superseded' || d.status === 'Cancelled' ? 'stale' : ''}>
                    <div>
                      <p className="x-title">
                        {d.title} <span className="x-kind">{d.kind === 'event' ? 'event' : 'deadline'}</span>
                      </p>
                      <p className="x-when">
                        {d.deadline_human ?? 'Date not given'}
                        {d.relative && d.deadline_human ? ` · ${d.relative}` : ''}
                        {d.status !== 'Pending' && ` · ${d.status}`}
                      </p>
                      {d.needs_verification && <p className="x-verify">Check this date: {d.verification_reason}</p>}
                      <blockquote className="evidence">{d.evidence}</blockquote>
                    </div>
                    {d.deadline && d.status === 'Pending' && (
                      <div className="x-actions">
                        <button type="button" className="btn btn-small" onClick={() => cal.start(d.id)} disabled={cal.busy}>
                          Add to calendar
                        </button>
                      </div>
                    )}
                  </li>
                ))}
              </ul>
            </>
          )}
          {(m.tasks ?? []).length > 0 && (
            <>
              <p className="reading-label">Tasks</p>
              <ul className="extracted-list">
                {(m.tasks ?? []).map((t) => (
                  <li key={t.id} className={t.status !== 'Pending' ? 'stale' : ''}>
                    <div>
                      <p className="x-title">{t.title}</p>
                      <p className="x-when">
                        {t.deadline_human ? `By ${t.deadline_human}` : 'No date'} · {t.status}
                        {!t.mandatory && ' · optional'}
                      </p>
                    </div>
                  </li>
                ))}
              </ul>
            </>
          )}
          {(m.changes ?? []).map((c, i) => (
            <p key={i} className="change-note">
              <span className={`change-type change-${c.type}`}>{c.type}</span> {c.note}
            </p>
          ))}
        </section>
      )}

      <section className="body" aria-label="Original message">
        <div className="body-text">{m.body}</div>
        {(m.links ?? []).length > 0 && (
          <div className="links">
            <p className="reading-label">Links in this email</p>
            {risky && <p className="fine">Links are shown as text because this email looks unsafe. The real destination is what matters, not the text shown.</p>}
            <ul>
              {(m.links ?? []).map((l, i) => (
                <li key={i}>
                  {risky ? (
                    <>
                      <span className="link-text">Shown as: {l.text || l.url}</span>
                      <code className="link-url">Goes to: {l.url}</code>
                    </>
                  ) : (
                    <a href={l.url} target="_blank" rel="noopener noreferrer nofollow">
                      {l.text && l.text !== l.url ? `${l.text} (${l.url})` : l.url}
                    </a>
                  )}
                </li>
              ))}
            </ul>
          </div>
        )}
        {(m.attachments ?? []).length > 0 && (
          <div className="links">
            <p className="reading-label">Attachments</p>
            <ul>
              {(m.attachments ?? []).map((a, i) => (
                <li key={i}>{a.filename ?? a.name ?? 'Attachment'}</li>
              ))}
            </ul>
          </div>
        )}
      </section>
      {cal.dialog}
    </>
  )
}

function ReplyPanel({ email, onClose }: { email: EmailDetail; onClose: () => void }) {
  const notify = useNotify()
  const { status } = useApp()
  const [intent, setIntent] = useState('professional')
  const [instructions, setInstructions] = useState('')
  const [draft, setDraft] = useState<DraftReply>()
  const [text, setText] = useState('')
  const [busy, setBusy] = useState(false)

  async function generate(e: React.FormEvent) {
    e.preventDefault()
    setBusy(true)
    try {
      const d = await api.post<DraftReply>(`/api/emails/${email.id}/draft-reply`, { intent, instructions })
      setDraft(d)
      setText(d.draft)
    } catch (err) {
      notify((err as ApiError).message, 'error')
    } finally {
      setBusy(false)
    }
  }

  async function copy() {
    try {
      await navigator.clipboard.writeText(text)
      notify('Reply copied. Paste it into your mail app to send.')
    } catch {
      notify('Could not copy. Select the text and copy it yourself.', 'error')
    }
  }

  const mailto = draft ? `mailto:${encodeURIComponent(senderAddress(draft.to))}?subject=${encodeURIComponent(draft.subject)}&body=${encodeURIComponent(text)}` : ''
  const isRisky = email.security === 'Phishing' || email.security === 'Spam'

  return (
    <section className="panel" aria-label="Draft a reply">
      <div className="panel-head">
        <h2>Draft a reply</h2>
        <button type="button" className="icon-btn" aria-label="Close" onClick={onClose}>
          ×
        </button>
      </div>
      {isRisky && <p className="callout callout-warn">This email was flagged as {email.security.toLowerCase()}. It is usually safest not to reply.</p>}
      <form className="form-grid" onSubmit={generate}>
        <label htmlFor="intent">Kind of reply</label>
        <select id="intent" className="select" value={intent} onChange={(e) => setIntent(e.target.value)}>
          {INTENTS.map(([v, l]) => (
            <option key={v} value={v}>
              {l}
            </option>
          ))}
        </select>
        <label htmlFor="instr">Anything to mention</label>
        <input id="instr" className="input" maxLength={1000} placeholder="e.g. I can come after 4 pm" value={instructions} onChange={(e) => setInstructions(e.target.value)} />
        <div className="form-actions">
          <button type="submit" className="btn btn-primary btn-small" disabled={busy}>
            {busy ? 'Writing…' : draft ? 'Write again' : 'Write draft'}
          </button>
          {status && !status.llm_available && <span className="fine">Using templates (no language model connected).</span>}
        </div>
      </form>
      {draft && (
        <div className="draft">
          <p className="draft-meta">
            To {draft.to}
            <br />
            Subject: {draft.subject}
          </p>
          <label className="visually-hidden" htmlFor="draft-text">
            Reply text
          </label>
          <textarea id="draft-text" className="textarea" rows={9} value={text} onChange={(e) => setText(e.target.value)} />
          <div className="form-actions">
            <button type="button" className="btn btn-small" onClick={copy}>
              Copy text
            </button>
            <a className="btn btn-small" href={mailto}>
              Open in mail app
            </a>
            <span className="fine">MailMind never sends mail for you.</span>
          </div>
        </div>
      )}
    </section>
  )
}

function CorrectPanel({ email, onDone }: { email: EmailDetail; onDone: (m: EmailDetail) => void }) {
  const notify = useNotify()
  const [category, setCategory] = useState(email.category)
  const [security, setSecurity] = useState(['Spam', 'Phishing', 'Promotional'].includes(email.security) ? email.security : 'Legitimate')
  const [busy, setBusy] = useState(false)

  async function save(e: React.FormEvent) {
    e.preventDefault()
    setBusy(true)
    try {
      const body: Record<string, string> = {}
      if (category !== email.category) body.category = category
      if (security !== email.security) body.security = security
      if (!Object.keys(body).length) return onDone(email)
      const updated = await api.post<EmailDetail>(`/api/emails/${email.id}/correct`, body)
      notify('Thanks. MailMind will use this correction.')
      onDone(updated)
    } catch (err) {
      notify((err as ApiError).message, 'error')
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="panel" aria-label="Correct the label">
      <div className="panel-head">
        <h2>Correct the label</h2>
        <button type="button" className="icon-btn" aria-label="Close" onClick={() => onDone(email)}>
          ×
        </button>
      </div>
      <form className="form-grid" onSubmit={save}>
        <label htmlFor="c-cat">Category</label>
        <select id="c-cat" className="select" value={category} onChange={(e) => setCategory(e.target.value)}>
          {CATEGORIES.map((c) => (
            <option key={c}>{c}</option>
          ))}
        </select>
        <label htmlFor="c-sec">This email is</label>
        <select id="c-sec" className="select" value={security} onChange={(e) => setSecurity(e.target.value)}>
          <option value="Legitimate">Legitimate</option>
          <option value="Promotional">Promotional</option>
          <option value="Spam">Spam</option>
          <option value="Phishing">Phishing</option>
        </select>
        <div className="form-actions">
          <button type="submit" className="btn btn-primary btn-small" disabled={busy}>
            Save
          </button>
        </div>
      </form>
    </section>
  )
}
