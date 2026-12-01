// Advice on or off, restricted mode, registered environments, and the theme.
import { useState } from 'react'
import { getSettings, putSettings, type Settings, type SettingsChange } from '../api/generated'
import { Empty, Loading, ProblemNote } from '../components/States'
import { usePageTitle } from '../lib/hooks'
import { refreshAll } from '../lib/live'
import { saveTheme, savedTheme, type Theme } from '../lib/theme'
import { problemOf, useApi, type Problem } from '../lib/useApi'

export function SettingsView({ onChanged }: { onChanged: () => void }) {
  usePageTitle('Settings')
  const s = useApi('settings', getSettings, { live: false })
  return (
    <>
      <div className="page-head">
        <h1>Settings</h1>
      </div>
      {s.problem && !s.data ? (
        <ProblemNote problem={s.problem} onRetry={s.reload} title="The settings couldn’t be loaded" />
      ) : null}
      {!s.data && !s.problem ? <Loading what="the settings" /> : null}
      {s.data ? (
        <Form
          settings={s.data}
          onSaved={() => {
            s.reload()
            onChanged()
            refreshAll()
          }}
        />
      ) : null}
      <ThemeChoice />
    </>
  )
}

function Form({ settings, onSaved }: { settings: Settings; onSaved: () => void }) {
  const [saving, setSaving] = useState(false)
  const [said, setSaid] = useState('')
  const [problem, setProblem] = useState<Problem | null>(null)

  async function change(c: SettingsChange, words: string) {
    setSaving(true)
    setProblem(null)
    setSaid('')
    try {
      await putSettings(c)
      setSaid(words)
      onSaved()
    } catch (err) {
      setProblem(problemOf(err))
    } finally {
      setSaving(false)
    }
  }

  return (
    <>
      <section className="card" aria-labelledby="advice-h">
        <h2 id="advice-h">What the dashboard tells you</h2>
        <div className="setting">
          <input
            type="checkbox"
            id="advice"
            checked={settings.advice}
            disabled={saving}
            aria-describedby="advice-d"
            onChange={(e) =>
              void change({ advice: e.target.checked }, e.target.checked ? 'Advice is on.' : 'Advice is off.')
            }
          />
          <label htmlFor="advice">Show verdicts and suggestions (advice)</label>
          <p id="advice-d" className="muted">
            Off is record-only mode: verdicts are still worked out and kept, but neither this page nor your agent shows
            them. Useful to see how things are before any advice changes them.
          </p>
        </div>
        <div className="setting">
          <input
            type="checkbox"
            id="restricted"
            checked={settings.restricted}
            disabled={saving}
            aria-describedby="restricted-d"
            onChange={(e) =>
              void change(
                { restricted: e.target.checked },
                e.target.checked ? 'Restricted mode is on.' : 'Restricted mode is off.',
              )
            }
          />
          <label htmlFor="restricted">Restricted-project mode</label>
          <p id="restricted-d" className="muted">
            Hides file names, paths and sample IDs on these pages and in what your agent reads, for projects whose
            data must not be shown.
          </p>
        </div>
        <p role="status">{said}</p>
        {problem ? <ProblemNote problem={problem} title="The change wasn’t saved" /> : null}
      </section>

      <AlertChoices settings={settings} saving={saving} change={change} />

      <Domains settings={settings} saving={saving} change={change} />

      <section className="card" aria-labelledby="env-h">
        <h2 id="env-h">Registered environments</h2>
        {settings.environments.length === 0 ? (
          <Empty title="No environments registered yet">
            <p>
              Register the Python environment or image your jobs use, so the health check can test it:{' '}
              <code>hpcnav env add NAME PYTHON</code>, with the path to the Python your jobs run.
            </p>
          </Empty>
        ) : (
          <div className="table-wrap" tabIndex={0} role="region" aria-label="Environments table">
            <table>
              <thead>
                <tr>
                  <th scope="col">Name</th>
                  <th scope="col">Cluster</th>
                  <th scope="col">Python</th>
                  <th scope="col">Image</th>
                </tr>
              </thead>
              <tbody>
                {settings.environments.map((e) => (
                  <tr key={`${e.site}/${e.name}`}>
                    <th scope="row">{e.name}</th>
                    <td>{e.site}</td>
                    <td>
                      <code className="wrap">{e.python}</code>
                    </td>
                    <td>{e.image ? <code className="wrap">{e.image}</code> : <span className="muted">–</span>}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </>
  )
}

function AlertChoices({
  settings,
  saving,
  change,
}: {
  settings: Settings
  saving: boolean
  change: (c: SettingsChange, words: string) => Promise<void>
}) {
  const a = settings.alerts
  const [from, setFrom] = useState(a.quiet_from ?? '')
  const [to, setTo] = useState(a.quiet_to ?? '')
  const [said, setSaid] = useState('')
  const off = a.rules.filter((r) => !r.on).map((r) => r.id)
  const canNotify = typeof Notification !== 'undefined'

  async function browser(on: boolean) {
    setSaid('')
    if (on && canNotify && Notification.permission !== 'granted') {
      const answer = await Notification.requestPermission()
      if (answer !== 'granted') {
        setSaid('This browser blocks notifications from this page: allow them in its site settings first.')
        return
      }
    }
    await change({ browser_alerts: on }, on ? 'Browser notifications are on.' : 'Browser notifications are off.')
  }

  return (
    <section className="card" aria-labelledby="alerts-h">
      <h2 id="alerts-h">Alerts</h2>
      <fieldset className="choice choice-column">
        <legend>Alert me when</legend>
        {a.rules.map((r) => (
          <label key={r.id}>
            <input
              type="checkbox"
              checked={r.on}
              disabled={saving}
              onChange={(e) =>
                void change(
                  { alert_rules_off: e.target.checked ? off.filter((x) => x !== r.id) : [...off, r.id] },
                  'Saved.',
                )
              }
            />{' '}
            {r.name}
          </label>
        ))}
      </fieldset>
      <div className="setting">
        <input
          type="checkbox"
          id="browser-alerts"
          checked={a.browser}
          disabled={saving || !canNotify}
          aria-describedby="browser-d"
          onChange={(e) => void browser(e.target.checked)}
        />
        <label htmlFor="browser-alerts">Browser notifications</label>
        <p id="browser-d" className="muted">
          {canNotify
            ? 'While a page of this dashboard is open, new alerts also show as notifications, except in your quiet hours. The list on the Alerts page is always kept.'
            : 'This browser can’t show notifications; the Alerts page lists them.'}
        </p>
      </div>
      <fieldset className="choice">
        <legend>Quiet hours (no browser notifications)</legend>
        <div className="actions-row">
          <label>
            From <input type="time" value={from} onChange={(e) => setFrom(e.target.value)} />
          </label>
          <label>
            to <input type="time" value={to} onChange={(e) => setTo(e.target.value)} />
          </label>
          <button
            type="button"
            className="button"
            disabled={saving}
            onClick={() =>
              void change({ quiet_from: from, quiet_to: to }, from && to ? `Quiet from ${from} to ${to}.` : 'No quiet hours.')
            }
          >
            Save quiet hours
          </button>
        </div>
      </fieldset>
      <p role="status">{said}</p>
    </section>
  )
}

function ThemeChoice() {
  const [theme, setTheme] = useState<Theme>(savedTheme)
  function pick(t: Theme) {
    setTheme(t)
    saveTheme(t)
  }
  const options: [Theme, string][] = [
    ['system', 'As my system'],
    ['light', 'Light'],
    ['dark', 'Dark'],
  ]
  return (
    <section className="card" aria-labelledby="theme-h">
      <h2 id="theme-h">Appearance</h2>
      <fieldset className="choice">
        <legend>Theme</legend>
        {options.map(([value, label]) => (
          <label key={value}>
            <input type="radio" name="theme" value={value} checked={theme === value} onChange={() => pick(value)} />{' '}
            {label}
          </label>
        ))}
      </fieldset>
      <p className="muted">Kept in this browser only.</p>
    </section>
  )
}

function Domains({
  settings,
  saving,
  change,
}: {
  settings: Settings
  saving: boolean
  change: (c: SettingsChange, words: string) => Promise<void>
}) {
  const all = settings.domains ?? []
  if (all.length === 0) return null
  const on = all.filter((d) => d.on).map((d) => d.name)
  return (
    <section className="card" aria-labelledby="domains-h">
      <h2 id="domains-h">Your field of research</h2>
      <p className="muted">
        A domain pack adds your field’s templates, tool profiles, known errors, progress from your tools’ own files and
        hover definitions. It changes nothing for anyone else, and never approvals or limits.
      </p>
      {all.map((d) => (
        <div className="setting" key={d.name}>
          <input
            type="checkbox"
            id={`domain-${d.name}`}
            checked={d.on}
            disabled={saving}
            aria-describedby={`domain-${d.name}-d`}
            onChange={(e) =>
              void change(
                { domains: e.target.checked ? [...on, d.name] : on.filter((n) => n !== d.name) },
                `${d.title} is ${e.target.checked ? 'on' : 'off'}.`,
              )
            }
          />
          <label htmlFor={`domain-${d.name}`}>
            {d.title}
            {d.suggested && !d.on ? <span className="muted"> (suggested by your site)</span> : null}
          </label>
          <p id={`domain-${d.name}-d`} className="muted">
            {d.about}
          </p>
        </div>
      ))}
    </section>
  )
}
