// Your own view of each cluster: should I submit now, and is everything in place?
import { useEffect, useState } from 'react'
import {
  doctor,
  doctorRun,
  status,
  sync,
  type AccessPage,
  type ClusterChanges,
  type SiteChecks,
  type SiteStatus,
} from '../api/generated'
import { Icon, Marked } from '../components/Icon'
import { Markdown } from '../components/Markdown'
import { ProjectUsage } from '../components/ProjectUsage'
import { FreshnessLine } from '../components/SiteStrip'
import { Loading, ProblemNote } from '../components/States'
import { TermText } from '../components/Term'
import { ago, day, hours, when } from '../lib/format'
import { useNow, usePageTitle } from '../lib/hooks'
import { refreshAll } from '../lib/live'
import { checkTone, healthWords } from '../lib/tones'
import { problemOf, useApi, type Problem } from '../lib/useApi'

export function StatusView() {
  usePageTitle('Cluster status')
  const s = useApi('status', () => status())
  const checks = useApi('doctor', () => doctor())
  const now = useNow()
  const loaded = Boolean(s.data)
  useEffect(() => {
    // an alert links to /status#changes-SITE: go there once the page has it
    const id = decodeURIComponent(window.location.hash.slice(1))
    if (loaded && id) document.getElementById(id)?.scrollIntoView?.()
  }, [loaded])
  return (
    <>
      <div className="page-head">
        <h1>Cluster status</h1>
      </div>
      <p className="muted">Based on your own jobs and your site’s config; not on the whole cluster’s load.</p>
      {s.problem ? <ProblemNote problem={s.problem} onRetry={s.reload} title="The status couldn’t be loaded" /> : null}
      {!s.data && !s.problem ? <Loading what="the status" /> : null}
      {s.data?.errors.map((e) => (
        <p key={e} className="note note-warn">
          {e}
        </p>
      ))}
      {s.data?.sites.map((site) => (
        <Site
          key={site.site}
          site={site}
          checks={checks.data?.sites.find((c) => c.site === site.site) ?? null}
          now={now}
          onChecked={checks.reload}
        />
      ))}
    </>
  )
}

function Site({
  site,
  checks,
  now,
  onChecked,
}: {
  site: SiteStatus
  checks: SiteChecks | null
  now: Date
  onChecked: () => void
}) {
  const a = site.allocation
  const id = `site-${site.site}`
  return (
    <section className="card" aria-labelledby={id}>
      <h2 id={id}>{site.display_name}</h2>
      <p>
        Site facts: <strong>{site.trust}</strong> <span className="muted">({site.trust_why})</span>
      </p>
      <FreshnessLine freshness={site.freshness} sync={site.event_sync} now={now} />
      <SyncButton site={site} />
      <Changes site={site.site} changes={site.changes} />

      <h3>Should I submit now?</h3>
      <p>{site.typical_wait.text}.</p>
      <ProjectUsage usage={site.project_usage} now={now} />

      <h3>Maintenance and notices</h3>
      {site.notices.length === 0 ? (
        <p className="muted">None announced.</p>
      ) : (
        <ul className="notices">
          {site.notices.map((n, i) => (
            <li key={`${n.starts}${i}`}>
              <Marked tone={n.type === 'maintenance' ? 'warn' : 'info'}>
                {n.starts ? (
                  <>
                    <time dateTime={n.starts}>{when(n.starts)}</time>
                    {n.ends ? (
                      <>
                        {' '}
                        to <time dateTime={n.ends}>{when(n.ends)}</time>
                      </>
                    ) : null}
                    :{' '}
                  </>
                ) : null}
                {n.text}
                {n.url ? (
                  <>
                    {' '}
                    <a href={n.url} rel="noreferrer noopener" target="_blank">
                      More about it{' '}<span className="visually-hidden">(opens a new tab)</span>
                    </a>
                  </>
                ) : null}
              </Marked>
            </li>
          ))}
        </ul>
      )}

      {a ? (
        <>
          <h3>Allocation</h3>
          <p>
            {a.allocation !== null
              ? `${hours(a.gpu_hours)} of ${hours(a.allocation)} GPU-hours used since ${day(a.since)} (${a.scope}). `
              : `${hours(a.gpu_hours)} GPU-hours used since ${day(a.since)} (${a.scope}). `}
            {a.runs_out ? `At this rate it runs out on ${day(a.runs_out)}.` : ''}
          </p>
        </>
      ) : null}

      <Checks site={site.site} checks={checks} now={now} onChecked={onChecked} />
      {site.access ? <Access page={site.access} /> : null}
    </section>
  )
}

function Changes({ site, changes }: { site: string; changes: ClusterChanges }) {
  if (!changes.changes.length && !changes.adapted.length) return null
  const id = `changes-${site}`
  return (
    <>
      <h3 id={id}>Cluster changes</h3>
      {changes.changes.length ? (
        <div className="note note-warn">
          <Icon tone="warn" />
          <div>
            <p>The cluster changed in a way HPC Navigator doesn’t know yet:</p>
            <ul>
              {changes.changes.map((c) => (
                <li key={c}>{c}.</li>
              ))}
            </ul>
            <p>
              To adapt, ask your agent to run <code>{changes.command}</code>. It tests the change first, and you
              approve it with your fingerprint or password.
            </p>
          </div>
        </div>
      ) : null}
      {changes.adapted.map((d) =>
        d.kind === 'dialect' ? (
          <p key={d.name}>
            Adapted locally to version <strong>{d.name}</strong> on {day(d.applied_at)}
            {d.acting_tested ? '' : '; submitting and stopping stay off until tested'}.{' '}
            <span className="muted">
              To go back to the released version: <code>{d.undo}</code>
            </span>
          </p>
        ) : (
          <p key={d.name}>
            Added locally on {day(d.applied_at)}: <strong>{d.what}</strong>.{' '}
            <span className="muted">
              To remove it: <code>{d.undo}</code>
            </span>
          </p>
        ),
      )}
    </>
  )
}

function Access({ page }: { page: AccessPage }) {
  return (
    <>
      <h3>Access and allocations</h3>
      {page.rounds.length ? (
        <ul>
          {page.rounds.map((r) => (
            <li key={r.name}>
              {r.name}: {r.opens ? `opens ${day(r.opens)}, ` : ''}closes {day(r.closes)}
              {r.confirmed ? '' : ' (not confirmed yet)'}
            </li>
          ))}
        </ul>
      ) : null}
      {page.contacts.length ? (
        <ul>
          {page.contacts.map((c) => (
            <li key={c.name}>
              {c.url ? (
                <a href={c.url} rel="noreferrer noopener" target="_blank">
                  {c.name}
                </a>
              ) : (
                c.name
              )}
              : {c.about}
              {c.email ? (
                <>
                  {' '}
                  (<a href={`mailto:${c.email}`}>{c.email}</a>)
                </>
              ) : null}
            </li>
          ))}
        </ul>
      ) : null}
      <details className="access">
        <summary>How to get access and an allocation</summary>
        <Markdown text={page.text} shift={3} />
      </details>
    </>
  )
}

function SyncButton({ site }: { site: SiteStatus }) {
  const [busy, setBusy] = useState(false)
  const [said, setSaid] = useState('')
  const [problem, setProblem] = useState<Problem | null>(null)
  if (site.event_sync.how === 'none') return null
  async function go() {
    setBusy(true)
    setSaid('')
    setProblem(null)
    try {
      const r = await sync({ site: site.site })
      const s = r.sites[0]
      setSaid(s?.ok ? `Done: ${s.added} new events from ${s.files} files.` : `It didn’t work: ${s?.error ?? 'no answer'}`)
      refreshAll()
    } catch (err) {
      setProblem(problemOf(err))
    } finally {
      setBusy(false)
    }
  }
  return (
    <>
      <p className="actions-row">
        <button type="button" className="button" onClick={() => void go()} disabled={busy}>
          {busy ? 'Bringing in job events…' : 'Bring in job events now'}
        </button>
        <span className="muted">
          {site.event_sync.how === 'job'
            ? 'Starts a free CPU-only check job (about a minute); it is removed soon after.'
            : 'Reads the events folder on this machine.'}
        </span>
      </p>
      <p role="status">{said}</p>
      {problem ? <ProblemNote problem={problem} title="The job events couldn’t be brought in" /> : null}
    </>
  )
}

function Checks({
  site,
  checks,
  now,
  onChecked,
}: {
  site: string
  checks: SiteChecks | null
  now: Date
  onChecked: () => void
}) {
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState<Problem | null>(null)
  async function run() {
    setBusy(true)
    setProblem(null)
    try {
      await doctorRun({ site })
      onChecked()
      refreshAll()
    } catch (err) {
      setProblem(problemOf(err))
    } finally {
      setBusy(false)
    }
  }
  return (
    <>
      <h3>Health check</h3>
      {checks?.checked_at ? (
        <p>
          <Marked tone={checkTone(checks.worst)}>
            {healthWords(checks.worst)[0].toUpperCase() + healthWords(checks.worst).slice(1)}
          </Marked>{' '}
          <span className="muted">(checked {ago(checks.checked_at, now)})</span>
        </p>
      ) : (
        <p className="muted">Not checked yet. It takes a few seconds and uses no GPU.</p>
      )}
      {checks && checks.checks.length > 0 ? (
        <ul className="checks">
          {checks.checks.map((c) => (
            <li key={c.check}>
              <Marked tone={checkTone(c.status)}>
                <span className="check-name">{c.check}</span>: <TermText text={c.message} />
                {c.fix ? (
                  <>
                    {' '}
                    What to do: <TermText text={c.fix} />
                  </>
                ) : null}
              </Marked>
            </li>
          ))}
        </ul>
      ) : null}
      <p>
        <button type="button" className="button" onClick={() => void run()} disabled={busy}>
          {busy ? 'Checking…' : 'Run the health check now'}
        </button>
      </p>
      {problem ? <ProblemNote problem={problem} title="The health check couldn’t run" /> : null}
    </>
  )
}
