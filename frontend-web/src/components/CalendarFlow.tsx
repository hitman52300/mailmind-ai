import { useState } from 'react'
import { api, ApiError } from '../api/client'
import type { CalendarPreview } from '../api/types'
import { useApp } from '../lib/app'
import { longDay, timeOf } from '../lib/format'
import { Dialog } from './Dialog'
import { useNotify } from './Notice'

/** "Add to calendar": prepare a preview, show it, and only create the event after the user confirms. */
export function useCalendarFlow(onDone?: () => void) {
  const notify = useNotify()
  const { status } = useApp()
  const [preview, setPreview] = useState<CalendarPreview | null>(null)
  const [busy, setBusy] = useState(false)

  async function start(deadlineId: number) {
    setBusy(true)
    try {
      setPreview(await api.post<CalendarPreview>(`/api/calendar/${deadlineId}/prepare`))
    } catch (e) {
      notify((e as ApiError).message, 'error')
    } finally {
      setBusy(false)
    }
  }

  async function confirm() {
    if (!preview) return
    setBusy(true)
    try {
      const r = await api.post<Record<string, unknown>>(`/api/calendar/${preview.deadline_id}/confirm`, {
        confirmation_token: preview.confirmation_token,
      })
      const where = r.google_event_id || r.html_link ? 'Added to Google Calendar.' : 'Saved. Download the .ics file to add it to any calendar.'
      notify(String(r.message ?? where))
      setPreview(null)
      onDone?.()
    } catch (e) {
      notify((e as ApiError).message, 'error')
    } finally {
      setBusy(false)
    }
  }

  async function downloadIcs(deadlineId: number) {
    try {
      const blob = await api.blob(`/api/calendar/${deadlineId}/ics`)
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      a.download = `deadline-${deadlineId}.ics`
      a.click()
      URL.revokeObjectURL(url)
    } catch (e) {
      notify((e as ApiError).message, 'error')
    }
  }

  const tz = status?.timezone
  const dialog = (
    <Dialog
      open={!!preview}
      onClose={() => setPreview(null)}
      title="Add to calendar"
      footer={
        preview && (
          <>
            <button type="button" className="btn" onClick={() => downloadIcs(preview.deadline_id)}>
              Download .ics
            </button>
            <span className="spacer" />
            <button type="button" className="btn btn-quiet" onClick={() => setPreview(null)}>
              Cancel
            </button>
            <button type="button" className="btn btn-primary" disabled={busy} onClick={confirm}>
              {status?.calendar_write_enabled ? 'Create event' : 'Save event'}
            </button>
          </>
        )
      }
    >
      {preview && (
        <div className="event-preview">
          {preview.duplicate && <p className="callout callout-warn">This deadline already has a calendar event. Confirming will not create a second one.</p>}
          <p className="event-title">{preview.title}</p>
          <dl className="facts">
            <dt>When</dt>
            <dd>
              {longDay(preview.start, tz)}, {timeOf(preview.start, tz)} to {timeOf(preview.end, tz)}
            </dd>
            <dt>Time zone</dt>
            <dd>{preview.timezone}</dd>
            {preview.source_email && (
              <>
                <dt>From</dt>
                <dd>{preview.source_email.subject}</dd>
              </>
            )}
          </dl>
          <pre className="event-desc">{preview.description}</pre>
          <p className="fine">
            {status?.calendar_write_enabled
              ? 'Nothing is written to Google Calendar until you press Create event.'
              : 'Google Calendar writing is off, so MailMind keeps a local record. Use the .ics file to add it to your calendar.'}
          </p>
        </div>
      )}
    </Dialog>
  )

  return { start, downloadIcs, dialog, busy }
}
