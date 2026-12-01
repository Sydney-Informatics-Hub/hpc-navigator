// "Your work": what needs a decision first, then every job, then the week (DESIGN.md, the
// researcher dashboard). It answers: is my job working, is it safe, what should I change?
import { useState } from 'react'
import {
  home,
  reportGpuHoursUrl,
  reportUsageUrl,
  type AgentAction,
  type Allocation,
  type ApprovalRequest,
  type AttentionItem,
  type Home as HomeData,
  type Job,
  type Week,
} from '../api/generated'
import { WaitingApprovals } from '../components/Approvals'
import { Icon } from '../components/Icon'
import { CheckpointCell, GpuHours, JobState, ProgressCell, VerdictCell } from '../components/Job'
import { Link } from '../components/Link'
import { SiteStrips } from '../components/SiteStrip'
import { Empty, Loading, ProblemNote } from '../components/States'
import { Term, TermText } from '../components/Term'
import { clock, day, hours, plural } from '../lib/format'
import { GLOSSARY } from '../lib/glossary'
import { useNow, usePageTitle } from '../lib/hooks'
import { jobPath } from '../lib/router'
import { useSession } from '../lib/session'
import type { Tone } from '../lib/tones'
import { useApi } from '../lib/useApi'

export function Home() {
  usePageTitle('Your work')
  const session = useSession()
  const [site, setSite] = useState('')
  const h = useApi(`home:${site}`, () => home({ site: site || null }))
  const now = useNow()
  const multi = session?.multi_site ?? false

  return (
    <>
      <div className="page-head">
        <h1>Your work</h1>
        {multi && session ? (
          <label className="filter">
            Site{' '}
            <select value={site} onChange={(e) => setSite(e.target.value)}>
              <option value="">All sites</option>
              {session.sites.map((s) => (
                <option key={s.site} value={s.site}>
                  {s.display_name}
                </option>
              ))}
            </select>
          </label>
        ) : null}
      </div>
      {h.problem ? <ProblemNote problem={h.problem} onRetry={h.reload} title="Your work couldn’t be loaded" /> : null}
      {!h.data && !h.problem ? <Loading what="your work" /> : null}
      {h.data ? <Body data={h.data} now={now} multi={multi} site={site} /> : null}
    </>
  )
}

function Body({ data, now, multi, site }: { data: HomeData; now: Date; multi: boolean; site: string }) {
  const session = useSession()
  if (data.sites.length === 0) {
    return (
      <Empty title="Add your cluster to get started">
        {data.errors.map((e) => (
          <p key={e}>{e}</p>
        ))}
        <p>
          In a terminal, run <code>hpcnav site add apollo</code> (or your site’s name; <code>hpcnav site list</code>{' '}
          shows them), fill in your project in the file it names, then run <code>hpcnav doctor</code>. This page
          updates by itself.
        </p>
      </Empty>
    )
  }
  return (
    <>
      <SiteStrips sites={data.sites} now={now} />
      {data.errors.map((e) => (
        <p key={e} className="note note-warn">
          <Icon tone="warn" />
          <span>{e}</span>
        </p>
      ))}
      <Attention items={data.attention} total={data.attention_total} approvals={data.approvals} now={now} />
      <Jobs jobs={data.jobs} now={now} multi={multi} advice={session?.advice ?? true} />
      <div className="columns">
        <Agent actions={data.agent_actions} />
        <Numbers week={data.week} allocation={data.allocation} site={site} />
      </div>
    </>
  )
}

const KIND_TONE: Record<AttentionItem['kind'], Tone> = {
  stuck_starting: 'bad',
  crash_loop: 'bad',
  failed: 'bad',
  guard: 'bad',
  low_efficiency: 'warn',
  idle_workspace: 'warn',
  stale_checkpoint: 'warn',
}

function Attention({
  items,
  total,
  approvals,
  now,
}: {
  items: AttentionItem[]
  total: number
  approvals: ApprovalRequest[]
  now: Date
}) {
  return (
    <section className="card" aria-labelledby="attention-h">
      <h2 id="attention-h">Needs your attention</h2>
      <WaitingApprovals requests={approvals} now={now} />
      {items.length === 0 && approvals.length ? null : items.length === 0 ? (
        <p className="all-clear">
          <Icon tone="good" />
          <span>Nothing needs you right now. Your jobs are running as expected, or waiting their turn.</span>
        </p>
      ) : (
        <ol className="attention" aria-label="Jobs that need you">
          {items.map((i) => (
            <li key={`${i.site}/${i.job_id}/${i.kind}`}>
              <Icon tone={KIND_TONE[i.kind]} />
              <div>
                <p className="attention-title">
                  <Link to={jobPath(i.site, i.job_id)}>{i.name}</Link>: <TermText text={i.title} />
                </p>
                <p className="muted">
                  {i.next_step ? <TermText text={`${i.next_step}.`} /> : null}
                  {i.gpu_hours_at_stake > 0 ? ` ${hours(i.gpu_hours_at_stake)} GPU-hours at stake.` : ''}
                </p>
              </div>
              <Link to={jobPath(i.site, i.job_id)} className="button">
                Open{' '}<span className="visually-hidden">{i.name}</span>
              </Link>
            </li>
          ))}
        </ol>
      )}
      {total > items.length ? (
        <p className="muted">And {plural(total - items.length, 'more item')}: see the jobs below.</p>
      ) : null}
    </section>
  )
}

function Jobs({ jobs, now, multi, advice }: { jobs: Job[]; now: Date; multi: boolean; advice: boolean }) {
  return (
    <section className="card" aria-labelledby="jobs-h">
      <h2 id="jobs-h">Jobs</h2>
      {jobs.length === 0 ? (
        <Empty title="No jobs this week. Start your first job">
          <p>
            Submit it as you usually do; it shows here within a minute. Start it with <code>hpcnav-run</code> to see
            its progress, <Term term={GLOSSARY.checkpoint}>checkpoints</Term> and GPU use as well.
          </p>
        </Empty>
      ) : (
        <div className="table-wrap" tabIndex={0} role="region" aria-label="Jobs table">
          <table className="jobs">
            <thead>
              <tr>
                <th scope="col">Job</th>
                {multi ? <th scope="col">Site</th> : null}
                <th scope="col">Progress</th>
                <th scope="col">GPU use</th>
                <th scope="col">
                  Last <Term term={GLOSSARY.checkpoint}>checkpoint</Term>
                </th>
                <th scope="col" className="num">
                  GPU-hours
                </th>
              </tr>
            </thead>
            <tbody>
              {jobs.map((j) => (
                <tr key={`${j.site}/${j.id}`}>
                  <th scope="row">
                    <Link to={jobPath(j.site, j.id)} className="job-name">
                      {j.name}
                    </Link>
                    <span className="job-state">
                      <JobState job={j} />
                    </span>
                  </th>
                  {multi ? <td>{j.site}</td> : null}
                  <td>
                    <ProgressCell job={j} />
                  </td>
                  <td>
                    <VerdictCell job={j} advice={advice} />
                  </td>
                  <td>
                    <CheckpointCell job={j} now={now} />
                  </td>
                  <td className="num">
                    <GpuHours job={j} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  )
}

function Agent({ actions }: { actions: AgentAction[] }) {
  return (
    <section className="card" aria-labelledby="agent-h">
      <h2 id="agent-h">What your agent did today</h2>
      {actions.length === 0 ? (
        <Empty title="No agent calls in the last 24 hours">
          <p>
            To let Claude or Codex answer “how are my jobs?”, give it the HPC Navigator skill or{' '}
            <code>AGENTS.md</code>: <code>hpcnav agent-files</code> writes them.
          </p>
        </Empty>
      ) : (
        <ol className="actions">
          {actions.map((a, i) => (
            <li key={`${a.time}${a.command}${i}`}>
              <time dateTime={a.time}>{clock(a.time)}</time>
              <span>
                {a.agent ? `${a.agent} ran ` : 'You ran '}
                <code>{a.command}</code>
                {a.job ? ` (${a.job})` : null}
                {a.result && a.result !== 'ok' ? <span className="muted">: {RESULT_WORDS[a.result] ?? a.result}</span> : null}
                {a.reason ? <span className="muted"> because “{a.reason}”</span> : null}
              </span>
            </li>
          ))}
        </ol>
      )}
      <p>
        <Link to="/activity">Everything your agent and the cluster did, and stopping what an agent started</Link>
      </p>
    </section>
  )
}

const RESULT_WORDS: Record<string, string> = {
  done: 'done',
  submitted: 'submitted',
  waiting: 'waiting for your approval',
  refused: 'refused',
  failed: 'failed',
  warnings: 'done, with warnings',
  declined: 'declined',
  approved: 'approved',
}

function Numbers({ week, allocation, site }: { week: Week[]; allocation: Allocation[]; site: string }) {
  const used = week.reduce((n, w) => n + w.gpu_hours, 0)
  const jobs = week.reduce((n, w) => n + w.jobs, 0)
  const finished = week.reduce((n, w) => n + w.finished, 0)
  const failed = week.reduce((n, w) => n + w.failed, 0)
  return (
    <section className="card" aria-labelledby="week-h">
      <h2 id="week-h">This week</h2>
      <dl className="tiles">
        <div className="tile">
          <dt>GPU-hours this week</dt>
          <dd>{hours(used)}</dd>
        </div>
        <div className="tile">
          <dt>Jobs this week</dt>
          <dd>
            {jobs}
            <span className="tile-sub">
              {finished} finished, {failed} failed
            </span>
          </dd>
        </div>
        {allocation.map((a) => (
          <AllocationTile key={a.site} a={a} />
        ))}
      </dl>
      <p>
        <a href={reportGpuHoursUrl({ site: site || null })} download>
          Download GPU-hours per project and month (CSV)
        </a>{' '}
        <span className="muted">for grant reports</span>
      </p>
      <p>
        <a href={reportUsageUrl({ site: site || null })} download>
          Download your usage history (CSV)
        </a>{' '}
        <span className="muted">for an allocation application: GPU-hours, GPU busy and jobs by month</span>
      </p>
    </section>
  )
}

function AllocationTile({ a }: { a: Allocation }) {
  if (a.allocation === null) {
    return (
      <div className="tile">
        <dt>Allocation</dt>
        <dd>
          {hours(a.gpu_hours)} GPU-hours used
          <span className="tile-sub">since {day(a.since)}. Your allocation isn’t known here; add it to your site config to see when it runs out.</span>
        </dd>
      </div>
    )
  }
  return (
    <div className="tile">
      <dt>Allocation used</dt>
      <dd>
        {hours(a.gpu_hours)} of {hours(a.allocation)}
        <span className="tile-sub">
          GPU-hours since {day(a.since)}, {a.scope}.{' '}
          {a.runs_out ? `At this rate it runs out on ${day(a.runs_out)}.` : 'At this rate it lasts the period.'}
          {a.jobs_without_figure ? ` ${plural(a.jobs_without_figure, 'job')} without a figure yet.` : ''}
        </span>
      </dd>
    </div>
  )
}
