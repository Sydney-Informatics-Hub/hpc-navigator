// A project's GPU quota and what it has in use now. Free GPUs on the cluster are not known: a
// researcher's account can't read them (spike S-2), so the honest figure is the project's.
import type { ProjectUsageList, ProjectUsageOut } from '../api/generated'
import { ago, gb, gpus, percent } from '../lib/format'
import { usageWords } from '../lib/usage'
import { Icon } from './Icon'

const PERIODS = { '24h': 'Last 24 hours', '7d': 'Last 7 days', '30d': 'Last 30 days' } as const

export function ProjectUsage({ usage, now }: { usage: ProjectUsageList; now: Date }) {
  if (usage.projects.length === 0 && !usage.error) return null
  return (
    <>
      <h3>Your project’s GPUs</h3>
      {usage.projects.map((u) => (
        <Project key={u.project} u={u} />
      ))}
      {usage.error ? (
        <p className="note note-warn">
          <Icon tone="warn" />
          <span>
            The latest figures couldn’t be read: {usage.error}
            {usage.projects.length ? ' These are older ones.' : ''}
          </span>
        </p>
      ) : null}
      <p className="muted">
        {usage.read_at ? `Read ${ago(usage.read_at, now)}. ` : ''}Free GPUs on the whole cluster aren’t shown: the
        scheduler doesn’t give them to your account.
      </p>
    </>
  )
}

function Project({ u }: { u: ProjectUsageOut }) {
  const words = usageWords(u)
  const others = [
    u.cpu_cores_in_use !== null ? `${gpus(u.cpu_cores_in_use)} CPU cores` : null,
    u.memory_bytes_in_use !== null ? `${gb(u.memory_bytes_in_use)} of memory` : null,
  ].filter(Boolean)
  return (
    <div className="usage">
      <p>
        <strong>{u.project}</strong>: {words ?? 'no figures'}
        {others.length ? <span className="muted">, with {others.join(' and ')}</span> : null}.
      </p>
      {u.gpu_quota && u.gpu_in_use !== null ? (
        <meter
          min={0}
          max={u.gpu_quota}
          value={u.gpu_in_use}
          high={u.gpu_quota * 0.75}
          aria-label={`${u.project}: ${words}`}
        >
          {words}
        </meter>
      ) : null}
      {u.shared ? (
        <p className="muted">Everyone’s work in the project counts here, not only yours.</p>
      ) : null}
      {u.averages.length ? (
        <div className="table-wrap" tabIndex={0} role="region" aria-label={`${u.project}: averages`}>
          <table className="averages">
            <caption>The project’s averages, as the scheduler works them out</caption>
            <thead>
              <tr>
                <th scope="col">Period</th>
                <th scope="col" className="num">
                  GPUs held
                </th>
                <th scope="col" className="num">
                  GPU busy
                </th>
                <th scope="col" className="num">
                  GPU memory used
                </th>
              </tr>
            </thead>
            <tbody>
              {u.averages.map((a) => (
                <tr key={a.period}>
                  <th scope="row">{PERIODS[a.period]}</th>
                  <td className="num">{a.gpu_allocated === null ? '–' : gpus(Math.round(a.gpu_allocated * 100) / 100)}</td>
                  <td className="num">{a.gpu_busy_pct === null ? '–' : percent(a.gpu_busy_pct)}</td>
                  <td className="num">{a.gpu_memory_pct === null ? '–' : percent(a.gpu_memory_pct)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}
    </div>
  )
}
