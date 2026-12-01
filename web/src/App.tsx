import { useEffect, useRef } from 'react'
import { alertList, session } from './api/generated'
import { Link } from './components/Link'
import { useLive } from './lib/live'
import { parseRoute, usePath } from './lib/router'
import { setDomainTerms } from './lib/glossary'
import { SessionContext, useSession } from './lib/session'
import { useApi } from './lib/useApi'
import { ActivityView } from './views/Activity'
import { AlertsView } from './views/Alerts'
import { DataView } from './views/Data'
import { Home } from './views/Home'
import { JobDetail } from './views/JobDetail'
import { Missing } from './views/Missing'
import { SettingsView } from './views/Settings'
import { StatusView } from './views/Status'
import { TemplatesView } from './views/Templates'

const NAV = [
  { to: '/', label: 'Your work', view: 'home' },
  { to: '/templates', label: 'Start a job', view: 'templates' },
  { to: '/alerts', label: 'Alerts', view: 'alerts' },
  { to: '/activity', label: 'Activity', view: 'activity' },
  { to: '/data', label: 'Data', view: 'data' },
  { to: '/status', label: 'Cluster status', view: 'status' },
  { to: '/settings', label: 'Settings', view: 'settings' },
] as const

export default function App() {
  const path = usePath()
  const route = parseRoute(path)
  const s = useApi('session', session)
  if (s.data) setDomainTerms(s.data.glossary ?? [])
  const alerts = useApi('alerts', alertList)
  const open = alerts.data?.open ?? 0
  const main = useRef<HTMLElement>(null)
  const first = useRef(true)

  // After moving to another page, start reading (and tabbing) from its content
  useEffect(() => {
    if (first.current) {
      first.current = false
      return
    }
    main.current?.focus()
  }, [path])

  return (
    <SessionContext.Provider value={s.data}>
      <a className="skip" href="#main">
        Skip to the content
      </a>
      <header className="top">
        <div className="top-inner">
          <Link to="/" className="brand">
            HPC Navigator
          </Link>
          <nav aria-label="Pages">
            <ul>
              {NAV.map((n) => (
                <li key={n.to}>
                  <Link to={n.to} current={route.view === n.view}>
                    {n.label}
                    {n.view === 'alerts' && open > 0 ? (
                      <>
                        {' '}
                        <span className="count">{open}</span> <span className="visually-hidden">open</span>
                      </>
                    ) : null}
                  </Link>
                </li>
              ))}
            </ul>
          </nav>
          <LiveState />
        </div>
      </header>
      <main id="main" ref={main} tabIndex={-1} className="page">
        <Modes />
        {route.view === 'home' ? <Home /> : null}
        {route.view === 'job' ? <JobDetail site={route.site} jobId={route.jobId} /> : null}
        {route.view === 'status' ? <StatusView /> : null}
        {route.view === 'settings' ? <SettingsView onChanged={s.reload} /> : null}
        {route.view === 'activity' ? <ActivityView /> : null}
        {route.view === 'alerts' ? <AlertsView /> : null}
        {route.view === 'data' ? <DataView /> : null}
        {route.view === 'templates' ? <TemplatesView /> : null}
        {route.view === 'missing' ? <Missing path={route.path} /> : null}
      </main>
    </SessionContext.Provider>
  )
}

function LiveState() {
  const { connection } = useLive()
  const words = {
    live: 'Updating live',
    connecting: 'Connecting…',
    down: 'Not updating: start hpcnav serve again',
  }[connection]
  return (
    <p className={`live live-${connection}`} role="status">
      <span className="live-dot" aria-hidden="true" />
      {words}
    </p>
  )
}

/** Record-only and restricted modes are said on every page, so nobody wonders. */
function Modes() {
  const data = useSession()
  if (!data || (data.advice && !data.restricted)) return null
  return (
    <p className="modes">
      {!data.advice ? 'Advice is off (record-only mode): verdicts and suggestions are kept, not shown. ' : ''}
      {data.restricted ? 'Restricted mode: file names and paths are hidden. ' : ''}
      <Link to="/settings">Change this in Settings</Link>
    </p>
  )
}
