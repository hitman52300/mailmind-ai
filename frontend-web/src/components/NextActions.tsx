import { useState } from 'react'
import { Link } from 'react-router-dom'
import { api, ApiError } from '../api/client'
import type { RankedTask } from '../api/types'
import { useNotify } from './Notice'

export function NextActionList({ items, onChange, showBucket = true }: { items: RankedTask[]; onChange: () => void; showBucket?: boolean }) {
  return (
    <ol className="actions">
      {items.map((t) => (
        <NextAction key={t.task_id} t={t} onChange={onChange} showBucket={showBucket} />
      ))}
    </ol>
  )
}

function NextAction({ t, onChange, showBucket }: { t: RankedTask; onChange: () => void; showBucket: boolean }) {
  const notify = useNotify()
  const [busy, setBusy] = useState<string>()
  const [gone, setGone] = useState(false)

  async function setStatus(status: 'Completed' | 'Dismissed') {
    setBusy(status)
    try {
      await api.patch(`/api/tasks/${t.task_id}`, { status })
      setGone(true)
      notify(status === 'Completed' ? `Marked "${t.title}" as done.` : `Dismissed "${t.title}".`)
      window.setTimeout(onChange, 250)
    } catch (e) {
      notify((e as ApiError).message, 'error')
      setBusy(undefined)
    }
  }

  return (
    <li className={`action ${gone ? 'action-gone' : ''}`}>
      <button
        type="button"
        className="check"
        aria-label={`Mark "${t.title}" as done`}
        disabled={!!busy}
        onClick={() => setStatus('Completed')}
      />
      <div className="action-body">
        <p className="action-title">
          {t.title}
          {!t.mandatory && <span className="optional">optional</span>}
        </p>
        <p className="action-meta">
          {t.deadline_human ? <span className="when">{t.deadline_human}</span> : <span className="when">No date given</span>}
          {showBucket && <span className="bucket">{t.bucket}</span>}
        </p>
        <p className="action-why">{t.needs_clarification_reason ? `Unclear: ${t.needs_clarification_reason}.` : t.suggested_next_step}</p>
        <p className="action-source">
          From <Link to={`/inbox/${t.email_id}`}>{t.source_subject}</Link>
        </p>
      </div>
      <button type="button" className="btn btn-quiet btn-small" disabled={!!busy} onClick={() => setStatus('Dismissed')}>
        Dismiss
      </button>
    </li>
  )
}
