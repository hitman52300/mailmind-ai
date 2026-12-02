import type { ReactNode } from 'react'

export function Loading({ label = 'Loading', rows = 4 }: { label?: string; rows?: number }) {
  return (
    <div className="loading" role="status" aria-live="polite">
      <span className="visually-hidden">{label}…</span>
      {Array.from({ length: rows }, (_, i) => (
        <div key={i} className="skeleton-row" style={{ width: `${92 - ((i * 17) % 35)}%` }} />
      ))}
    </div>
  )
}

export function Empty({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <div className="empty">
      <p className="empty-title">{title}</p>
      {children && <div className="empty-body">{children}</div>}
    </div>
  )
}

export function ErrorState({ error, onRetry }: { error: Error; onRetry?: () => void }) {
  return (
    <div className="error-state" role="alert">
      <p className="error-title">Something went wrong</p>
      <p>{error.message}</p>
      {onRetry && (
        <button type="button" className="btn" onClick={onRetry}>
          Try again
        </button>
      )}
    </div>
  )
}

/** Renders loading / error / content for a resource. Shows stale data while reloading. */
export function Async<T>({
  res,
  children,
  rows,
}: {
  res: { data: T | undefined; error: Error | undefined; loading: boolean; reload: () => void }
  children: (data: T) => ReactNode
  rows?: number
}) {
  if (res.error && res.data === undefined) return <ErrorState error={res.error} onRetry={res.reload} />
  if (res.data === undefined) return <Loading rows={rows} />
  return <>{children(res.data)}</>
}
