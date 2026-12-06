import { Link } from 'react-router-dom'
import { api, ApiError } from '../api/client'
import type { Dashboard, DeadlineChange, EmailSummary } from '../api/types'
import { PriorityMark, SectionHead } from '../components/Bits'
import { NextActionList } from '../components/NextActions'
import { Async, Empty } from '../components/States'
import { useNotify } from '../components/Notice'
import { useApp } from '../lib/app'
import { connectGmail } from '../lib/gmail'
import { dayKey, longServerDate, plural, senderName, timeOf } from '../lib/format'
import { useResource } from '../lib/useResource'

export function Today() {
  const { status, tz } = useApp()
  const dash = useResource((s) => api.get<Dashboard>('/api/emails/dashboard', undefined, s), `dash-${status?.sync.last_sync}`)
  const changes = useResource((s) => api.get<DeadlineChange[]>('/api/deadlines/changes', undefined, s), 'changes')
  const unanswered = useResource((s) => api.get<EmailSummary[]>('/api/emails/unanswered', undefined, s), 'unanswered')
  const firstName = status?.user.name.replace(/\(.*?\)/, '').trim().split(' ')[0]

  return (
    <div className="page page-today">
      <header className="today-head">
        <p className="kicker">{status ? longServerDate(status.now) : ''}</p>
        <h1>Good {greeting(status?.now)}{firstName ? `, ${firstName}` : ''}.</h1>
      </header>

      {status && status.mode !== 'demo' && !status.gmail_connected && <ConnectGmailPrompt available={status.oauth_configured} />}
      {status?.gmail_connected && status.sync.status === 'running' && status.sync.last_sync === 'never' && (
        <p className="callout" role="status">
          Reading your Gmail for the first time. This can take a minute; use Sync to refresh.
        </p>
      )}

      <Async res={dash} rows={6}>
        {(d) => (
          <>
            {d.recommendation && <p className="lede">{d.recommendation}</p>}

            <dl className="figures" aria-label="Inbox at a glance">
              <Figure n={d.stats.critical} label="critical" to="/important" />
              <Figure n={d.stats.upcoming_deadlines} label="deadlines ahead" to="/deadlines" />
              <Figure n={d.stats.pending_tasks} label="open tasks" to="/tasks" />
              <Figure n={d.stats.unanswered} label="awaiting reply" />
              <Figure n={d.stats.spam + d.stats.suspicious} label="flagged" to="/security" tone={d.stats.suspicious ? 'danger' : undefined} />
            </dl>
            {d.stats.failed > 0 && <p className="callout callout-warn">{plural(d.stats.failed, 'email')} could not be analysed. They are still in your inbox.</p>}

            <div className="today-grid">
              <section aria-labelledby="h-next" className="col-main">
                <SectionHead
                  id="h-next"
                  title="Do next"
                  aside={
                    <Link to="/tasks" className="link-quiet">
                      All tasks
                    </Link>
                  }
                />
                {d.next_actions.length ? <NextActionList items={d.next_actions.slice(0, 5)} onChange={dash.reload} /> : <Empty title="Nothing needs doing right now." />}

                <SectionHead id="h-notices" title="Critical notices" />
                {d.critical_notices.length ? (
                  <ul className="notice-list">
                    {d.critical_notices.map((e) => (
                      <li key={e.id}>
                        <Link to={`/important/${e.id}`} className="notice-item">
                          <span className="notice-meta">
                            {senderName(e.sender)} · {e.received_human}
                          </span>
                          <span className="notice-subject">{e.subject}</span>
                          <span className="notice-summary">{e.summary}</span>
                        </Link>
                      </li>
                    ))}
                  </ul>
                ) : (
                  <Empty title="No critical notices." />
                )}
              </section>

              <aside className="col-side">
                <section aria-labelledby="h-coming">
                  <SectionHead
                    id="h-coming"
                    title="Coming up"
                    aside={
                      <Link to="/deadlines" className="link-quiet">
                        Calendar
                      </Link>
                    }
                  />
                  {d.upcoming.length ? (
                    <ol className="agenda-mini">
                      {groupByDay(d.upcoming, tz).map(([day, items]) => (
                        <li key={day}>
                          <p className="agenda-day">{day}</p>
                          <ul>
                            {items.map((x) => (
                              <li key={x.id} className="agenda-row">
                                <span className="agenda-time">{x.deadline ? timeOf(x.deadline, tz) : '–'}</span>
                                <span className="agenda-title">
                                  <PriorityMark priority={x.priority} /> {x.title}
                                  <span className="agenda-sub">{x.kind === 'event' ? 'Event' : 'Due'} · {x.relative}</span>
                                </span>
                              </li>
                            ))}
                          </ul>
                        </li>
                      ))}
                    </ol>
                  ) : (
                    <Empty title="No upcoming deadlines." />
                  )}
                </section>

                <section aria-labelledby="h-changes">
                  <SectionHead id="h-changes" title="Dates that changed" />
                  <Async res={changes} rows={2}>
                    {(list) =>
                      list.length ? (
                        <ul className="changes">
                          {list.slice(0, 5).map((c, i) => (
                            <li key={i}>
                              <span className={`change-type change-${c.type}`}>{c.type}</span>
                              <span className="change-title">{c.new?.title ?? c.old?.title}</span>
                              <span className="change-detail">
                                {c.type === 'cancelled' ? (
                                  <s>{c.old_value}</s>
                                ) : (
                                  <>
                                    <s>{c.old_value}</s> → {c.new_value}
                                  </>
                                )}
                              </span>
                            </li>
                          ))}
                        </ul>
                      ) : (
                        <Empty title="No dates have moved." />
                      )
                    }
                  </Async>
                </section>

                <section aria-labelledby="h-reply">
                  <SectionHead id="h-reply" title="Awaiting your reply" />
                  <Async res={unanswered} rows={2}>
                    {(list) =>
                      list.length ? (
                        <ul className="plain-list">
                          {list.map((e) => (
                            <li key={e.id}>
                              <Link to={`/inbox/${e.id}`}>
                                <strong>{senderName(e.sender)}</strong>
                                <span>{e.subject}</span>
                              </Link>
                            </li>
                          ))}
                        </ul>
                      ) : (
                        <Empty title="You're all caught up." />
                      )
                    }
                  </Async>
                </section>
              </aside>
            </div>
          </>
        )}
      </Async>
    </div>
  )
}

function Figure({ n, label, to, tone }: { n: number; label: string; to?: string; tone?: 'danger' }) {
  const inner = (
    <>
      <dd className={tone ? `fig-${tone}` : ''}>{n}</dd>
      <dt>{label}</dt>
    </>
  )
  return <div className="figure">{to ? <Link to={to}>{inner}</Link> : inner}</div>
}

function greeting(now?: string) {
  const m = now?.match(/(\d{1,2}):\d{2} (AM|PM)/)
  if (!m) return 'day'
  let h = Number(m[1]) % 12
  if (m[2] === 'PM') h += 12
  return h < 12 ? 'morning' : h < 17 ? 'afternoon' : 'evening'
}

function groupByDay<T extends { deadline: string | null }>(items: T[], tz?: string): [string, T[]][] {
  const map = new Map<string, T[]>()
  for (const it of items) {
    const k = it.deadline ? dayKey(it.deadline, tz) : 'Date to confirm'
    map.set(k, [...(map.get(k) ?? []), it])
  }
  return [...map.entries()]
}

function ConnectGmailPrompt({ available }: { available: boolean }) {
  const notify = useNotify()
  async function connect() {
    try {
      await connectGmail()
    } catch (e) {
      notify((e as ApiError).message, 'error')
    }
  }
  return (
    <div className="callout" role="status">
      <p className="callout-title">Connect your Gmail to get started</p>
      <p>MailMind reads your inbox (read-only) to find deadlines, tasks and anything suspicious. It never sends, deletes or archives mail.</p>
      {available ? (
        <div className="button-row">
          <button type="button" className="btn btn-primary" onClick={connect}>
            Connect Gmail
          </button>
        </div>
      ) : (
        <p className="fine">Gmail connection is not set up on this server yet.</p>
      )}
    </div>
  )
}
