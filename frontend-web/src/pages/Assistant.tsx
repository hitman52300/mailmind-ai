import { Fragment, useEffect, useRef, useState, type ReactNode } from 'react'
import { Link } from 'react-router-dom'
import { api, ApiError } from '../api/client'
import type { AskResponse, Citation } from '../api/types'
import { PageHead } from '../components/Bits'
import { useCalendarFlow } from '../components/CalendarFlow'
import { useNotify } from '../components/Notice'
import { senderName } from '../lib/format'

interface Turn {
  role: 'user' | 'assistant'
  content: string
  citations?: Citation[]
  actions?: AskResponse['actions']
  grounded?: boolean
  error?: boolean
}

const SUGGESTIONS = ['What should I do next?', 'What is due this week?', 'Have any exam dates changed?', 'Which emails still need a reply?', 'Summarise the placement emails']
const SESSION_KEY = 'mailmind.chat'

function newSessionId() {
  return `web-${Math.random().toString(36).slice(2, 10)}`
}

export function Assistant() {
  const [sessionId, setSessionId] = useState(() => sessionStorage.getItem(SESSION_KEY) ?? newSessionId())
  const [turns, setTurns] = useState<Turn[]>([])
  const [question, setQuestion] = useState('')
  const [busy, setBusy] = useState(false)
  const endRef = useRef<HTMLDivElement>(null)
  const inputRef = useRef<HTMLTextAreaElement>(null)
  const cal = useCalendarFlow()

  useEffect(() => {
    sessionStorage.setItem(SESSION_KEY, sessionId)
    api
      .get<{ role: 'user' | 'assistant'; content: string }[]>('/api/assistant/history', { session_id: sessionId })
      .then((h) => setTurns((t) => (t.length ? t : h.map((x) => ({ role: x.role, content: x.content })))))
      .catch(() => {})
  }, [sessionId])

  useEffect(() => {
    endRef.current?.scrollIntoView({ block: 'end', behavior: 'smooth' })
  }, [turns, busy])

  async function ask(q: string) {
    const text = q.trim()
    if (!text || busy) return
    setQuestion('')
    setTurns((t) => [...t, { role: 'user', content: text }])
    setBusy(true)
    try {
      const r = await api.post<AskResponse>('/api/assistant/ask', { question: text.slice(0, 1000), session_id: sessionId })
      setTurns((t) => [...t, { role: 'assistant', content: r.answer, citations: r.citations, actions: r.actions, grounded: r.grounded }])
    } catch (e) {
      setTurns((t) => [...t, { role: 'assistant', content: (e as ApiError).message, error: true }])
    } finally {
      setBusy(false)
      inputRef.current?.focus()
    }
  }

  function reset() {
    setTurns([])
    setSessionId(newSessionId())
  }

  return (
    <div className="page page-chat">
      <PageHead title="Ask MailMind" kicker="Answers come only from your email, with the sources listed">
        {turns.length > 0 && (
          <button type="button" className="btn btn-small" onClick={reset}>
            New conversation
          </button>
        )}
      </PageHead>

      <div className="chat" aria-live="polite">
        {turns.length === 0 && !busy && (
          <div className="chat-intro">
            <p>Ask about deadlines, exams, placements or anything else in your inbox. Some things to try:</p>
            <ul className="suggestions">
              {SUGGESTIONS.map((s) => (
                <li key={s}>
                  <button type="button" className="suggestion" onClick={() => ask(s)}>
                    {s}
                  </button>
                </li>
              ))}
            </ul>
          </div>
        )}
        {turns.map((t, i) => (
          <div key={i} className={`turn turn-${t.role} ${t.error ? 'turn-error' : ''}`}>
            <p className="turn-who">{t.role === 'user' ? 'You' : 'MailMind'}</p>
            <div className="turn-text">{t.role === 'assistant' ? withCitations(t.content, t.citations, i) : t.content}</div>
            {t.actions && t.actions.length > 0 && (
              <div className="turn-actions">
                {t.actions.map((a, j) =>
                  a.type === 'add_to_calendar' && a.payload.deadline_id ? (
                    <button key={j} type="button" className="btn btn-small" onClick={() => cal.start(a.payload.deadline_id!)}>
                      {a.label.replace(/ to Google Calendar$/, ' to calendar')}
                    </button>
                  ) : (a.type === 'update_task' || a.type === 'complete_task') && a.payload.task_id ? (
                    <TaskActionButton key={j} label={a.label} taskId={a.payload.task_id} status={a.payload.status ?? 'Completed'} />
                  ) : (a.type === 'open_email' || a.type === 'draft_reply') && a.payload.email_id ? (
                    <Link key={j} className="btn btn-small" to={`/inbox/${a.payload.email_id}`}>
                      {a.type === 'draft_reply' ? a.label.replace(/^Open draft editor$/, 'Open the email to reply') : a.label}
                    </Link>
                  ) : null,
                )}
              </div>
            )}
            {t.citations && t.citations.length > 0 && (
              <ol className="sources">
                {t.citations.map((c, j) => (
                  <li key={j} id={`src-${i}-${j + 1}`}>
                    <Link to={`/inbox/${c.email_id}`}>{c.subject}</Link>
                    <span className="fine">
                      {' '}
                      · {senderName(c.sender)} · {c.received_at}
                    </span>
                  </li>
                ))}
              </ol>
            )}
            {t.role === 'assistant' && t.grounded === false && !t.error && <p className="fine">MailMind could not find this in your email, so it did not guess.</p>}
          </div>
        ))}
        {busy && (
          <div className="turn turn-assistant">
            <p className="turn-who">MailMind</p>
            <p className="typing">Reading your mail…</p>
          </div>
        )}
        <div ref={endRef} />
      </div>

      <form
        className="composer"
        onSubmit={(e) => {
          e.preventDefault()
          ask(question)
        }}
      >
        <label htmlFor="ask" className="visually-hidden">
          Your question
        </label>
        <textarea
          id="ask"
          ref={inputRef}
          className="textarea"
          rows={2}
          maxLength={1000}
          placeholder="Ask about your email"
          value={question}
          onChange={(e) => setQuestion(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && !e.shiftKey) {
              e.preventDefault()
              ask(question)
            }
          }}
        />
        <button type="submit" className="btn btn-primary" disabled={busy || !question.trim()}>
          Ask
        </button>
      </form>
      {cal.dialog}
    </div>
  )
}

/** The assistant proposes task changes; nothing changes until the person presses the button. */
function TaskActionButton({ label, taskId, status }: { label: string; taskId: number; status: string }) {
  const notify = useNotify()
  const [state, setState] = useState<'idle' | 'busy' | 'done'>('idle')
  async function go() {
    setState('busy')
    try {
      await api.patch(`/api/tasks/${taskId}`, { status })
      setState('done')
      notify('Task updated.')
    } catch (e) {
      notify((e as ApiError).message, 'error')
      setState('idle')
    }
  }
  return (
    <button type="button" className="btn btn-small" disabled={state !== 'idle'} onClick={go}>
      {state === 'done' ? 'Done' : label || `Mark task as ${status.toLowerCase()}`}
    </button>
  )
}

/** Turn "[3]" markers into links to the numbered source list. Text stays plain text. */
function withCitations(raw: string, cites: Citation[] | undefined, turn: number): ReactNode {
  const text = raw.replace(/ -> /g, ' → ')
  if (!cites?.length) return text
  return text.split(/(\[\d+\])/g).map((part, i) => {
    const m = part.match(/^\[(\d+)\]$/)
    const n = m ? Number(m[1]) : 0
    if (m && n >= 1 && n <= cites.length)
      return (
        <a key={i} href={`#src-${turn}-${n}`} className="cite" onClick={(e) => { e.preventDefault(); document.getElementById(`src-${turn}-${n}`)?.scrollIntoView({ block: 'nearest' }) }} title={cites[n - 1].subject}>
          {n}
        </a>
      )
    return <Fragment key={i}>{part}</Fragment>
  })
}
