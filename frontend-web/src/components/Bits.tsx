import type { ReactNode } from 'react'
import type { Priority } from '../api/types'

export function PriorityMark({ priority, withLabel = false }: { priority: Priority | string; withLabel?: boolean }) {
  const p = String(priority).toLowerCase()
  return (
    <span className={`prio prio-${p}`} title={`${priority} priority`}>
      <span className="prio-dot" aria-hidden="true" />
      {withLabel ? <span>{priority}</span> : <span className="visually-hidden">{priority} priority</span>}
    </span>
  )
}

export function Tag({ children, tone = 'plain' }: { children: ReactNode; tone?: 'plain' | 'warn' | 'danger' | 'ok' | 'accent' }) {
  return <span className={`tag tag-${tone}`}>{children}</span>
}

export function SectionHead({ title, aside, id }: { title: string; aside?: ReactNode; id?: string }) {
  return (
    <div className="section-head">
      <h2 id={id}>{title}</h2>
      {aside && <div className="section-aside">{aside}</div>}
    </div>
  )
}

export function PageHead({ title, kicker, children }: { title: string; kicker?: ReactNode; children?: ReactNode }) {
  return (
    <header className="page-head">
      <div>
        {kicker && <p className="kicker">{kicker}</p>}
        <h1>{title}</h1>
      </div>
      {children && <div className="page-actions">{children}</div>}
    </header>
  )
}

export function securityTone(label: string): 'danger' | 'warn' | 'plain' | 'ok' {
  if (label === 'Phishing') return 'danger'
  if (label === 'Spam' || label === 'Suspicious') return 'warn'
  if (label === 'Promotional') return 'plain'
  return 'ok'
}
