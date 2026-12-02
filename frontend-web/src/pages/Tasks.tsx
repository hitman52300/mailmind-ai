import { useState } from 'react'
import { Link } from 'react-router-dom'
import { api, ApiError } from '../api/client'
import type { Ranked, Task } from '../api/types'
import { PageHead, SectionHead } from '../components/Bits'
import { NextActionList } from '../components/NextActions'
import { useNotify } from '../components/Notice'
import { Async, Empty } from '../components/States'
import { useApp } from '../lib/app'
import { humanType } from '../lib/format'
import { useResource } from '../lib/useResource'

// Bucket names from the ranking service, in the order a person should work through them.
const ORDER = ['Do now', 'Complete today', 'Complete this week', 'This week', 'Needs clarification', 'Can wait']
const BLURB: Record<string, string> = {
  'Do now': 'Due within hours, or blocking something else.',
  'Complete today': 'Due before the end of today.',
  'Complete this week': 'Due in the next few days.',
  'This week': 'Due in the next few days.',
  'Needs clarification': 'The email was vague about what or when. Worth checking with the sender.',
  'Can wait': 'Optional, or due later.',
}

export function Tasks() {
  const [tab, setTab] = useState<'open' | 'Completed' | 'Dismissed'>('open')
  const { status } = useApp()
  const ranked = useResource((s) => api.get<Ranked>('/api/tasks/ranked', undefined, s), `ranked-${status?.sync.last_sync}`)

  return (
    <div className="page">
      <PageHead title="Tasks" kicker="Ranked by urgency, importance and how close the deadline is">
        <div className="tabs" role="tablist" aria-label="Task status">
          {(['open', 'Completed', 'Dismissed'] as const).map((t) => (
            <button key={t} role="tab" type="button" aria-selected={tab === t} className={`tab ${tab === t ? 'active' : ''}`} onClick={() => setTab(t)}>
              {t === 'open' ? 'To do' : t}
            </button>
          ))}
        </div>
      </PageHead>

      {tab === 'open' ? (
        <Async res={ranked} rows={8}>
          {(r) =>
            r.items.length === 0 ? (
              <Empty title="No open tasks.">
                <p>When an email asks you to do something, it will show up here.</p>
              </Empty>
            ) : (
              <>
                {r.recommendation && <p className="lede lede-small">{r.recommendation}</p>}
                {sortBuckets(Object.keys(r.groups))
                  .filter((b) => r.groups[b]?.length)
                  .map((b) => (
                    <section key={b} className="bucket-section" aria-labelledby={`b-${slug(b)}`}>
                      <SectionHead id={`b-${slug(b)}`} title={b} aside={<span className="count">{r.groups[b].length}</span>} />
                      {BLURB[b] && <p className="section-blurb">{BLURB[b]}</p>}
                      <NextActionList items={r.groups[b]} onChange={ranked.reload} showBucket={false} />
                    </section>
                  ))}
                <p className="fine method">
                  How the order is decided:{' '}
                  {Object.entries(r.weights)
                    .map(([k, v]) => `${humanType(k).toLowerCase()} ${Math.round(v * 100)}%`)
                    .join(', ')}
                  .
                </p>
              </>
            )
          }
        </Async>
      ) : (
        <ClosedTasks status={tab} />
      )}
    </div>
  )
}

function ClosedTasks({ status }: { status: 'Completed' | 'Dismissed' }) {
  const notify = useNotify()
  const res = useResource((s) => api.get<Task[]>('/api/tasks', { status }, s), `tasks-${status}`)

  async function reopen(t: Task) {
    try {
      await api.patch(`/api/tasks/${t.id}`, { status: 'Pending' })
      res.setData((d) => d?.filter((x) => x.id !== t.id))
      notify(`Moved "${t.title}" back to your list.`)
    } catch (e) {
      notify((e as ApiError).message, 'error')
    }
  }

  return (
    <Async res={res} rows={6}>
      {(list) =>
        list.length === 0 ? (
          <Empty title={status === 'Completed' ? 'Nothing completed yet.' : 'Nothing dismissed.'} />
        ) : (
          <ul className="closed-list">
            {list.map((t) => (
              <li key={t.id}>
                <div>
                  <p className={status === 'Completed' ? 'done-title' : ''}>{t.title}</p>
                  <p className="fine">
                    {t.completed_evidence ? `Closed automatically: ${t.completed_evidence}` : t.deadline_human ? `Was due ${t.deadline_human}` : 'No date'} · from{' '}
                    <Link to={`/inbox/${t.source_email_id}`}>{t.source_subject}</Link>
                  </p>
                </div>
                <button type="button" className="btn btn-quiet btn-small" onClick={() => reopen(t)}>
                  Reopen
                </button>
              </li>
            ))}
          </ul>
        )
      }
    </Async>
  )
}

function sortBuckets(keys: string[]) {
  return [...keys].sort((a, b) => (ORDER.indexOf(a) + 1 || 99) - (ORDER.indexOf(b) + 1 || 99))
}

function slug(s: string) {
  return s.toLowerCase().replace(/\W+/g, '-')
}
