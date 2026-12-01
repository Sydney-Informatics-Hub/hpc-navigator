// The API's answers for the unit tests: recorded from the demo cluster by
// `uv run python tools/demo_site.py record web/src/fixtures` (Python tests check they still fit
// the API's models), served through a fetch stub.
import axe from 'axe-core'
import { vi } from 'vitest'
import type { Activity, AlertList, Data, Home, JobDetail, LogTail, Session, Settings, Status } from '../api/generated'
import activityJson from '../fixtures/activity.json'
import alertsJson from '../fixtures/alerts.json'
import dataJson from '../fixtures/data.json'
import doctorJson from '../fixtures/doctor.json'
import homeJson from '../fixtures/home.json'
import esm2Json from '../fixtures/job-esm2.json'
import testRunJson from '../fixtures/job-test-run.json'
import waitingJson from '../fixtures/job-waiting.json'
import logsJson from '../fixtures/logs-test-run.json'
import recorded from '../fixtures/recorded.json'
import sessionJson from '../fixtures/session.json'
import settingsJson from '../fixtures/settings.json'
import statusJson from '../fixtures/status.json'

/** A deep copy, so a test can change it freely. */
function copy<T>(x: unknown): T {
  return structuredClone(x) as T
}

export const fixtures = {
  session: () => copy<Session>(sessionJson),
  home: () => copy<Home>(homeJson),
  esm2: () => copy<JobDetail>(esm2Json),
  testRun: () => copy<JobDetail>(testRunJson),
  waiting: () => copy<JobDetail>(waitingJson),
  logs: () => copy<LogTail>(logsJson),
  status: () => copy<Status>(statusJson),
  settings: () => copy<Settings>(settingsJson),
  doctor: () => copy<unknown>(doctorJson),
  activity: () => copy<Activity>(activityJson),
  alerts: () => copy<AlertList>(alertsJson),
  data: () => copy<Data>(dataJson),
}

export const RECORDED_AT = new Date(recorded.recorded_at)

type Answer = unknown | ((init: RequestInit) => unknown)
export type Routes = Record<string, Answer>

/** The default answer for each path (without its query). */
export function defaultRoutes(): Routes {
  return {
    'GET /api/session': fixtures.session(),
    'GET /api/home': fixtures.home(),
    'GET /api/jobs/demo/1001': fixtures.esm2(),
    'GET /api/jobs/demo/1004': fixtures.testRun(),
    'GET /api/jobs/demo/1002': fixtures.waiting(),
    'GET /api/jobs/demo/1004/logs': fixtures.logs(),
    'GET /api/status': fixtures.status(),
    'GET /api/settings': fixtures.settings(),
    'GET /api/doctor': fixtures.doctor(),
    'GET /api/activity': fixtures.activity(),
    'GET /api/alerts': fixtures.alerts(),
    'GET /api/data': fixtures.data(),
  }
}

export class Reply {
  readonly status: number
  readonly body: unknown
  constructor(status: number, body: unknown) {
    this.status = status
    this.body = body
  }
}

/** Stub fetch with these routes; returns the mock, whose calls tests can inspect. */
export function serve(overrides: Routes = {}) {
  const routes = { ...defaultRoutes(), ...overrides }
  const mock = vi.fn(async (url: string, init: RequestInit = {}) => {
    const path = url.split('?')[0]
    const key = `${init.method ?? 'GET'} ${path}`
    if (!(key in routes)) return json(404, { error: `no fixture for ${key}`, fix: null })
    let answer = routes[key]
    if (typeof answer === 'function') answer = await (answer as (i: RequestInit) => unknown)(init)
    if (answer instanceof Error) throw answer
    if (answer instanceof Reply) return json(answer.status, answer.body)
    return json(200, answer)
  })
  vi.stubGlobal('fetch', mock)
  return mock
}

function json(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } })
}

/** The page at this path, as the browser would open it. */
export function openAt(path: string): void {
  window.history.replaceState(null, '', path)
}

/** axe's structural checks (colour contrast needs a real browser: the Playwright tests). */
export async function axeViolations(root: Element = document.body): Promise<string[]> {
  const result = await axe.run(root, {
    runOnly: { type: 'tag', values: ['wcag2a', 'wcag2aa', 'wcag21aa', 'wcag22aa', 'best-practice'] },
    rules: { 'color-contrast': { enabled: false } },
  })
  return result.violations.map((v) => `${v.id}: ${v.help} (${v.nodes.map((n) => n.target.join(' ')).join(', ')})`)
}
