import { useEffect, useMemo, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { api } from '../api/client'
import { CATEGORIES, PRIORITIES, type EmailSummary } from '../api/types'
import { PriorityMark, Tag, securityTone } from '../components/Bits'
import { EmailReader } from '../components/EmailReader'
import { Empty, ErrorState, Loading } from '../components/States'
import { useApp } from '../lib/app'
import { listDate, senderName } from '../lib/format'
import { useResource } from '../lib/useResource'

const PAGE = 50

export function Inbox({ view }: { view: 'all' | 'important' }) {
  const { emailId } = useParams()
  const navigate = useNavigate()
  const { status, tz, today } = useApp()
  const [query, setQuery] = useState('')
  const [search, setSearch] = useState('')
  const [category, setCategory] = useState('')
  const [priority, setPriority] = useState('')
  const [extra, setExtra] = useState<EmailSummary[]>([])
  const [more, setMore] = useState<'idle' | 'loading' | 'done'>('idle')
  const base = view === 'important' ? '/important' : '/inbox'
  const selected = emailId ? Number(emailId) : undefined

  // Debounce typing into the search box.
  useEffect(() => {
    const t = window.setTimeout(() => setSearch(query.trim()), 300)
    return () => window.clearTimeout(t)
  }, [query])

  const key = `${view}|${search}|${category}|${priority}|${status?.sync.last_sync}`
  const list = useResource<EmailSummary[]>((signal) => {
    if (view === 'important') return api.get('/api/emails/important', undefined, signal)
    return api.get('/api/emails', { search, category: category ? [category] : undefined, priority: priority ? [priority] : undefined, limit: PAGE }, signal)
  }, key)

  useEffect(() => {
    setExtra([])
    setMore('idle')
  }, [key])

  const emails = useMemo(() => {
    let all = [...(list.data ?? []), ...extra]
    if (view === 'important') {
      const q = search.toLowerCase()
      all = all.filter(
        (e) =>
          (!category || e.category === category) &&
          (!priority || e.priority === priority) &&
          (!q || `${e.subject} ${e.sender} ${e.summary}`.toLowerCase().includes(q)),
      )
    }
    return all
  }, [list.data, extra, view, search, category, priority])

  async function loadMore() {
    setMore('loading')
    try {
      const next = await api.get<EmailSummary[]>('/api/emails', {
        search,
        category: category ? [category] : undefined,
        priority: priority ? [priority] : undefined,
        limit: PAGE,
        offset: (list.data?.length ?? 0) + extra.length,
      })
      setExtra((x) => [...x, ...next])
      setMore(next.length < PAGE ? 'done' : 'idle')
    } catch {
      setMore('idle')
    }
  }

  const canLoadMore = view === 'all' && more !== 'done' && (list.data?.length ?? 0) >= PAGE

  // j / k to move through the list, Escape to close the reader.
  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      const el = e.target as HTMLElement
      if (el.closest('input, textarea, select, [contenteditable]') || e.metaKey || e.ctrlKey || e.altKey) return
      if (e.key === 'Escape' && selected) navigate(base)
      if (e.key !== 'j' && e.key !== 'k') return
      const i = emails.findIndex((m) => m.id === selected)
      const next = emails[e.key === 'j' ? Math.min(i + 1, emails.length - 1) : Math.max(i - 1, 0)]
      if (next) navigate(`${base}/${next.id}`)
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [emails, selected, navigate, base])

  function markedRead(id: number) {
    list.setData((d) => d?.map((m) => (m.id === id ? { ...m, is_read: true } : m)))
    setExtra((d) => d.map((m) => (m.id === id ? { ...m, is_read: true } : m)))
  }

  const filtered = !!(search || category || priority)

  return (
    <div className={`mail ${selected ? 'has-selection' : ''}`}>
      <section className="mail-list" aria-label={view === 'important' ? 'Important emails' : 'Inbox'}>
        <div className="list-head">
          <h1>{view === 'important' ? 'Important' : 'Inbox'}</h1>
          <form className="filters" role="search" onSubmit={(e) => e.preventDefault()}>
            <label className="visually-hidden" htmlFor="q">
              Search mail
            </label>
            <input id="q" type="search" className="input" placeholder="Search mail" value={query} onChange={(e) => setQuery(e.target.value)} />
            <div className="filter-row">
              <label className="visually-hidden" htmlFor="f-cat">
                Category
              </label>
              <select id="f-cat" className="select" value={category} onChange={(e) => setCategory(e.target.value)}>
                <option value="">All categories</option>
                {CATEGORIES.map((c) => (
                  <option key={c}>{c}</option>
                ))}
              </select>
              <label className="visually-hidden" htmlFor="f-prio">
                Priority
              </label>
              <select id="f-prio" className="select" value={priority} onChange={(e) => setPriority(e.target.value)}>
                <option value="">Any priority</option>
                {PRIORITIES.map((p) => (
                  <option key={p}>{p}</option>
                ))}
              </select>
            </div>
          </form>
        </div>

        {list.error && !list.data ? (
          <ErrorState error={list.error} onRetry={list.reload} />
        ) : !list.data ? (
          <Loading rows={8} />
        ) : emails.length === 0 ? (
          filtered ? (
            <Empty title="No emails match.">
              <button
                type="button"
                className="btn btn-small"
                onClick={() => {
                  setQuery('')
                  setCategory('')
                  setPriority('')
                }}
              >
                Clear filters
              </button>
            </Empty>
          ) : (
            <Empty title={view === 'important' ? 'Nothing important right now.' : 'Your inbox is empty.'}>
              {view === 'all' && <p>Use "Check for new mail" to fetch your latest messages.</p>}
            </Empty>
          )
        ) : (
          <>
            <p className="list-count">
              {emails.length}
              {canLoadMore ? '+' : ''} {emails.length === 1 ? 'email' : 'emails'}
              {list.loading && <span className="spinner-text"> · updating</span>}
            </p>
            <ul className="rows">
              {emails.map((e) => (
                <li key={e.id}>
                  <Link
                    to={`${base}/${e.id}`}
                    className={`row ${e.id === selected ? 'selected' : ''} ${e.is_read ? 'read' : 'unread'}`}
                    aria-current={e.id === selected ? 'true' : undefined}
                  >
                    <span className="row-top">
                      <PriorityMark priority={e.priority} />
                      <span className="row-from">{senderName(e.sender)}</span>
                      <time className="row-date" dateTime={e.received_at}>
                        {listDate(e.received_at, today, tz)}
                      </time>
                    </span>
                    <span className="row-subject">{e.subject}</span>
                    <span className="row-summary">{e.summary}</span>
                    <span className="row-tags">
                      <span className="row-cat">{e.category}</span>
                      {e.security !== 'Legitimate' && e.security !== 'Promotional' && <Tag tone={securityTone(e.security)}>{e.security}</Tag>}
                      {e.needs_reply && <Tag tone="accent">Reply</Tag>}
                    </span>
                  </Link>
                </li>
              ))}
            </ul>
            {canLoadMore && (
              <div className="load-more">
                <button type="button" className="btn btn-small" onClick={loadMore} disabled={more === 'loading'}>
                  {more === 'loading' ? 'Loading…' : 'Load older mail'}
                </button>
              </div>
            )}
          </>
        )}
      </section>

      <section className="reader" aria-label="Message">
        {selected ? (
          <EmailReader key={selected} id={selected} backTo={base} onRead={markedRead} />
        ) : (
          <div className="reader-empty">
            <p>Select an email to read it.</p>
            <p className="fine">
              Tip: press <kbd>j</kbd> and <kbd>k</kbd> to move through the list.
            </p>
          </div>
        )}
      </section>
    </div>
  )
}
