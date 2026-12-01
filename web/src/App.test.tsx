// Each view against the API's recorded answers for the demo cluster: what a researcher reads,
// the empty and error states, and axe's structural checks.
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import App from './App'
import { setCsrfToken } from './api/http'
import { RECORDED_AT, Reply, axeViolations, fixtures, openAt, serve } from './test/serve'

beforeEach(() => {
  setCsrfToken(null)
  vi.useFakeTimers({ toFake: ['Date'], now: RECORDED_AT })
})

async function show(path: string) {
  openAt(path)
  render(<App />)
  await screen.findByRole('heading', { level: 1 })
}

describe('Your work', () => {
  it('leads with what needs a decision, most GPU-hours first', async () => {
    serve()
    await show('/')
    const attention = await screen.findByRole('region', { name: 'Needs your attention' })
    const items = within(within(attention).getByRole('list', { name: 'Jobs that need you' })).getAllByRole('listitem')
    expect(items).toHaveLength(5)
    expect(items[0]).toHaveTextContent('esm2-finetune: GPU busy 34 % and memory 12 % used')
    expect(items[0]).toHaveTextContent('2.0 GPU-hours at stake')
    expect(within(attention).getByText(/And 1 more item/)).toBeInTheDocument()
    // the job's name leads to its page
    expect(within(items[0]).getAllByRole('link')[0]).toHaveAttribute('href', '/jobs/demo/1001')
  })

  it('shows every job in plain words, with progress, verdict and last checkpoint', async () => {
    serve()
    await show('/')
    const table = await screen.findByRole('table')
    const row = within(table).getByRole('row', { name: /esm2-finetune/ })
    expect(row).toHaveTextContent('Running')
    expect(row).toHaveTextContent('3 of 10 epochs')
    expect(within(row).getByRole('progressbar', { name: /3 of 10 epochs/ })).toBeInTheDocument()
    expect(row).toHaveTextContent('Too big a GPU, 34 % busy')
    expect(row).toHaveTextContent(/2\d min ago, verified/)
    const waiting = within(table).getByRole('row', { name: /alphafold-batch/ })
    expect(waiting).toHaveTextContent('Waiting for an H200: none is free right now')
    // one site: no site column
    expect(within(table).queryByRole('columnheader', { name: 'Site' })).toBeNull()
  })

  it('says how fresh the data is, and the week, the allocation and the export', async () => {
    serve()
    await show('/')
    expect(await screen.findByText(/Demo cluster healthy/)).toBeInTheDocument()
    expect(screen.getByText(/Jobs read/)).toBeInTheDocument()
    expect(screen.getByText(/Job events .* aren’t brought in/)).toBeInTheDocument()
    expect(screen.getByText(/Maintenance/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Project demo-lab: 3 of 4 GPUs in use' })).toHaveAttribute('href', '/status')
    expect(screen.getByText(/At this rate it runs out on/)).toBeInTheDocument()
    const csv = screen.getByRole('link', { name: /Download GPU-hours/ })
    expect(csv).toHaveAttribute('href', '/api/report/gpu-hours.csv')
    expect(screen.getByText('hpcnav logs test-run')).toBeInTheDocument()
  })

  it('has no structural accessibility problems', async () => {
    serve()
    await show('/')
    await screen.findByRole('table')
    expect(await axeViolations()).toEqual([])
  })

  it('invites a first job when there is none', async () => {
    const home = fixtures.home()
    home.jobs = []
    home.attention = []
    home.attention_total = 0
    home.approvals = []
    serve({ 'GET /api/home': home })
    await show('/')
    expect(await screen.findByText('No jobs this week. Start your first job')).toBeInTheDocument()
    expect(screen.getByText(/Nothing needs you right now/)).toBeInTheDocument()
  })

  it('invites adding a cluster when none is set up', async () => {
    const home = fixtures.home()
    home.sites = []
    home.jobs = []
    home.errors = ['No sites are set up yet']
    serve({ 'GET /api/home': home })
    await show('/')
    expect(await screen.findByText('Add your cluster to get started')).toBeInTheDocument()
    expect(screen.getByText('hpcnav site add apollo')).toBeInTheDocument()
  })

  it('says what to do when the dashboard server is gone, never a raw exception', async () => {
    serve({ 'GET /api/home': new TypeError('Failed to fetch') })
    await show('/')
    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('The dashboard isn’t answering')
    expect(alert).toHaveTextContent('hpcnav serve')
    expect(alert).not.toHaveTextContent('TypeError')
  })

  it('passes on the server’s error and its fix', async () => {
    const mock = serve({
      'GET /api/home': new Reply(503, { error: 'Can’t reach Apollo: the VPN is off', fix: 'Connect to the VPN' }),
    })
    await show('/')
    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('Can’t reach Apollo: the VPN is off')
    expect(alert).toHaveTextContent('What to do: Connect to the VPN')
    const calls = mock.mock.calls.length
    fireEvent.click(within(alert).getByRole('button', { name: 'Try again' }))
    await waitFor(() => expect(mock.mock.calls.length).toBeGreaterThan(calls))
  })

  it('adds a site column and filter only for several sites', async () => {
    const session = fixtures.session()
    session.multi_site = true
    session.sites.push({ ...session.sites[0], site: 'other', display_name: 'Other cluster' })
    const mock = serve({ 'GET /api/session': session })
    await show('/')
    const table = await screen.findByRole('table')
    expect(within(table).getByRole('columnheader', { name: 'Site' })).toBeInTheDocument()
    fireEvent.change(screen.getByRole('combobox', { name: 'Site' }), { target: { value: 'other' } })
    await waitFor(() => expect(mock.mock.calls.some(([url]) => url === '/api/home?site=other')).toBe(true))
  })

  it('hides verdicts in record-only mode and says so', async () => {
    const session = fixtures.session()
    session.advice = false
    const home = fixtures.home()
    home.attention = home.attention.filter((i) => i.kind !== 'low_efficiency')
    for (const j of home.jobs) j.verdict = null
    serve({ 'GET /api/session': session, 'GET /api/home': home })
    await show('/')
    expect(await screen.findByText(/Advice is off \(record-only mode\)/)).toBeInTheDocument()
    const row = within(await screen.findByRole('table')).getByRole('row', { name: /esm2-finetune/ })
    expect(row).toHaveTextContent('Advice is off')
    expect(row).not.toHaveTextContent('Too big a GPU')
  })
})

describe('Approvals', () => {
  it('puts a waiting request first, with why it waits and who asked', async () => {
    serve()
    await show('/')
    const waiting = await screen.findByRole('list', { name: 'Waiting for your approval' })
    const [item] = within(waiting).getAllByRole('listitem')
    expect(item).toHaveTextContent(/Waiting for your approval: Submit esm2-full-\d{4}-\d{4}-[0-9a-f]{4} on Demo cluster: 2 GPUs/)
    expect(item).toHaveTextContent('about 12 GPU-hours')
    expect(item).toHaveTextContent('claude asked')
    expect(item).toHaveTextContent('“the full fine-tune on all 12 cohorts, as you asked”')
    expect(item).toHaveTextContent('It waits for you because:it asks for 2 GPUs; more than 1 GPU needs approval')
    const id = fixtures.home().approvals[0].id
    expect(within(item).getByRole('button', { name: `Decline request ${id}` })).toBeEnabled()
    expect(within(item).getByRole('button', { name: `Approve request ${id}` })).toHaveAccessibleDescription(
      'Approving asks for your fingerprint or password.',
    )
  })

  it('approves with the numbers shown, after the system dialog', async () => {
    const id = fixtures.home().approvals[0].id
    let answer: (v: unknown) => void = () => undefined
    const mock = serve({
      [`POST /api/approvals/${id}/approve`]: () =>
        new Promise((resolve) => {
          answer = resolve
        }),
    })
    await show('/')
    const waiting = await screen.findByRole('list', { name: 'Waiting for your approval' })
    fireEvent.click(within(waiting).getByRole('button', { name: /^Approve/ }))
    expect(await within(waiting).findByText('Answer the dialog on this computer: your fingerprint or password.')).toBeInTheDocument()
    const post = mock.mock.calls.find(([, init]) => init?.method === 'POST')
    expect(post?.[1]?.body).toBe('{"gpus":2,"gpu_hours":12}')
    expect((post?.[1]?.headers as Record<string, string>)['x-hpcnav-csrf']).toBe('demo-token')
    await act(async () => {
      answer({ action: 'submit', status: 'done', summary: 'Approved and submitted esm2-full', site: 'demo', job: null, job_id: '2003', request_id: id, warnings: [] })
      await Promise.resolve()
    })
    expect(await within(waiting).findByText('Approved and submitted esm2-full.')).toBeInTheDocument()
  })

  it('says why an approval didn’t happen, and keeps the request', async () => {
    const id = fixtures.home().approvals[0].id
    serve({
      [`POST /api/approvals/${id}/approve`]: new Reply(409, { error: 'not approved: the dialog was cancelled', fix: null }),
    })
    await show('/')
    const waiting = await screen.findByRole('list', { name: 'Waiting for your approval' })
    fireEvent.click(within(waiting).getByRole('button', { name: /^Approve/ }))
    expect(await within(waiting).findByRole('alert')).toHaveTextContent('not approved: the dialog was cancelled')
    expect(within(waiting).getByRole('button', { name: /^Decline/ })).toBeEnabled()
  })

  it('declines without a dialog', async () => {
    const id = fixtures.home().approvals[0].id
    const mock = serve({
      [`POST /api/approvals/${id}/decline`]: { action: 'decline', status: 'done', summary: `Declined request ${id}`, site: 'demo', job: null, job_id: null, request_id: id, warnings: [] },
    })
    await show('/')
    const waiting = await screen.findByRole('list', { name: 'Waiting for your approval' })
    fireEvent.click(within(waiting).getByRole('button', { name: /^Decline/ }))
    expect(await within(waiting).findByText(`Declined request ${id}.`)).toBeInTheDocument()
    expect(mock.mock.calls.some(([url, init]) => url === `/api/approvals/${id}/decline` && init?.method === 'POST')).toBe(true)
  })

  it('says what the agent did today, with its reasons', async () => {
    serve()
    await show('/')
    const agent = await screen.findByRole('region', { name: 'What your agent did today' })
    expect(agent).toHaveTextContent('waiting for your approval because “the full fine-tune on all 12 cohorts, as you asked”')
    expect(within(agent).getByRole('link', { name: /Everything your agent and the cluster did/ })).toHaveAttribute('href', '/activity')
  })
})

describe('Agent and cluster activity', () => {
  it('shows the agent’s steps and the cluster’s in one feed, newest first', async () => {
    serve()
    await show('/activity')
    expect(screen.getByRole('heading', { level: 1, name: 'Agent and cluster activity' })).toBeInTheDocument()
    const feed = await screen.findByRole('region', { name: 'What happened' })
    const items = within(feed).getAllByRole('listitem')
    const text = (i: HTMLElement) => i.textContent ?? ''
    // the agent's side: a command with its reason, and a request with its cost
    const submitted = items.find((i) => /Ran hpcnav submit: submitted/.test(text(i)))
    expect(submitted).toHaveTextContent('claude')
    expect(submitted).toHaveTextContent('Because “check the latest checkpoint on the test split before the full run”')
    const asked = items.find((i) => /Asked for your approval \(request \d+\): Submit esm2-full/.test(text(i)))
    expect(asked).toHaveTextContent('about 12.0 GPU-hours')
    // yours: approvals and declines
    expect(items.some((i) => /You \(Approval\).*Approved request \d+ with your fingerprint or password/.test(text(i)))).toBe(true)
    expect(items.some((i) => /Declined request \d+: Submit esm2-sweep/.test(text(i)))).toBe(true)
    // the cluster's side: job events and alerts, each linking to the page that explains it
    const checkpoint = items.find((i) => /esm2-finetune: Checkpoint saved/.test(text(i)))
    expect(checkpoint).toHaveTextContent('Cluster')
    expect(within(checkpoint as HTMLElement).getByRole('link', { name: /^Open/ })).toHaveAttribute('href', '/jobs/demo/1001')
    const guard = items.find((i) => /crashy: The crash loop guard stopped it/.test(text(i)))
    expect(guard).toHaveTextContent('HPC Navigator')
    expect(items.some((i) => /Transfer \d+: the copy checked out/.test(text(i)))).toBe(true)
    // newest first
    const times = items.map((i) => i.querySelector('time')?.getAttribute('dateTime') ?? '')
    expect([...times].sort().reverse()).toEqual(times)
    expect(await axeViolations()).toEqual([])
  })

  it('filters by agent (with the jobs it started) and by job', async () => {
    const mock = serve()
    await show('/activity')
    const who = await screen.findByRole('combobox', { name: 'Who' })
    expect(within(who).getByRole('option', { name: 'claude and the jobs it started' })).toBeInTheDocument()
    fireEvent.change(who, { target: { value: '-' } })
    await waitFor(() => expect(mock.mock.calls.some(([url]) => url === '/api/activity?agent=-')).toBe(true))
    fireEvent.change(screen.getByRole('combobox', { name: 'Job' }), { target: { value: 'crashy' } })
    await waitFor(() => expect(mock.mock.calls.some(([url]) => url === '/api/activity?agent=-&job=crashy')).toBe(true))
  })

  it('says when nothing matches the filters', async () => {
    const a = fixtures.activity()
    a.feed = []
    serve({ 'GET /api/activity': a })
    await show('/activity')
    expect(await screen.findByText('Nothing in the last 7 days')).toBeInTheDocument()
  })

  it('stops everything the agent started only after a confirmation', async () => {
    const [job] = fixtures.activity().agent_jobs
    const mock = serve({
      'POST /api/agent-jobs/stop': { results: [{ action: 'stop', status: 'done', summary: `Stopped ${job.name}`, site: 'demo', job: job.name, job_id: job.job_id, request_id: null, warnings: [] }], errors: [] },
    })
    await show('/activity')
    const region = await screen.findByRole('region', { name: 'Jobs your agent started' })
    expect(region).toHaveTextContent(`${job.name}: Waiting`)
    fireEvent.click(within(region).getByRole('button', { name: 'Stop everything my agent started…' }))
    expect(within(region).getByRole('group')).toHaveTextContent('Stop 1 job? Each loses its work since its last checkpoint.')
    expect(mock.mock.calls.some(([, init]) => init?.method === 'POST')).toBe(false)
    fireEvent.click(within(region).getByRole('button', { name: 'Yes, stop it' }))
    expect(await within(region).findByText(`Stopped ${job.name}.`)).toBeInTheDocument()
    const post = mock.mock.calls.find(([, init]) => init?.method === 'POST')
    expect(post?.[1]?.body).toBe(JSON.stringify({ jobs: [{ site: 'demo', job_id: job.job_id }] }))
  })
})

describe('Alerts', () => {
  it('lists open alerts, a decision first, each with the page that explains it', async () => {
    serve()
    await show('/alerts')
    const open = await screen.findByRole('region', { name: 'Open' })
    const items = within(open).getAllByRole('listitem')
    expect(items[0]).toHaveTextContent(/Waiting for your approval: Submit esm2-full/)
    expect(within(items[0]).getByRole('link', { name: /^Open/ })).toHaveAttribute('href', '/')
    const stuck = items.find((i) => i.textContent?.includes('stuck-start'))
    expect(stuck).toHaveTextContent('A job is stuck starting for more than 3 minutes')
    expect(within(stuck as HTMLElement).getByRole('link', { name: /^Open/ })).toHaveAttribute('href', '/jobs/demo/1005')
    expect(await axeViolations()).toEqual([])
  })

  it('counts open alerts in the navigation', async () => {
    serve()
    await show('/')
    const nav = screen.getByRole('navigation', { name: 'Pages' })
    expect(await within(nav).findByRole('link', { name: `Alerts ${fixtures.alerts().open} open` })).toHaveAttribute('href', '/alerts')
  })

  it('chooses rules and quiet hours in Settings, with the CSRF token', async () => {
    const mock = serve({ 'PUT /api/settings': () => fixtures.settings() })
    await show('/settings')
    const region = await screen.findByRole('region', { name: 'Alerts' })
    fireEvent.click(within(region).getByRole('checkbox', { name: 'A job finished or failed' }))
    await waitFor(() => expect(mock.mock.calls.some(([, i]) => i?.method === 'PUT')).toBe(true))
    const put = mock.mock.calls.find(([, init]) => init?.method === 'PUT')
    expect(put?.[1]?.body).toBe('{"alert_rules_off":["job_ended"]}')
    fireEvent.change(within(region).getByLabelText('From'), { target: { value: '22:00' } })
    fireEvent.change(within(region).getByLabelText('to'), { target: { value: '07:00' } })
    fireEvent.click(within(region).getByRole('button', { name: 'Save quiet hours' }))
    await waitFor(() =>
      expect(mock.mock.calls.some(([, i]) => i?.body === '{"quiet_from":"22:00","quiet_to":"07:00"}')).toBe(true),
    )
    // jsdom has no notifications: the page says the list is kept instead
    expect(within(region).getByRole('checkbox', { name: 'Browser notifications' })).toBeDisabled()
    expect(await axeViolations()).toEqual([])
  })

  it('turns a domain pack on in Settings, saying when a site suggests it', async () => {
    const settings = {
      ...fixtures.settings(),
      domains: [
        { name: 'bioinformatics', title: 'Bioinformatics', about: 'Pipelines and basecalling.', on: false, suggested: true },
      ],
    }
    const mock = serve({ 'GET /api/settings': settings, 'PUT /api/settings': () => settings })
    await show('/settings')
    const region = await screen.findByRole('region', { name: 'Your field of research' })
    expect(region).toHaveTextContent('Bioinformatics (suggested by your site)')
    fireEvent.click(within(region).getByRole('checkbox', { name: /Bioinformatics/ }))
    await waitFor(() => expect(mock.mock.calls.some(([, i]) => i?.body === '{"domains":["bioinformatics"]}')).toBe(true))
    expect(await axeViolations()).toEqual([])
  })

  it('asks the browser before turning notifications on', async () => {
    const asked = vi.fn(async () => 'granted')
    vi.stubGlobal('Notification', Object.assign(vi.fn(), { permission: 'default', requestPermission: asked }))
    const mock = serve({ 'PUT /api/settings': () => fixtures.settings() })
    await show('/settings')
    const region = await screen.findByRole('region', { name: 'Alerts' })
    fireEvent.click(within(region).getByRole('checkbox', { name: 'Browser notifications' }))
    await waitFor(() => expect(mock.mock.calls.some(([, i]) => i?.body === '{"browser_alerts":true}')).toBe(true))
    expect(asked).toHaveBeenCalledOnce()
  })
})

describe('Job detail', () => {
  it('answers is it working, is it safe and what to change', async () => {
    serve()
    await show('/jobs/demo/1001')
    expect(screen.getByRole('heading', { level: 1, name: 'esm2-finetune' })).toBeInTheDocument()
    const working = screen.getByRole('region', { name: 'Is it working?' })
    expect(working).toHaveTextContent('Too big a GPU')
    expect(working).toHaveTextContent('What to change: Ask for a GPU fraction')
    expect(working).toHaveTextContent(', or use a larger batch')
    const safe = screen.getByRole('region', { name: 'Is it safe?' })
    expect(safe).toHaveTextContent(/It saves checkpoints.*\(last 22 min ago\)/)
    expect(safe).toHaveTextContent('ckpt/epoch_003.ckpt, verified')
    const record = screen.getByRole('region', { name: 'Command and run record' })
    expect(record).toHaveTextContent('python train.py --epochs 10')
    expect(record).toHaveTextContent('jdoe@example.org')
    expect(record).toHaveTextContent('Computations ran on Demo cluster')
    expect(screen.getByRole('region', { name: 'What happened' })).toHaveTextContent('Submitted')
  })

  it('defines the terms that stay, on hover or focus', async () => {
    serve()
    await show('/jobs/demo/1001')
    const term = within(screen.getByRole('region', { name: 'Is it working?' })).getByRole('button', {
      name: 'fraction',
    })
    expect(term).toHaveAccessibleDescription(/A share of one GPU/)
    act(() => term.focus())
    expect(term.closest('.term')).toHaveClass('is-open')
    fireEvent.keyDown(window, { key: 'Escape' })
    expect(term.closest('.term')).not.toHaveClass('is-open')
  })

  it('reads the GPU chart with the keyboard, and as a table', async () => {
    serve()
    await show('/jobs/demo/1001')
    const [busy] = screen.getAllByRole('slider')
    expect(busy).toHaveAccessibleName('GPU busy')
    act(() => busy.focus())
    fireEvent.keyDown(busy, { key: 'Home' })
    expect(busy).toHaveAttribute('aria-valuenow', '0')
    expect(busy.getAttribute('aria-valuetext')).toMatch(/: \d+ %$/)
    fireEvent.keyDown(busy, { key: 'ArrowRight' })
    expect(busy).toHaveAttribute('aria-valuenow', '1')
  })

  it('checks the GPU on request, sending the CSRF token', async () => {
    const mock = serve({
      'POST /api/jobs/demo/1001/check-now': {
        sample: { ...fixtures.esm2().metrics[0], gpu_util_pct: 37 },
        assessment: fixtures.esm2().assessment,
      },
    })
    await show('/jobs/demo/1001')
    fireEvent.click(screen.getByRole('button', { name: 'Check the GPU now' }))
    expect(await screen.findByText(/Sampled just now: GPU busy 37 %, too big a GPU/)).toBeInTheDocument()
    const post = mock.mock.calls.find(([, init]) => init?.method === 'POST')
    expect((post?.[1]?.headers as Record<string, string>)['x-hpcnav-csrf']).toBe('demo-token')
  })

  it('opens a failed job’s log with the known error explained', async () => {
    serve()
    await show('/jobs/demo/1004')
    const log = screen.getByRole('region', { name: 'The end of its log' })
    expect(await within(log).findByText(/Known error, line 4: A Python package is missing/)).toBeInTheDocument()
    expect(log).toHaveTextContent('What to do: Install it in the image or environment the job uses')
    expect(log).toHaveTextContent('It is shown as text and never acted on')
    expect(screen.getByRole('region', { name: 'Command and run record' })).toHaveTextContent('Fill in the parts')
    expect(await axeViolations()).toEqual([])
  })

  it('loads a running job’s log only when asked (it can be slow)', async () => {
    const mock = serve()
    await show('/jobs/demo/1001')
    expect(mock.mock.calls.some(([url]) => String(url).endsWith('/logs'))).toBe(false)
    expect(screen.getByRole('button', { name: 'Show the end of the log' })).toBeInTheDocument()
  })

  it('shows progress per sample and a verdict judged by the tool’s profile', async () => {
    const d = fixtures.esm2()
    d.job.progress = {
      done: 5,
      total: null,
      eta_s: null,
      time: null,
      unit: 'tasks',
      failed: 1,
      tool: 'Nextflow',
      groups: [
        { name: 'WT_REP1', done: 3, failed: 0, total: null },
        { name: 'WT_REP2', done: 2, failed: 1, total: null },
      ],
    }
    d.assessment.verdict = {
      verdict: 'working_well',
      title: 'As expected for Nextflow',
      plain: 'GPU busy 30 %: as expected for Nextflow',
      suggestion: null,
      thresholds_version: null,
      time: null,
      evidence: { text: 'median 30 %', profile: { tool: 'Nextflow', applied: true, busy_pct: [1, 100] } },
    }
    serve({ 'GET /api/jobs/demo/1001': d })
    await show('/jobs/demo/1001')
    const working = screen.getByRole('region', { name: 'Is it working?' })
    expect(working).toHaveTextContent('As expected for Nextflow')
    expect(working).toHaveTextContent('Judged by Nextflow’s profile: it usually shows GPU busy 1–100 %')
    const groups = screen.getByRole('region', { name: 'Progress per sample' })
    expect(within(groups).getByRole('row', { name: /WT_REP2/ })).toHaveTextContent('WT_REP221')
    expect(screen.getByText('5 tasks done, 1 failed')).toBeInTheDocument()
    expect(await axeViolations()).toEqual([])
  })

  it('explains a job it can’t find', async () => {
    serve({ 'GET /api/jobs/demo/nope': new Reply(404, { error: 'No job called nope on Demo cluster', fix: 'hpcnav jobs --all lists them' }) })
    await show('/jobs/demo/nope')
    expect(await screen.findByRole('alert')).toHaveTextContent('No job called nope on Demo cluster')
  })
})

describe('Cluster status', () => {
  it('shows the typical wait, notices and the health check', async () => {
    serve()
    await show('/status')
    const site = await screen.findByRole('region', { name: 'Demo cluster' })
    expect(site).toHaveTextContent('Your jobs waited about 60 min to start (median of 7 in the last 7 days)')
    expect(site).toHaveTextContent('Driver update; running jobs are stopped')
    expect(await within(site).findByText('Healthy')).toBeInTheDocument()
    // this site can't bring in job events: no button, the reason instead
    expect(within(site).queryByRole('button', { name: /Bring in job events/ })).toBeNull()
    expect(site).toHaveTextContent(/the site config doesn.t say CPU-only check jobs are free/)
    expect(await axeViolations()).toEqual([])
  })

  it('shows the project’s GPU quota, what is in use and its averages, never free GPUs', async () => {
    const status = fixtures.status()
    const usage = status.sites[0].project_usage
    usage.projects[0] = {
      ...usage.projects[0],
      gpu_in_use: 2.5,
      gpu_quota: 8,
      shared: true,
      averages: [
        { period: '24h', gpu_allocated: 2.1, gpu_busy_pct: null, gpu_memory_pct: 61.2 },
        { period: '7d', gpu_allocated: 1.6, gpu_busy_pct: 42.5, gpu_memory_pct: 58 },
      ],
    }
    serve({ 'GET /api/status': status })
    await show('/status')
    const site = await screen.findByRole('region', { name: 'Demo cluster' })
    expect(within(site).getByRole('heading', { name: 'Your project’s GPUs' })).toBeInTheDocument()
    expect(site).toHaveTextContent('demo-lab: 2.5 of 8 GPUs in use, with 12 CPU cores and 50 GB of memory.')
    expect(within(site).getByRole('meter', { name: 'demo-lab: 2.5 of 8 GPUs in use' })).toHaveAttribute('value', '2.5')
    expect(site).toHaveTextContent('Everyone’s work in the project counts here, not only yours.')
    const week = within(site).getByRole('row', { name: /Last 7 days/ })
    expect(week).toHaveTextContent('1.6')
    expect(week).toHaveTextContent('43 %')
    expect(within(site).getByRole('row', { name: /Last 24 hours/ })).toHaveTextContent('–')
    expect(site).toHaveTextContent('Free GPUs on the whole cluster aren’t shown')
    expect(await axeViolations()).toEqual([])
  })

  it('keeps older project figures and says why when a read fails', async () => {
    const status = fixtures.status()
    status.sites[0].project_usage.error = 'runai did not answer within 60 s'
    serve({ 'GET /api/status': status })
    await show('/status')
    const site = await screen.findByRole('region', { name: 'Demo cluster' })
    expect(site).toHaveTextContent('The latest figures couldn’t be read: runai did not answer within 60 s These are older ones.')
  })

  it('says what changed at the cluster, how to adapt, and what is adapted locally', async () => {
    const status = fixtures.status()
    expect(status.sites[0].changes.changes).toEqual([])
    status.sites[0].changes.changes = ['2 fields not found in the scheduler’s output (list_phase, phase)']
    status.sites[0].changes.adapted = [
      {
        name: '2.26',
        kind: 'dialect',
        what: 'dialect 2.26',
        applied_at: '2026-10-26T09:00:00+00:00',
        summary: null,
        acting_tested: false,
        undo: 'hpcnav adapt undo 2.26 --site demo --reason ...',
      },
      {
        name: 'nccl-timeout',
        kind: 'known_error',
        what: 'known error nccl-timeout',
        applied_at: '2026-10-26T09:00:00+00:00',
        summary: null,
        acting_tested: false,
        undo: 'hpcnav adapt undo nccl-timeout --site demo --reason ...',
      },
    ]
    serve({ 'GET /api/status': status })
    await show('/status')
    const site = await screen.findByRole('region', { name: 'Demo cluster' })
    expect(within(site).getByRole('heading', { name: 'Cluster changes' })).toHaveAttribute('id', 'changes-demo')
    expect(site).toHaveTextContent('2 fields not found in the scheduler’s output (list_phase, phase).')
    expect(site).toHaveTextContent('To adapt, ask your agent to run hpcnav adapt start.')
    expect(site).toHaveTextContent(
      'Adapted locally to version 2.26 on Oct 26, 2026; submitting and stopping stay off until tested.',
    )
    expect(site).toHaveTextContent(
      'Added locally on Oct 26, 2026: known error nccl-timeout. To remove it: hpcnav adapt undo nccl-timeout',
    )
    expect(await axeViolations()).toEqual([])
  })

  it('brings in job events on request where it can', async () => {
    const status = fixtures.status()
    status.sites[0].event_sync.how = 'job'
    status.sites[0].event_sync.why = null
    serve({
      'GET /api/status': status,
      'POST /api/sync': { errors: [], sites: [{ ...status.sites[0].event_sync, ok: true, added: 4, files: 2 }] },
    })
    await show('/status')
    fireEvent.click(await screen.findByRole('button', { name: 'Bring in job events now' }))
    expect(await screen.findByText('Done: 4 new events from 2 files.')).toBeInTheDocument()
  })
})

describe('Access and allocations', () => {
  it('shows the site pack’s page on Cluster status, with its contacts', async () => {
    const status = fixtures.status()
    status.sites[0].access = {
      text: '# Access and allocations: Demo\n\n## Getting access\n\n- Ask the helpdesk. *(docs: the site)*\n',
      contacts: [{ name: 'Helpdesk', about: 'accounts and allocations', url: 'https://help.example.org/', email: null }],
      rounds: [{ name: '2027 round 1', opens: null, closes: '2026-12-01', url: null, confirmed: false }],
    }
    serve({ 'GET /api/status': status })
    await show('/status')
    expect(await screen.findByRole('heading', { level: 3, name: 'Access and allocations' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Helpdesk' })).toHaveAttribute('href', 'https://help.example.org/')
    expect(screen.getByText(/2027 round 1: closes .*\(not confirmed yet\)/)).toBeInTheDocument()
    expect(screen.getByText('How to get access and an allocation')).toBeInTheDocument()
    expect(await axeViolations()).toEqual([])
  })

  it('offers the usage history for an allocation application', async () => {
    serve()
    await show('/')
    expect(await screen.findByRole('link', { name: 'Download your usage history (CSV)' })).toHaveAttribute(
      'href',
      '/api/report/usage.csv',
    )
  })
})

describe('Start from a template', () => {
  const list = {
    site: 'demo',
    can_submit: true,
    templates: [
      {
        name: 'bioinformatics/nextflow-local',
        about: 'A Nextflow pipeline inside one job, with its local executor',
        origin: 'domain' as const,
        domain: 'bioinformatics',
        notes: ['Keep sample names out of the job name: they show in lists and alerts.'],
        text: '# A Nextflow pipeline\nname: pipeline-run\n',
        fields: {
          name: 'pipeline-run',
          command: 'nextflow run main.nf',
          image: 'nextflow/nextflow:26.10.3',
          gpu: 0,
          cpu: 16,
          memory: '64G',
          expected_hours: 12,
        },
      },
    ],
  }
  const preview = {
    text: '# A Nextflow pipeline\nname: rnaseq-run\n',
    summary: 'Submit rnaseq-run-1027-0300-ab12 on Demo cluster: CPU only, for about 12 h',
    gpus: 0,
    gpu_hours: 0,
    gpu_hours_at_most: 0,
    needs_approval: [],
    warnings: [],
  }

  it('fills one in, shows the cost, and submits it with a reason and the CSRF token', async () => {
    const mock = serve({
      'GET /api/templates': list,
      'POST /api/templates/preview': preview,
      'POST /api/templates/submit': {
        action: 'submit',
        status: 'done',
        summary: 'Submitted rnaseq-run-1027-0300-ab12.',
        site: 'demo',
        job: 'rnaseq-run-1027-0300-ab12',
        job_id: '2001',
        request_id: null,
        warnings: [],
      },
    })
    await show('/templates')
    const pick = await screen.findByRole('region', { name: 'Templates' })
    expect(pick).toHaveTextContent('For your field')
    fireEvent.click(within(pick).getByRole('button', { name: 'Use bioinformatics/nextflow-local' }))
    const fill = screen.getByRole('region', { name: 'Fill in bioinformatics/nextflow-local' })
    expect(fill).toHaveTextContent('Keep sample names out of the job name')
    fireEvent.change(within(fill).getByLabelText('Job name'), { target: { value: 'rnaseq-run' } })
    fireEvent.click(within(fill).getByRole('button', { name: 'Check it and show the cost' }))
    const cost = await screen.findByRole('region', { name: 'What it would cost' })
    expect(cost).toHaveTextContent('Within your approval limits: it would start without asking.')
    const sent = mock.mock.calls.find(([url]) => String(url).includes('/preview'))
    expect(JSON.parse(String(sent?.[1]?.body)).name).toBe('rnaseq-run')
    const submit = within(cost).getByRole('button', { name: 'Submit' })
    expect(submit).toBeDisabled() // no reason yet
    fireEvent.change(within(cost).getByLabelText('Why this job'), { target: { value: 'the cohort' } })
    fireEvent.click(submit)
    expect(await within(cost).findByRole('link', { name: 'Follow the job' })).toHaveAttribute('href', '/jobs/demo/2001')
    const post = mock.mock.calls.find(([url]) => String(url).includes('/submit'))
    expect((post?.[1]?.headers as Record<string, string>)['x-hpcnav-csrf']).toBe('demo-token')
    expect(JSON.parse(String(post?.[1]?.body)).reason).toBe('the cohort')
    // a changed field makes the cost stale: check again before submitting
    fireEvent.change(within(fill).getByLabelText('GPUs'), { target: { value: '1' } })
    expect(screen.queryByRole('region', { name: 'What it would cost' })).toBeNull()
    expect(screen.getByText(/check it again to see the cost/)).toBeInTheDocument()
    expect(await axeViolations()).toEqual([])
  })

  async function reachSubmit(routes: Parameters<typeof serve>[0]) {
    serve({ 'GET /api/templates': list, ...routes })
    await show('/templates')
    const pick = await screen.findByRole('region', { name: 'Templates' })
    fireEvent.click(within(pick).getByRole('button', { name: 'Use bioinformatics/nextflow-local' }))
    const fill = screen.getByRole('region', { name: 'Fill in bioinformatics/nextflow-local' })
    fireEvent.click(within(fill).getByRole('button', { name: 'Check it and show the cost' }))
    return fill
  }

  it('shows a submit error beside the Submit button, not in the form above the cost', async () => {
    const fill = await reachSubmit({
      'POST /api/templates/preview': preview,
      'POST /api/templates/submit': new Reply(409, {
        error: 'Can’t reach Demo cluster: the VPN is off',
        fix: 'Connect to the VPN, then submit again',
      }),
    })
    const cost = await screen.findByRole('region', { name: 'What it would cost' })
    fireEvent.change(within(cost).getByLabelText('Why this job'), { target: { value: 'the cohort' } })
    const submit = within(cost).getByRole('button', { name: 'Submit' })
    fireEvent.click(submit)
    const alert = await within(cost).findByRole('alert')
    expect(alert).toHaveTextContent('It wasn’t submitted')
    expect(alert).toHaveTextContent('Can’t reach Demo cluster: the VPN is off')
    expect(alert).toHaveTextContent('What to do: Connect to the VPN, then submit again')
    expect(submit.closest('.submit')).toContainElement(alert)
    expect(within(fill).queryByRole('alert')).toBeNull()
    expect(submit).toBeEnabled() // the reason is kept: try again
    expect(await axeViolations()).toEqual([])
    // it described the job as it was: a changed field drops it
    fireEvent.change(within(fill).getByLabelText('GPUs'), { target: { value: '1' } })
    expect(screen.queryByRole('alert')).toBeNull()
  })

  it('keeps a failed check beside the Check button', async () => {
    const fill = await reachSubmit({
      'POST /api/templates/preview': new Reply(409, {
        error: 'The spec would not be valid: memory is not a size',
        fix: 'change the fields',
      }),
    })
    const alert = await within(fill).findByRole('alert')
    expect(alert).toHaveTextContent('That wouldn’t run as it is')
    expect(alert).toHaveTextContent('memory is not a size')
    expect(screen.queryByRole('region', { name: 'What it would cost' })).toBeNull()
  })
})

describe('Data', () => {
  it('shows the room left and each transfer with its check', async () => {
    serve()
    await show('/data')
    const room = await screen.findByRole('region', { name: 'Room on Demo cluster’s storage' })
    expect(room).toHaveTextContent(/free of/)
    expect(within(room).getByRole('table')).toHaveTextContent('data/cohortA')
    const transfers = screen.getByRole('region', { name: 'Transfers' })
    const items = within(transfers).getAllByRole('listitem').filter((li) => li.classList.contains('transfer'))
    const done = items.find((i) => i.textContent?.includes('cohortA'))
    expect(done).toHaveTextContent('Done: rds:/demo/rds/PRJ-demo/cohortA to cluster:/demo/scratch/jdoe/data/cohortA')
    expect(done).toHaveTextContent('All 6 files match by checksums.')
    const started = items.find((i) => i.textContent?.includes('cohortB')) as HTMLElement
    expect(started).toHaveTextContent('Approved: yours to run')
    expect(within(started).getByText(/sftp -r jdoe@rds.example.org/)).toBeInTheDocument()
    expect(within(started).getByRole('button', { name: /^Check the copy transfer/ })).toBeEnabled()
    expect(await axeViolations()).toEqual([])
  })

  it('says which job a queued transfer waits for', async () => {
    const data = fixtures.data()
    const [first] = data.transfers
    data.transfers = [{ ...first, id: 9, state: 'queued', after: 'esm2-finetune', checksum: null, words: null }]
    serve({ 'GET /api/data': data })
    await show('/data')
    const transfers = await screen.findByRole('region', { name: 'Transfers' })
    expect(transfers).toHaveTextContent('Starts when esm2-finetune finishes:')
  })

  it('checks a copy and measures again on request, with the CSRF token', async () => {
    const started = fixtures.data().transfers.find((t) => t.state === 'started')
    const mock = serve({
      [`POST /api/transfers/${started?.id}/check`]: { ...started, state: 'done', checksum: 'match', words: 'all 4 files match by checksums' },
      'POST /api/space': fixtures.data().space[0],
    })
    await show('/data')
    fireEvent.click(await screen.findByRole('button', { name: `Check the copy transfer ${started?.id}` }))
    await waitFor(() => expect(mock.mock.calls.some(([u, i]) => u === `/api/transfers/${started?.id}/check` && i?.method === 'POST')).toBe(true))
    fireEvent.click(screen.getByRole('button', { name: 'Measure now' }))
    await waitFor(() => expect(mock.mock.calls.some(([u, i]) => u === '/api/space?site=demo' && i?.method === 'POST')).toBe(true))
    const post = mock.mock.calls.find(([, i]) => i?.method === 'POST')
    expect((post?.[1]?.headers as Record<string, string>)['x-hpcnav-csrf']).toBe('demo-token')
  })

  it('invites a first transfer', async () => {
    const d = fixtures.data()
    d.transfers = []
    serve({ 'GET /api/data': d })
    await show('/data')
    expect(await screen.findByText('No transfers yet')).toBeInTheDocument()
  })
})

describe('Settings', () => {
  it('turns advice off with the CSRF token, and says so everywhere', async () => {
    let advice = true
    const mock = serve({
      'GET /api/session': () => ({ ...fixtures.session(), advice }),
      'GET /api/settings': () => ({ ...fixtures.settings(), advice }),
      'PUT /api/settings': (init: RequestInit) => {
        advice = (JSON.parse(String(init.body)) as { advice: boolean }).advice
        return { ...fixtures.settings(), advice }
      },
    })
    await show('/settings')
    const box = await screen.findByRole('checkbox', { name: 'Show verdicts and suggestions (advice)' })
    expect(box).toBeChecked()
    fireEvent.click(box)
    expect(await screen.findByText('Advice is off.')).toBeInTheDocument()
    const put = mock.mock.calls.find(([, init]) => init?.method === 'PUT')
    expect(put?.[1]?.body).toBe('{"advice":false}')
    expect((put?.[1]?.headers as Record<string, string>)['x-hpcnav-csrf']).toBe('demo-token')
    expect(await screen.findByText(/Advice is off \(record-only mode\)/)).toBeInTheDocument()
    expect(await axeViolations()).toEqual([])
  })

  it('invites registering an environment', async () => {
    serve()
    await show('/settings')
    expect(await screen.findByText('No environments registered yet')).toBeInTheDocument()
  })

  it('switches the theme', async () => {
    serve()
    await show('/settings')
    fireEvent.click(await screen.findByRole('radio', { name: 'Dark' }))
    expect(document.documentElement.dataset.theme).toBe('dark')
    fireEvent.click(screen.getByRole('radio', { name: 'As my system' }))
    expect(document.documentElement.dataset.theme).toBeUndefined()
  })
})

describe('Navigation', () => {
  it('moves between pages without reloading, and says which page is open', async () => {
    serve()
    await show('/')
    const nav = screen.getByRole('navigation', { name: 'Pages' })
    expect(within(nav).getByRole('link', { name: 'Your work' })).toHaveAttribute('aria-current', 'page')
    fireEvent.click(within(nav).getByRole('link', { name: 'Cluster status' }))
    expect(await screen.findByRole('heading', { level: 1, name: 'Cluster status' })).toBeInTheDocument()
    expect(window.location.pathname).toBe('/status')
    expect(document.activeElement).toBe(screen.getByRole('main'))
  })

  it('explains an unknown page', async () => {
    serve()
    await show('/nowhere')
    expect(screen.getByRole('heading', { level: 1, name: 'There’s no page here' })).toBeInTheDocument()
  })
})
