// "Alerts" (WP2.4): one per problem, as the collector raised them, each with the page that
// explains it; the ones that cleared in the last day below. Which rules, browser notifications
// and quiet hours are chosen in Settings.
import { alertList, type Alert } from '../api/generated'
import { Icon } from '../components/Icon'
import { Link } from '../components/Link'
import { Empty, Loading, ProblemNote } from '../components/States'
import { TermText } from '../components/Term'
import { ago } from '../lib/format'
import { useNow, usePageTitle } from '../lib/hooks'
import type { Tone } from '../lib/tones'
import { useApi } from '../lib/useApi'

const TONE: Record<Alert['severity'], Tone> = { bad: 'bad', warn: 'warn', info: 'good' }

export function AlertsView() {
  usePageTitle('Alerts')
  const a = useApi('alerts', alertList)
  const now = useNow()
  const open = a.data?.alerts.filter((x) => x.closed_at === null) ?? []
  const cleared = a.data?.alerts.filter((x) => x.closed_at !== null) ?? []
  return (
    <>
      <div className="page-head">
        <h1>Alerts</h1>
      </div>
      {a.problem && !a.data ? <ProblemNote problem={a.problem} onRetry={a.reload} title="The alerts couldn’t be loaded" /> : null}
      {!a.data && !a.problem ? <Loading what="the alerts" /> : null}
      {a.data ? (
        <>
          <section className="card" aria-labelledby="open-h">
            <h2 id="open-h">Open</h2>
            {open.length === 0 ? (
              <p className="all-clear">
                <Icon tone="good" />
                <span>No open alerts. While the dashboard runs, it checks your jobs every few minutes.</span>
              </p>
            ) : (
              <AlertItems items={open} now={now} />
            )}
          </section>
          {cleared.length ? (
            <section className="card" aria-labelledby="cleared-h">
              <h2 id="cleared-h">Cleared in the last day</h2>
              <AlertItems items={cleared} now={now} />
            </section>
          ) : null}
          <p className="muted">
            Choose which alerts you get, browser notifications and quiet hours in <Link to="/settings">Settings</Link>.
          </p>
        </>
      ) : null}
      {a.data && a.data.alerts.length === 0 ? (
        <Empty title="Nothing has needed you yet">
          <p>Alerts come from the dashboard while it runs (hpcnav serve), and from hpcnav alerts.</p>
        </Empty>
      ) : null}
    </>
  )
}

function AlertItems({ items, now }: { items: Alert[]; now: Date }) {
  return (
    <ol className="attention">
      {items.map((a) => (
        <li key={a.id}>
          <Icon tone={a.closed_at ? 'good' : TONE[a.severity]} />
          <div>
            <p className="attention-title">
              <TermText text={a.title} />
            </p>
            <p className="muted">
              {a.rule_name}. Since {ago(a.opened_at, now)}
              {a.closed_at ? `, cleared ${ago(a.closed_at, now)}` : ''}.
            </p>
          </div>
          <Link to={a.link} className="button">
            Open{' '}<span className="visually-hidden">{a.title}</span>
          </Link>
        </li>
      ))}
    </ol>
  )
}
