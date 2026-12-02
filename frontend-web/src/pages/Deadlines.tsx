import { useState } from 'react'
import { Link } from 'react-router-dom'
import { api, ApiError } from '../api/client'
import type { Deadline, DeadlineChange } from '../api/types'
import { PageHead, PriorityMark, SectionHead, Tag } from '../components/Bits'
import { useCalendarFlow } from '../components/CalendarFlow'
import { useNotify } from '../components/Notice'
import { Async, Empty } from '../components/States'
import { useApp } from '../lib/app'
import { dayKey, humanType, longDay, timeOf } from '../lib/format'
import { useResource } from '../lib/useResource'

const WINDOWS: [string, string][] = [
  ['upcoming', 'Upcoming'],
  ['today', 'Today'],
  ['tomorrow', 'Tomorrow'],
  ['week', 'This week'],
  ['overdue', 'Overdue'],
  ['verify', 'To check'],
  ['completed', 'Done'],
  ['all', 'All'],
]

const EMPTY: Record<string, string> = {
  upcoming: 'No upcoming deadlines or events.',
  today: 'Nothing due today.',
  tomorrow: 'Nothing due tomorrow.',
  week: 'Nothing else due this week.',
  overdue: 'Nothing is overdue.',
  verify: 'No dates need checking.',
  completed: 'Nothing marked done yet.',
  all: 'No deadlines found in your mail.',
}

export function Deadlines() {
  const [win, setWin] = useState('upcoming')
  const { tz, status } = useApp()
  const res = useResource((s) => api.get<Deadline[]>('/api/deadlines', { window: win }, s), `dl-${win}-${status?.sync.last_sync}`)
  const changes = useResource((s) => api.get<DeadlineChange[]>('/api/deadlines/changes', undefined, s), 'dl-changes')
  const cal = useCalendarFlow(res.reload)

  return (
    <div className="page">
      <PageHead title="Deadlines" kicker="Every date MailMind found in your mail, with the sentence it came from" />
      <div className="tabs tabs-scroll" role="tablist" aria-label="Which deadlines">
        {WINDOWS.map(([k, l]) => (
          <button key={k} type="button" role="tab" aria-selected={win === k} className={`tab ${win === k ? 'active' : ''}`} onClick={() => setWin(k)}>
            {l}
          </button>
        ))}
      </div>

      <div className="two-col">
        <div>
          <Async res={res} rows={8}>
            {(list) =>
              list.length === 0 ? (
                <Empty title={EMPTY[win]} />
              ) : (
                <div className="agenda">
                  {group(list, tz).map(([day, items]) => (
                    <section key={day} className="agenda-group">
                      <h2 className="agenda-date">{items[0].deadline ? longDay(items[0].deadline, tz) : day}</h2>
                      <ul>
                        {items.map((d) => (
                          <DeadlineRow key={d.id} d={d} tz={tz} onChange={res.reload} onCalendar={() => cal.start(d.id)} onIcs={() => cal.downloadIcs(d.id)} />
                        ))}
                      </ul>
                    </section>
                  ))}
                </div>
              )
            }
          </Async>
        </div>
        <aside>
          <SectionHead title="Changed dates" />
          <Async res={changes} rows={3}>
            {(list) =>
              list.length === 0 ? (
                <Empty title="No dates have moved." />
              ) : (
                <ul className="changes">
                  {list.map((c, i) => (
                    <li key={i}>
                      <span className={`change-type change-${c.type}`}>{c.type}</span>
                      <span className="change-title">{c.new?.title ?? c.old?.title}</span>
                      <span className="change-detail">
                        <s>{c.old_value}</s>
                        {c.new_value && <> → {c.new_value}</>}
                      </span>
                      {c.new && (
                        <Link className="fine" to={`/inbox/${c.new.source_email_id}`}>
                          See the notice
                        </Link>
                      )}
                    </li>
                  ))}
                </ul>
              )
            }
          </Async>
        </aside>
      </div>
      {cal.dialog}
    </div>
  )
}

function DeadlineRow({ d, tz, onChange, onCalendar, onIcs }: { d: Deadline; tz?: string; onChange: () => void; onCalendar: () => void; onIcs: () => void }) {
  const notify = useNotify()
  const [busy, setBusy] = useState(false)

  async function setStatus(status: 'Completed' | 'Dismissed' | 'Pending') {
    setBusy(true)
    try {
      await api.patch(`/api/deadlines/${d.id}`, { status })
      notify(status === 'Completed' ? `Marked "${d.title}" as done.` : status === 'Dismissed' ? `Dismissed "${d.title}".` : `Reopened "${d.title}".`)
      onChange()
    } catch (e) {
      notify((e as ApiError).message, 'error')
    } finally {
      setBusy(false)
    }
  }

  const closed = d.status !== 'Pending'
  return (
    <li className={`deadline ${closed ? 'stale' : ''}`}>
      <div className="deadline-time">{d.deadline ? timeOf(d.deadline, tz) : '—'}</div>
      <div className="deadline-body">
        <p className="deadline-title">
          <PriorityMark priority={d.priority} /> {d.title}
        </p>
        <p className="deadline-meta">
          {d.kind === 'event' ? 'Event' : 'Deadline'} · {humanType(d.type)}
          {d.deadline && d.relative ? ` · ${d.relative}` : ''}
          {closed && ` · ${d.status}`}
          {d.calendar_status && ` · in calendar`}
        </p>
        {d.needs_verification && (
          <p className="x-verify">
            <Tag tone="warn">Check</Tag> {d.verification_reason}
          </p>
        )}
        {d.change_type && <p className="fine">This date was {d.change_type} by a later email.</p>}
        <blockquote className="evidence">{d.evidence}</blockquote>
        <p className="fine">
          From <Link to={`/inbox/${d.source_email_id}`}>{d.source_subject}</Link> · {d.source_received}
        </p>
      </div>
      <div className="deadline-actions">
        {!closed ? (
          <>
            {d.deadline && (
              <button type="button" className="btn btn-small" onClick={onCalendar}>
                Add to calendar
              </button>
            )}
            {d.deadline && (
              <button type="button" className="btn btn-quiet btn-small" onClick={onIcs}>
                .ics
              </button>
            )}
            <button type="button" className="btn btn-quiet btn-small" disabled={busy} onClick={() => setStatus('Completed')}>
              Done
            </button>
            <button type="button" className="btn btn-quiet btn-small" disabled={busy} onClick={() => setStatus('Dismissed')}>
              Dismiss
            </button>
          </>
        ) : (
          (d.status === 'Completed' || d.status === 'Dismissed') && (
            <button type="button" className="btn btn-quiet btn-small" disabled={busy} onClick={() => setStatus('Pending')}>
              Reopen
            </button>
          )
        )}
      </div>
    </li>
  )
}

function group(list: Deadline[], tz?: string): [string, Deadline[]][] {
  const map = new Map<string, Deadline[]>()
  for (const d of list) {
    const k = d.deadline ? dayKey(d.deadline, tz) : 'Date to confirm'
    map.set(k, [...(map.get(k) ?? []), d])
  }
  return [...map.entries()]
}
