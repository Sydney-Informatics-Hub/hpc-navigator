// A site's state in one line: health, how far its facts are trusted, the next maintenance,
// and how fresh the data is (design principle 8).
import type { EventSync, Freshness, SiteStrip as Strip } from '../api/generated'
import { ago, when } from '../lib/format'
import { useSession } from '../lib/session'
import { usageWords } from '../lib/usage'
import { checkTone, healthWords } from '../lib/tones'
import { Icon, Marked } from './Icon'
import { Link } from './Link'
import { TermText } from './Term'

export function SiteStrips({ sites, now }: { sites: Strip[]; now: Date }) {
  return (
    <div className="strips">
      {sites.map((s) => (
        <SiteStripRow key={s.site} strip={s} now={now} />
      ))}
    </div>
  )
}

function SiteStripRow({ strip, now }: { strip: Strip; now: Date }) {
  const session = useSession()
  const why = session?.sites.find((x) => x.site === strip.site)?.trust_why
  const m = strip.next_maintenance
  return (
    <section className="strip" aria-label={`${strip.display_name} at a glance`}>
      <ul className="pills">
        <li className={`pill pill-${checkTone(strip.health)}`}>
          <Marked tone={checkTone(strip.health)}>
            <Link to="/status">
              {strip.display_name} {healthWords(strip.health)}
            </Link>
            {strip.checked_at ? <span className="muted"> · checked {ago(strip.checked_at, now)}</span> : null}
          </Marked>
        </li>
        <li className="pill">
          Site facts: {strip.trust}
          {why ? <span className="muted"> ({why})</span> : null}
        </li>
        <li className={m ? 'pill pill-warn' : 'pill'}>
          {m ? (
            <Marked tone="warn">
              Maintenance <time dateTime={m.starts ?? undefined}>{when(m.starts)}</time>
            </Marked>
          ) : (
            'No maintenance announced'
          )}
        </li>
        {strip.project_usage.projects.map((u) => {
          const words = usageWords(u)
          return words ? (
            <li key={u.project} className="pill">
              <Link to="/status">
                Project {u.project}: {words}
              </Link>
            </li>
          ) : null
        })}
      </ul>
      <FreshnessLine freshness={strip.freshness} sync={strip.event_sync} now={now} />
    </section>
  )
}

/** When the job list and the jobs' own events were last brought in, or why they couldn't be. */
export function FreshnessLine({ freshness, sync, now }: { freshness: Freshness; sync: EventSync; now: Date }) {
  return (
    <ul className="fresh">
      <li>
        {freshness.ok ? (
          <span className="muted">
            Jobs read <time dateTime={freshness.fetched_at ?? undefined}>{ago(freshness.fetched_at, now)}</time>
          </span>
        ) : (
          <span className="fresh-bad">
            <Icon tone="bad" />
            <span>
              Can’t read the job list{freshness.fetched_at ? ` (last read ${ago(freshness.fetched_at, now)})` : ''}:{' '}
              {freshness.error}
              {freshness.fix ? <> What to do: {freshness.fix}</> : null}
            </span>
          </span>
        )}
      </li>
      <li>
        <SyncWords sync={sync} now={now} />
      </li>
    </ul>
  )
}

export function SyncWords({ sync, now }: { sync: EventSync; now: Date }) {
  if (sync.ok === false && sync.how !== 'none') {
    return (
      <span className="fresh-bad">
        <Icon tone="warn" />
        <span>
          Job events: the last sync failed{sync.error ? `: ${sync.error}` : ''}
          {sync.fix ? <> What to do: {sync.fix}</> : null}
          {sync.synced_at ? ` (last good one ${ago(sync.synced_at, now)})` : ''}
        </span>
      </span>
    )
  }
  if (sync.synced_at) {
    return (
      <span className="muted">
        Job events synced <time dateTime={sync.synced_at}>{ago(sync.synced_at, now)}</time>
        {sync.missing ? ' (no job has written any yet)' : ''}
      </span>
    )
  }
  if (sync.how === 'none') {
    return (
      <span className="muted">
        Job events (progress, checkpoints, GPU use) aren’t brought in: <TermText text={sync.why} />
      </span>
    )
  }
  return <span className="muted">Job events: not synced yet</span>
}
