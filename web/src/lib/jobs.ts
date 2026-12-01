import type { Job } from '../api/generated'

const ENDED = new Set(['failed', 'finished', 'stopped'])

export function isEnded(job: Job): boolean {
  return ENDED.has(job.state)
}

export function progressWords(job: Job): string | null {
  const p = job.progress
  if (!p) return null
  const unit = p.unit ?? 'steps'
  const done = Number.isInteger(p.done) ? p.done : p.done.toFixed(1)
  const failed = p.failed ? `, ${p.failed} failed` : ''
  return (p.total ? `${done} of ${p.total} ${unit}` : `${done} ${unit} done`) + failed
}
