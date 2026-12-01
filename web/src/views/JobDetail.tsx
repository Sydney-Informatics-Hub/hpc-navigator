// One job: is it working, is it safe, what happened, and what to change.
import { useState } from 'react'
import {
  checkNow,
  jobDetail,
  jobLogs,
  type CheckNow,
  type Job,
  type JobDetail as Detail,
  type LogTail,
} from '../api/generated'
import { CopyButton } from '../components/Copy'
import { Icon, Marked } from '../components/Icon'
import { GpuHours, JobState, ProgressCell } from '../components/Job'
import { Link } from '../components/Link'
import { Empty, Loading, ProblemNote } from '../components/States'
import { TermText } from '../components/Term'
import { TimeChart } from '../components/TimeChart'
import { ago, percent, when } from '../lib/format'
import { isEnded } from '../lib/jobs'
import { useNow, usePageTitle } from '../lib/hooks'
import { refreshAll } from '../lib/live'
import { useSession } from '../lib/session'
import { verdictLabel, verdictTone } from '../lib/tones'
import { problemOf, useApi, type Problem } from '../lib/useApi'

export function JobDetail({ site, jobId }: { site: string; jobId: string }) {
  const d = useApi(`job:${site}/${jobId}`, () => jobDetail(site, jobId))
  const name = d.data?.job.name ?? jobId
  usePageTitle(name)
  return (
    <>
      <p className="back">
        <Link to="/">← Your work</Link>
      </p>
      {d.problem && !d.data ? (
        <>
          <h1>{jobId}</h1>
          <ProblemNote problem={d.problem} onRetry={d.reload} title="This job couldn’t be loaded" />
        </>
      ) : null}
      {!d.data && !d.problem ? <Loading what="the job" /> : null}
      {d.data ? <Body d={d.data} onChange={d.reload} /> : null}
    </>
  )
}

function Body({ d, onChange }: { d: Detail; onChange: () => void }) {
  const j = d.job
  const now = useNow()
  const session = useSession()
  const siteName = session?.sites.find((s) => s.site === j.site)?.display_name ?? j.site
  return (
    <>
      <div className="page-head">
        <h1>{j.name}</h1>
      </div>
      <p className="job-headline">
        <JobState job={j} />
      </p>
      {j.next_step ? (
        <p className="next-step">
          <strong>Next step:</strong> <TermText text={j.next_step} />
        </p>
      ) : null}
      {j.error && !j.plain.includes(j.error) ? <p className="muted">Error: {j.error}</p> : null}
      <dl className="facts">
        <Fact term="Cluster">{siteName}</Fact>
        {j.project ? <Fact term="Project">{j.project}</Fact> : null}
        <Fact term="GPUs">{j.gpu ?? 'none'}</Fact>
        {j.node ? <Fact term="Node">{j.node}</Fact> : null}
        <Fact term="Submitted">
          <time dateTime={j.submitted_at ?? undefined}>{when(j.submitted_at)}</time>
          {d.submitted_by ? ` by ${d.submitted_by}` : ''}
        </Fact>
        {j.started_at ? (
          <Fact term="Started">
            <time dateTime={j.started_at}>{when(j.started_at)}</time>
          </Fact>
        ) : null}
        {j.ended_at ? (
          <Fact term="Ended">
            <time dateTime={j.ended_at}>{when(j.ended_at)}</time>
          </Fact>
        ) : null}
        <Fact term="GPU-hours so far">
          <GpuHours job={j} />
        </Fact>
        {j.restarts ? <Fact term="Restarts">{j.restarts}</Fact> : null}
        {j.progress ? (
          <Fact term="Progress">
            <ProgressCell job={j} />
          </Fact>
        ) : null}
      </dl>
      <Groups job={j} />
      <Working d={d} onChange={onChange} />
      <Safe d={d} now={now} />
      <Timeline d={d} />
      <Log site={j.site} jobId={j.id} open={j.state === 'failed' || j.state === 'restarting'} />
      <RunRecord d={d} />
    </>
  )
}

function Fact({ term, children }: { term: string; children: React.ReactNode }) {
  return (
    <div>
      <dt>{term}</dt>
      <dd>{children}</dd>
    </div>
  )
}

function Working({ d, onChange }: { d: Detail; onChange: () => void }) {
  const a = d.assessment
  const [checking, setChecking] = useState(false)
  const [checked, setChecked] = useState<CheckNow | null>(null)
  const [problem, setProblem] = useState<Problem | null>(null)

  async function check() {
    setChecking(true)
    setProblem(null)
    try {
      setChecked(await checkNow(d.job.site, d.job.id))
      onChange()
      refreshAll()
    } catch (err) {
      setProblem(problemOf(err))
    } finally {
      setChecking(false)
    }
  }

  const busy = d.metrics.map((m) => ({ time: m.time, value: m.gpu_util_pct }))
  const memory = d.metrics.map((m) => ({
    time: m.time,
    value: m.gpu_mem_used_bytes !== null && m.gpu_mem_total_bytes ? (100 * m.gpu_mem_used_bytes) / m.gpu_mem_total_bytes : null,
  }))
  const latest = d.metrics.at(-1)

  return (
    <section className="card" aria-labelledby="working-h">
      <h2 id="working-h">Is it working?</h2>
      {a.hidden ? (
        <p className="muted">Advice is off (record-only mode): a verdict was kept, not shown.</p>
      ) : a.verdict ? (
        <div className="verdict">
          <p className="verdict-name">
            <Marked tone={verdictTone(a.verdict.verdict)}>{verdictLabel(a.verdict.verdict, a.verdict.title)}</Marked>
          </p>
          {a.verdict.plain ? (
            <p>
              <TermText text={a.verdict.plain} />
            </p>
          ) : null}
          {a.verdict.suggestion ? (
            <p className="next-step">
              <strong>What to change:</strong> <TermText text={a.verdict.suggestion} />
            </p>
          ) : null}
          <Evidence evidence={a.verdict.evidence} />
        </div>
      ) : (
        <p className="muted">{a.reason ?? 'No verdict yet.'}</p>
      )}
      {d.can_check_now ? (
        <p className="actions-row">
          <button type="button" className="button" onClick={() => void check()} disabled={checking}>
            {checking ? 'Checking…' : 'Check the GPU now'}
          </button>
          <span className="muted">Reads one sample; it doesn’t change the job.</span>
        </p>
      ) : null}
      <div role="status">
        {checked ? (
          <p>
            Sampled just now: GPU busy {percent(checked.sample.gpu_util_pct)}
            {checked.assessment.verdict && !checked.assessment.hidden
              ? `, ${lowerFirst(verdictLabel(checked.assessment.verdict.verdict))}`
              : checked.assessment.reason
                ? `. ${checked.assessment.reason}`
                : ''}
          </p>
        ) : null}
      </div>
      {problem ? <ProblemNote problem={problem} title="The GPU couldn’t be checked" /> : null}
      {d.metrics.length >= 2 ? (
        <div className="charts">
          <TimeChart
            title="GPU busy"
            points={busy}
            describe={latest ? `Latest ${percent(latest.gpu_util_pct)}` : ''}
          />
          <TimeChart
            title="GPU memory used"
            points={memory}
            describe={memory.at(-1)?.value != null ? `Latest ${percent(memory.at(-1)?.value)}` : ''}
          />
        </div>
      ) : (
        <p className="muted">
          {d.metrics.length === 1 ? 'Only one GPU sample so far.' : isEnded(d.job) ? 'No GPU use was recorded.' : 'No GPU use recorded yet.'}{' '}
          Jobs started with <code>hpcnav-run</code> record it every minute.
        </p>
      )}
    </section>
  )
}

function lowerFirst(s: string): string {
  return s.charAt(0).toLowerCase() + s.slice(1)
}

/** Progress per part of the work (per sample, from a pipeline's trace), when a reader gives it. */
function Groups({ job }: { job: Job }) {
  const p = job.progress
  const groups = p?.groups ?? []
  if (!p || groups.length === 0) return null
  const unit = p.unit ?? 'steps'
  return (
    <section className="card" aria-labelledby="groups-h">
      <h2 id="groups-h">Progress per sample</h2>
      <p className="muted">From {p.tool ? `${p.tool}’s` : 'the tool’s'} own file, read by the event sync.</p>
      <div className="table-wrap" tabIndex={0} role="region" aria-label={`${unit} done per sample`}>
        <table>
          <thead>
            <tr>
              <th scope="col">Sample</th>
              <th scope="col">{unit[0].toUpperCase() + unit.slice(1)} done</th>
              <th scope="col">Failed</th>
            </tr>
          </thead>
          <tbody>
            {groups.map((g) => (
              <tr key={g.name}>
                <th scope="row">{g.name}</th>
                <td>{g.total ? `${g.done} of ${g.total}` : g.done}</td>
                <td>{g.failed ? <Marked tone="bad">{g.failed}</Marked> : 0}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  )
}

interface ProfileNote {
  tool?: string
  applied?: boolean
  why?: string
  busy_pct?: number[]
  source?: string
}

function Evidence({ evidence }: { evidence: unknown }) {
  const text =
    typeof evidence === 'string'
      ? evidence
      : evidence && typeof evidence === 'object' && 'text' in evidence && typeof evidence.text === 'string'
        ? evidence.text
        : null
  const profile =
    evidence && typeof evidence === 'object' && 'profile' in evidence ? (evidence.profile as ProfileNote) : null
  if (!text && !profile) return null
  return (
    <details>
      <summary>How we know</summary>
      {text ? <p className="evidence">{text}</p> : null}
      {profile ? (
        <p className="evidence">
          {profile.applied
            ? `Judged by ${profile.tool}’s profile: it usually shows GPU busy ${profile.busy_pct?.join('–')} %.`
            : `${profile.tool} has a profile (${profile.source}), not used here: ${profile.why}.`}
        </p>
      ) : null}
    </details>
  )
}

function Safe({ d, now }: { d: Detail; now: Date }) {
  const m = d.maintenance
  const tone = m.safe === true ? 'good' : m.safe === false ? 'bad' : 'quiet'
  return (
    <section className="card" aria-labelledby="safe-h">
      <h2 id="safe-h">Is it safe?</h2>
      <p>
        <strong>The next maintenance: </strong>
        {m.notice ? (
          <>
            <time dateTime={m.notice.starts ?? undefined}>{when(m.notice.starts)}</time> ({m.notice.text}).{' '}
          </>
        ) : null}
      </p>
      <p>
        <Marked tone={tone}>
          <TermText text={m.text} />
        </Marked>
      </p>
      <h3>Checkpoints</h3>
      {d.checkpoints.length === 0 ? (
        <p className="muted">
          None reported. A job that saves checkpoints with <code>hpcnav-job</code> can resume after a stop instead of
          starting again.
        </p>
      ) : (
        <ul className="checkpoints">
          {d.checkpoints.slice(0, 5).map((c, i) => (
            <li key={`${c.time}${i}`}>
              <time dateTime={c.time ?? undefined}>{ago(c.time, now)}</time>: {c.path ?? 'saved'}
              {c.verified ? ', verified' : ''}
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}

function Timeline({ d }: { d: Detail }) {
  return (
    <section className="card" aria-labelledby="timeline-h">
      <h2 id="timeline-h">What happened</h2>
      <ol className="timeline">
        {d.timeline.map((t, i) => (
          <li key={`${t.time}${i}`} className={t.severity === 'warning' ? 'is-warning' : undefined}>
            <time dateTime={t.time ?? undefined}>{when(t.time)}</time>
            <span>
              {t.severity === 'warning' ? <Icon tone="warn" /> : null}
              {t.text}
            </span>
          </li>
        ))}
      </ol>
    </section>
  )
}

function Log({ site, jobId, open }: { site: string; jobId: string; open: boolean }) {
  const [asked, setAsked] = useState(open)
  return (
    <section className="card" aria-labelledby="log-h">
      <h2 id="log-h">The end of its log</h2>
      {asked ? (
        <LogBody site={site} jobId={jobId} />
      ) : (
        <p>
          <button type="button" className="button" onClick={() => setAsked(true)}>
            Show the end of the log
          </button>{' '}
          <span className="muted">It can take up to half a minute to arrive.</span>
        </p>
      )}
    </section>
  )
}

function LogBody({ site, jobId }: { site: string; jobId: string }) {
  const l = useApi<LogTail>(`log:${site}/${jobId}`, () => jobLogs(site, jobId), { live: false })
  if (l.problem) return <ProblemNote problem={l.problem} onRetry={l.reload} title="The log couldn’t be read" />
  if (!l.data) return <Loading what="the log" />
  const log = l.data
  return (
    <>
      {log.known_errors.map((e) => (
        <div key={`${e.id}${e.line}`} className="note note-warn">
          <Icon tone="warn" />
          <div>
            <p className="note-title">
              Known error, line {e.line}: {e.cause}
            </p>
            <p>What to do: {e.fix}</p>
          </div>
        </div>
      ))}
      {log.text.trim() ? (
        <>
          <p className="muted">
            The job’s own output{log.truncated ? ', the last lines only' : ''}. It is shown as text and never acted on.
          </p>
          <pre className="log" tabIndex={0} aria-label="The end of the log">
            {log.text}
          </pre>
          <p>
            <button type="button" className="button" onClick={l.reload}>
              Read it again
            </button>
          </p>
        </>
      ) : (
        <Empty title="The log is empty so far">
          <p>A job that hasn’t started writes nothing yet.</p>
        </Empty>
      )}
    </>
  )
}

function command(record: Record<string, unknown> | null): string | null {
  const c = record?.command
  if (Array.isArray(c)) return c.map(String).join(' ')
  return typeof c === 'string' ? c : null
}

function RunRecord({ d }: { d: Detail }) {
  const r = d.job.record
  const cmd = command(r)
  return (
    <section className="card" aria-labelledby="record-h">
      <h2 id="record-h">Command and run record</h2>
      <dl className="facts">
        <Fact term="Submitted by">{d.submitted_by ?? 'unknown'}</Fact>
        <Fact term="Command">{cmd ? <code>{cmd}</code> : <span className="muted">not recorded</span>}</Fact>
        {typeof r?.image_digest === 'string' ? (
          <Fact term="Image">
            <code className="wrap">{r.image_digest}</code>
          </Fact>
        ) : null}
        {typeof r?.git_commit === 'string' ? (
          <Fact term="Code version">
            <code>{r.git_commit.slice(0, 12)}</code>
            {r.git_dirty ? ' with uncommitted changes' : ''}
          </Fact>
        ) : null}
        {d.methods.record_path ? (
          <Fact term="Record file">
            <code className="wrap">{d.methods.record_path}</code>
          </Fact>
        ) : null}
      </dl>
      <h3>Draft methods paragraph</h3>
      <p className="methods">{d.methods.paragraph}</p>
      {!d.methods.complete ? (
        <p className="muted">
          Fill in the parts in [brackets]. Start jobs with <code>hpcnav-run</code> to record them by themselves.
        </p>
      ) : null}
      <CopyButton text={d.methods.paragraph} label="Copy the paragraph" />
    </section>
  )
}
