// "Agent and cluster activity" (WP2.2): one live feed of what agents did and what the cluster did
// (commands with their reasons and costs, approvals, job events, alerts and transfer checks),
// what waits for approval, and one confirmed way to stop every job an agent started.
import { useState } from 'react'
import {
  activity,
  stopAgentJobs,
  type Activity as ActivityData,
  type AgentJob,
  type FeedEntry,
  type StopResults,
} from '../api/generated'
import { WaitingApprovals } from '../components/Approvals'
import { Icon } from '../components/Icon'
import { Link } from '../components/Link'
import { Empty, Loading, ProblemNote } from '../components/States'
import { clock, day, gpus, hours, plural } from '../lib/format'
import { useNow, usePageTitle } from '../lib/hooks'
import { refreshAll } from '../lib/live'
import { problemOf, useApi, type Problem } from '../lib/useApi'

const PERSON = '-'

export function ActivityView() {
  usePageTitle('Agent and cluster activity')
  const [agent, setAgent] = useState('')
  const [job, setJob] = useState('')
  const a = useApi(`activity:${agent}:${job}`, () => activity({ agent: agent || null, job: job || null }))
  const now = useNow()
  return (
    <>
      <div className="page-head">
        <h1>Agent and cluster activity</h1>
      </div>
      <p className="lead">
        What your agent did and what the cluster did, side by side and as it happens: each command with the reason
        given and its cost, your approvals, then your jobs’ starts, restarts, checkpoints and verdicts, alerts and data
        checks. An agent with a terminal can also go around HPC Navigator with the scheduler’s own commands; those
        commands don’t show here, but the jobs they start do.
      </p>
      {a.problem && !a.data ? <ProblemNote problem={a.problem} onRetry={a.reload} title="The activity couldn’t be loaded" /> : null}
      {!a.data && !a.problem ? <Loading what="the activity" /> : null}
      {a.data ? <Body data={a.data} now={now} agent={agent} job={job} setAgent={setAgent} setJob={setJob} /> : null}
    </>
  )
}

function Body(props: {
  data: ActivityData
  now: Date
  agent: string
  job: string
  setAgent: (a: string) => void
  setJob: (j: string) => void
}) {
  const { data, now } = props
  const waiting = data.approvals.filter((r) => r.state === 'requested')
  return (
    <>
      {data.errors.map((e) => (
        <p key={e} className="note note-warn">
          <Icon tone="warn" />
          <span>{e}</span>
        </p>
      ))}
      {waiting.length ? (
        <section className="card" aria-labelledby="waiting-h">
          <h2 id="waiting-h">Waiting for your approval</h2>
          <WaitingApprovals requests={waiting} now={now} />
        </section>
      ) : null}
      <StopEverything jobs={data.agent_jobs} />
      <section className="card" aria-labelledby="feed-h">
        <h2 id="feed-h">What happened</h2>
        <div className="filters">
          <label className="filter">
            Who{' '}
            <select value={props.agent} onChange={(e) => props.setAgent(e.target.value)}>
              <option value="">Everyone</option>
              {data.agents.map((name) => (
                <option key={name} value={name}>
                  {name} and the jobs it started
                </option>
              ))}
              <option value={PERSON}>Not an agent’s</option>
            </select>
          </label>
          <label className="filter">
            Job{' '}
            <select value={props.job} onChange={(e) => props.setJob(e.target.value)}>
              <option value="">All jobs</option>
              {data.jobs.map((name) => (
                <option key={name} value={name}>
                  {name}
                </option>
              ))}
            </select>
          </label>
        </div>
        <Feed entries={data.feed} filtered={Boolean(props.agent || props.job)} />
      </section>
    </>
  )
}

const KIND_WORDS: Record<FeedEntry['kind'], string> = {
  command: 'Command',
  approval: 'Approval',
  job: 'Job',
  alert: 'Alert',
  data: 'Data',
}

function whoWords(e: FeedEntry): string {
  if (e.who === 'you') return 'You'
  if (e.who === 'cluster') return 'Cluster'
  if (e.who === 'hpcnav') return 'HPC Navigator'
  return e.who
}

function Feed({ entries, filtered }: { entries: FeedEntry[]; filtered: boolean }) {
  if (entries.length === 0) {
    return (
      <Empty title={filtered ? 'Nothing matches these filters' : 'Nothing in the last 7 days'}>
        <p>
          When Claude or Codex uses HPC Navigator, each command shows here with its reason, followed by what the cluster
          did. <code>hpcnav agent-files</code> writes what they need.
        </p>
      </Empty>
    )
  }
  const days: { day: string; items: FeedEntry[] }[] = []
  for (const e of entries) {
    const d = day(e.time)
    if (days.length === 0 || days[days.length - 1].day !== d) days.push({ day: d, items: [] })
    days[days.length - 1].items.push(e)
  }
  return (
    <div className="feed-days">
      {days.map((d) => (
        <section key={d.day} aria-label={d.day}>
          <h3 className="feed-day">{d.day}</h3>
          <ol className="feed-list">
            {d.items.map((e) => (
              <li key={e.id} className={`feed-item feed-${e.tone}`}>
                <time dateTime={e.time}>{clock(e.time)}</time>
                <span className={`who who-${e.kind}`}>
                  {whoWords(e)}
                  <span className="visually-hidden"> ({KIND_WORDS[e.kind]})</span>
                </span>
                <div className="feed-text">
                  <p>
                    <Icon tone={e.tone === 'info' ? 'info' : e.tone} />{' '}
                    {e.job ? (
                      <>
                        <strong>{e.job}</strong>:{' '}
                      </>
                    ) : null}
                    {e.text}
                  </p>
                  {e.reason || e.cost_gpu_h ? (
                    <p className="muted">
                      {e.reason ? <>Because “{e.reason}”</> : null}
                      {e.reason && e.cost_gpu_h ? '; ' : ''}
                      {e.cost_gpu_h ? `about ${hours(e.cost_gpu_h)} GPU-hours` : ''}
                    </p>
                  ) : null}
                </div>
                {e.link ? (
                  <Link to={e.link} className="feed-open">
                    Open{' '}<span className="visually-hidden">{e.job ?? e.text}</span>
                  </Link>
                ) : (
                  <span />
                )}
              </li>
            ))}
          </ol>
        </section>
      ))}
    </div>
  )
}

function StopEverything({ jobs }: { jobs: AgentJob[] }) {
  const [asking, setAsking] = useState(false)
  const [busy, setBusy] = useState(false)
  const [result, setResult] = useState<StopResults | null>(null)
  const [problem, setProblem] = useState<Problem | null>(null)

  async function stopAll() {
    setBusy(true)
    setProblem(null)
    try {
      setResult(await stopAgentJobs({ jobs: jobs.map((j) => ({ site: j.site, job_id: j.job_id })) }))
      setAsking(false)
      refreshAll()
    } catch (err) {
      setProblem(problemOf(err))
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="card" aria-labelledby="stop-h">
      <h2 id="stop-h">Jobs your agent started</h2>
      {result ? (
        <div role="status">
          {result.results.map((r) => (
            <p key={r.job_id ?? r.summary}>{r.summary}.</p>
          ))}
          {result.errors.map((e) => (
            <p key={e} className="note note-warn">
              <Icon tone="warn" />
              <span>Not stopped: {e}</span>
            </p>
          ))}
        </div>
      ) : null}
      {jobs.length === 0 ? (
        <p className="muted">No job an agent started through HPC Navigator is running or waiting.</p>
      ) : (
        <>
          <ul className="agent-jobs">
            {jobs.map((j) => (
              <li key={`${j.site}/${j.job_id}`}>
                <Link to={`/jobs/${encodeURIComponent(j.site)}/${encodeURIComponent(j.job_id)}`}>{j.name}</Link>:{' '}
                {j.plain}
                <span className="muted">
                  {' '}
                  ({j.gpus ? `${gpus(j.gpus)} GPU${j.gpus === 1 ? '' : 's'}` : 'CPU only'}, started by {j.agent})
                </span>
              </li>
            ))}
          </ul>
          {asking ? (
            <div className="confirm" role="group" aria-labelledby="confirm-q">
              <p id="confirm-q">
                Stop {plural(jobs.length, 'job')}? Each loses its work since its last checkpoint. Nothing is deleted.
              </p>
              <div className="actions-row">
                <button type="button" className="button button-primary" disabled={busy} onClick={() => void stopAll()}>
                  Yes, stop {jobs.length === 1 ? 'it' : `these ${jobs.length}`}
                </button>
                <button type="button" className="button" disabled={busy} onClick={() => setAsking(false)}>
                  Keep them running
                </button>
              </div>
            </div>
          ) : (
            <button type="button" className="button" onClick={() => setAsking(true)}>
              Stop everything my agent started…
            </button>
          )}
        </>
      )}
      {problem ? <ProblemNote problem={problem} title="The jobs couldn’t be stopped" /> : null}
    </section>
  )
}
