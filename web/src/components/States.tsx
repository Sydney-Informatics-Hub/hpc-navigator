import type { ReactNode } from 'react'
import type { Problem } from '../lib/useApi'
import { Icon } from './Icon'

/** Something could not be loaded or done: what happened, and what to do about it. */
export function ProblemNote({ problem, onRetry, title }: { problem: Problem; onRetry?: () => void; title?: string }) {
  return (
    <div className="note note-bad" role="alert">
      <Icon tone="bad" />
      <div>
        <p className="note-title">{title ?? problem.error}</p>
        {title ? <p>{problem.error}</p> : null}
        {problem.fix ? <p>What to do: {problem.fix}</p> : null}
        {onRetry ? (
          <button type="button" className="button" onClick={onRetry}>
            Try again
          </button>
        ) : null}
      </div>
    </div>
  )
}

/** Nothing to show yet, written as an invitation. */
export function Empty({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <div className="empty">
      <p className="empty-title">{title}</p>
      {children}
    </div>
  )
}

export function Loading({ what }: { what: string }) {
  return (
    <p className="loading" role="status">
      Loading {what}…
    </p>
  )
}
