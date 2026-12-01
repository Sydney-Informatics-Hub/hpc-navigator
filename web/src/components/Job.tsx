// The pieces of a job shown on more than one page.
import type { Job, VerdictOut } from '../api/generated'
import { ago, hours, percent } from '../lib/format'
import { isEnded, progressWords } from '../lib/jobs'
import { GLOSSARY } from '../lib/glossary'
import { stateTone, verdictLabel, verdictTone } from '../lib/tones'
import { Marked } from './Icon'
import { Term, TermText } from './Term'

export function JobState({ job }: { job: Job }) {
  return (
    <Marked tone={stateTone(job.state)}>
      <TermText text={job.plain} />
    </Marked>
  )
}

export function ProgressCell({ job }: { job: Job }) {
  const p = job.progress
  const words = progressWords(job)
  if (!p || !words) return <span className="muted">{job.state === 'running' ? 'Not reported' : '–'}</span>
  return (
    <span className="progress-cell">
      <span>{words}</span>
      {p.total ? (
        <progress value={p.done} max={p.total} aria-label={`${job.name}: ${words}`}>
          {words}
        </progress>
      ) : null}
    </span>
  )
}

/** The verdict's evidence, when it names how busy the GPU was. */
function busy(v: VerdictOut): string | null {
  const e = v.evidence
  if (e && typeof e === 'object' && typeof e.util_median === 'number') return `${percent(e.util_median)} busy`
  return null
}

export function VerdictCell({ job, advice }: { job: Job; advice: boolean }) {
  const v = job.verdict
  if (v) {
    const b = busy(v)
    return (
      <Marked tone={verdictTone(v.verdict)}>
        {verdictLabel(v.verdict, v.title)}
        {b ? <span className="muted">, {b}</span> : null}
      </Marked>
    )
  }
  if (!advice && job.state === 'running') return <span className="muted">Advice is off</span>
  if (isEnded(job) && job.gpu) return <span className="muted">GPU released</span>
  if (job.state === 'running') return <span className="muted">No verdict yet</span>
  return <span className="muted">–</span>
}

export function CheckpointCell({ job, now }: { job: Job; now: Date }) {
  const c = job.checkpoint
  if (!c?.time) {
    return <span className="muted">{job.state === 'running' && job.gpu ? 'None reported' : '–'}</span>
  }
  return (
    <span>
      <time dateTime={c.time}>{ago(c.time, now)}</time>
      {c.verified ? <span className="muted">, verified</span> : null}
    </span>
  )
}

/** GPU-hours, and the whole-GPU figure where a fraction makes them differ. */
export function GpuHours({ job }: { job: Job }) {
  if (job.gpu_hours === null) return <span className="muted">–</span>
  const whole = job.gpu_hours_whole
  return (
    <span>
      {hours(job.gpu_hours)}
      {whole !== null && Math.abs(whole - job.gpu_hours) > 0.005 ? (
        <span className="muted">
          {' '}
          ({hours(whole)} as whole GPUs, it ran on a <Term term={GLOSSARY.fraction}>fraction</Term>)
        </span>
      ) : null}
    </span>
  )
}
