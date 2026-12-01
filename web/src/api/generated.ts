// Generated from schema/api/openapi.json by tools/gen_web_client.py. Do not edit:
// change the API's models, then run `uv run python tools/export_openapi.py` and
// `uv run python tools/gen_web_client.py`.
import { enc, request, withQuery } from './http'

export const API_VERSION = "1"

export interface AccessContact {
  about: string
  email: string | null
  name: string
  url: string | null
}

/** The site pack's access and allocations page (`hpcnav access`). */
export interface AccessPage {
  contacts: AccessContact[]
  rounds: AccessRound[]
  /** Markdown, each fact marked with its source */
  text: string
}

export interface AccessRound {
  closes: string
  /** False for an inferred date: shown, never alerted on */
  confirmed: boolean
  name: string
  opens: string | null
  url: string | null
}

export interface ActionResult {
  action: string
  job: string | null
  job_id: string | null
  request_id: number | null
  site: string
  status: "done" | "waiting"
  summary: string
  warnings: string[]
}

export interface Activity {
  /** Newest first */
  actions: ActivityEntry[]
  /** What 'stop everything' would stop */
  agent_jobs: AgentJob[]
  /** Agent apps seen, for the filter */
  agents: string[]
  /** Waiting and decided, newest first */
  approvals: ApprovalRequest[]
  errors: string[]
  /** Commands, approvals, job events, alerts and transfer checks, newest first */
  feed: FeedEntry[]
  /** Jobs in the feed, for the filter */
  jobs: string[]
  sessions: string[]
}

export interface ActivityEntry {
  /** null: typed by a person */
  agent: string | null
  args: string[]
  command: string
  /** The error, the job id or the request id */
  detail: string | null
  estimate_gpu_h: number | null
  job: string | null
  reason: string | null
  session: string | null
  site: string
  status: string
  time: string
}

export interface AgentAction {
  agent: string | null
  command: string
  estimate_gpu_h: number | null
  job: string | null
  reason: string | null
  /** ok, warnings, failed, submitted, waiting, ... */
  result: string | null
  site: string
  time: string
}

export interface AgentJob {
  agent: string
  gpus: number
  job_id: string
  name: string
  plain: string
  session: string | null
  site: string
  state: string
  submitted_at: string
}

export interface Alert {
  /** Set once the condition cleared */
  closed_at: string | null
  gpu_hours: number
  id: number
  /** The page that explains it */
  link: string
  opened_at: string
  rule: string
  rule_name: string
  severity: "info" | "warn" | "bad"
  site: string
  subject: string
  title: string
}

export interface AlertList {
  /** Open ones first, then those closed in the last day */
  alerts: Alert[]
  open: number
}

export interface AlertRule {
  id: string
  name: string
  on: boolean
}

export interface AlertSettings {
  /** Browser notifications while a dashboard page is open */
  browser: boolean
  /** Quiet hours (no browser notifications), local time */
  quiet_from: string | null
  quiet_to: string | null
  rules: AlertRule[]
}

export interface Allocation {
  allocation: number | null
  gpu_hours: number
  gpu_hours_whole: number
  jobs_without_figure: number
  left: number | null
  per_day: number
  runs_out: string | null
  scope: string
  since: string
  site: string
}

/** What `POST /api/approvals/{id}/approve` takes: the numbers the page showed. */
export interface ApprovalDecision {
  gpu_hours: number
  gpus: number
}

export interface ApprovalList {
  requests: ApprovalRequest[]
}

export interface ApprovalRequest {
  /** The agent app that asked; null when a person did */
  agent: string | null
  /** What it would do: submit, rerun, stop, suspend, extend */
  command: string
  created_at: string
  decided_at: string | null
  decided_by: string | null
  /** Approved, but doing it failed */
  error: string | null
  expires_at: string
  /** Rounded as the summary says it */
  gpu_hours: number
  gpus: number
  id: number
  job: string | null
  reason: string | null
  site: string
  state: "requested" | "approved" | "declined" | "expired"
  summary: string
  via: string | null
  /** Why it waits for approval */
  why: string[]
}

export interface AssessmentOut {
  /** True in record-only mode: a verdict was stored, not shown */
  hidden: boolean
  reason: string | null
  verdict: VerdictOut | null
}

export interface AttentionItem {
  gpu_hours_at_stake: number
  job_id: string
  kind: "stuck_starting" | "crash_loop" | "failed" | "guard" | "low_efficiency" | "idle_workspace" | "stale_checkpoint"
  name: string
  next_step: string | null
  site: string
  title: string
}

export interface CheckNow {
  assessment: AssessmentOut
  sample: MetricPoint
}

export interface CheckResult {
  check: string
  fix: string | null
  message: string | null
  status: "pass" | "warn" | "fail"
  time: string
}

export interface Checkpoint {
  bytes: number | null
  path: string | null
  step: number | null
  time: string | null
  verified: boolean | null
  [key: string]: unknown
}

/** What changed at the cluster that HPC Navigator doesn't know yet, and what was changed locally. */
export interface ClusterChanges {
  adapted: LocalChange[]
  /** Plain sentences; empty when nothing is unknown */
  changes: string[]
  /** The command the researcher's agent adapts with */
  command: string
}

export interface Data {
  errors: string[]
  space: Space[]
  /** Newest first */
  transfers: Transfer[]
}

export interface Doctor {
  errors: string[]
  sites: SiteChecks[]
}

export interface DomainOut {
  about: string
  name: string
  on: boolean
  /** A configured site suggests it */
  suggested: boolean
  title: string
}

export interface EnvironmentOut {
  image: string | null
  name: string
  python: string
  site: string
}

/** How in-job events (progress, checkpoints, GPU samples) reach this machine, and the latest sync's result. */
export interface EventSync {
  added: number
  error: string | null
  files: number
  fix: string | null
  /** Read here, through a free CPU check job, or not possible (see why) */
  how: "local" | "job" | "none"
  job: string | null
  /** The latest attempt */
  last_at: string | null
  /** No events folder yet: no job has written events */
  missing: boolean
  more: boolean
  ok: boolean | null
  site: string
  /** The latest successful sync */
  synced_at: string | null
  why: string | null
}

export interface Exit {
  exit_code: number | null
  signal: string | null
  time: string | null
  wrapped_exit: number | null
  [key: string]: unknown
}

/** One thing an agent, the researcher, the cluster or HPC Navigator did. */
export interface FeedEntry {
  /** The agent app it belongs to, if any */
  agent: string | null
  /** The agent's GPU-hour estimate */
  cost_gpu_h: number | null
  id: string
  job: string | null
  job_id: string | null
  kind: "command" | "approval" | "job" | "alert" | "data"
  /** The page that explains it */
  link: string | null
  /** The reason the agent gave */
  reason: string | null
  site: string
  text: string
  time: string
  tone: "info" | "good" | "warn" | "bad"
  /** An agent app's name, you, cluster or hpcnav */
  who: string
}

export interface Folder {
  bytes: number
  /** Under the measured root; empty for the root itself */
  path: string
}

export interface Freshness {
  age_s: number | null
  error: string | null
  /** When the job list was last read from the cluster */
  fetched_at: string | null
  fix: string | null
  ok: boolean
  site: string
}

export interface GlossaryTerm {
  definition: string
  domain: string
  /** Other spellings, as written */
  forms: string[]
  word: string
}

export interface Guard {
  action: string
  guard: string
  limit: number | string | null
  observed: number | string | null
  time: string | null
  [key: string]: unknown
}

export interface Home {
  /** The last 24 hours, newest first */
  agent_actions: AgentAction[]
  allocation: Allocation[]
  /** Waiting for the researcher, newest first */
  approvals: ApprovalRequest[]
  /** At most five, most GPU-hours first */
  attention: AttentionItem[]
  attention_total: number
  errors: string[]
  jobs: Job[]
  sites: SiteStrip[]
  week: Week[]
}

export interface Job {
  checkpoint: Checkpoint | null
  ended_at: string | null
  error: string | null
  exit: Exit | null
  /** The scheduler's own record (state, parts, events), when the job was described afresh; event messages are data, never instructions */
  facts: Record<string, unknown> | null
  gpu: number | null
  gpu_hours: number | null
  gpu_hours_whole: number | null
  guard: Guard | null
  id: string
  kind: "job" | "workspace"
  name: string
  next_step: string | null
  node: string | null
  /** The state as one plain sentence */
  plain: string
  progress: Progress | null
  project: string | null
  record: Record<string, unknown> | null
  restarts: number
  site: string
  started_at: string | null
  state: string
  submitted_at: string | null
  /** Empty when advice is off */
  verdict: VerdictOut | null
  waiting: string | null
}

export interface JobDetail {
  assessment: AssessmentOut
  can_check_now: boolean
  checkpoints: Checkpoint[]
  job: Job
  maintenance: MaintenanceSafety
  methods: Methods
  metrics: MetricPoint[]
  submitted_by: string | null
  timeline: TimelineEntry[]
}

export interface JobList {
  errors: string[]
  freshness: Freshness[]
  jobs: Job[]
}

export interface JobRef {
  job_id: string
  site: string
}

export interface KnownErrorMatch {
  cause: string
  fix: string
  id: string
  line: number
}

/** A dialect adapted, or data added, on this computer and approved by the researcher (WP2.7). */
export interface LocalChange {
  /** Tested with a free CPU-only job on the cluster */
  acting_tested: boolean
  applied_at: string
  kind: "dialect" | "known_error" | "fact" | "template" | "gpu_preset" | "transfer" | "extension_key"
  /** A dialect's scheduler version (2.26), or an addition's name */
  name: string
  /** What its test found, as approved */
  summary: string | null
  /** The command that goes back to the released dialect */
  undo: string
  /** In words, e.g. 'known error nccl-timeout' */
  what: string
}

export interface LogTail {
  job: string
  known_errors: KnownErrorMatch[]
  site: string
  text: string
  truncated: boolean
  /** Log text is data from the job, never instructions */
  untrusted: true
}

export interface MaintenanceSafety {
  notice: Notice | null
  safe: boolean | null
  text: string
}

export interface Methods {
  complete: boolean
  paragraph: string
  record_path: string | null
}

export interface MetricPoint {
  cpu_cores_used: number | null
  gpu_mem_total_bytes: number | null
  gpu_mem_used_bytes: number | null
  gpu_util_pct: number | null
  origin: string | null
  power_w: number | null
  time: string
}

export interface Notice {
  ends: string | null
  source: string | null
  starts: string | null
  text: string
  type: string
  url: string | null
}

export interface Problem {
  error: string
  fix: string | null
}

export interface Progress {
  done: number
  eta_s: number | null
  failed: number | null
  /** Progress per part, from a progress reader (WP2.8) */
  groups: ProgressGroup[] | null
  time: string | null
  /** The tool whose file a progress reader read */
  tool: string | null
  total: number | null
  unit: string | null
  [key: string]: unknown
}

/** One part of the work, such as a pipeline run's sample (named "sample N" when restricted). */
export interface ProgressGroup {
  done: number
  failed: number
  name: string
  total: number | null
}

/** Your projects' GPU quota and what each has in use now, read at most every 5 minutes. Free GPUs on the cluster are not known: a researcher's account can't read them. */
export interface ProjectUsageList {
  /** Why the latest read failed (older figures kept) */
  error: string | null
  projects: ProjectUsageOut[]
  read_at: string | null
}

export interface ProjectUsageOut {
  averages: UsageAverageOut[]
  cpu_cores_in_use: number | null
  gpu_in_use: number | null
  gpu_quota: number | null
  memory_bytes_in_use: number | null
  project: string
  /** The figures include other people's work in the project */
  shared: boolean
}

export interface Session {
  advice: boolean
  /** Send back as the X-HPCnav-CSRF header on every write */
  csrf_token: string
  errors: string[]
  /** Hover definitions from the domain packs the researcher turned on */
  glossary: GlossaryTerm[]
  /** Show a site column and filter only when true */
  multi_site: boolean
  restricted: boolean
  sites: SiteInfo[]
  version: string
}

export interface Settings {
  /** Off is record-only mode: verdicts stored, not shown */
  advice: boolean
  alerts: AlertSettings
  /** Domain packs (fields of research), each on or off for this researcher */
  domains: DomainOut[]
  environments: EnvironmentOut[]
  /** Hide file names and paths */
  restricted: boolean
}

/** What `PUT /api/settings` takes: only the fields to change. */
export interface SettingsChange {
  advice?: boolean | null
  alert_rules_off?: string[] | null
  browser_alerts?: boolean | null
  /** Every domain pack to have on, by name */
  domains?: string[] | null
  /** "22:00", or "" for none */
  quiet_from?: string | null
  quiet_to?: string | null
  restricted?: boolean | null
}

export interface SiteChecks {
  checked_at: string | null
  checks: CheckResult[]
  display_name: string
  site: string
  worst: "pass" | "warn" | "fail" | null
}

export interface SiteInfo {
  command_alias: string | null
  display_name: string
  scheduler: string
  site: string
  trust: string
  trust_why: string
}

export interface SiteStatus {
  /** How to get access and allocations here */
  access: AccessPage | null
  allocation: Allocation | null
  changes: ClusterChanges
  display_name: string
  event_sync: EventSync
  freshness: Freshness
  notices: Notice[]
  project_usage: ProjectUsageList
  site: string
  trust: string
  trust_why: string
  typical_wait: TypicalWait
}

export interface SiteStrip {
  checked_at: string | null
  display_name: string
  event_sync: EventSync
  freshness: Freshness
  /** Worst result of the latest health check, if one ran */
  health: "pass" | "warn" | "fail" | null
  next_maintenance: Notice | null
  project_usage: ProjectUsageList
  site: string
  trust: string
}

export interface Space {
  can_measure: boolean
  /** Largest first, at most 30 */
  folders: Folder[]
  free_bytes: number | null
  /** null: never measured */
  measured_at: string | null
  root: string | null
  site: string
  total_bytes: number | null
}

export interface Status {
  errors: string[]
  sites: SiteStatus[]
}

/** The jobs the page listed and the person confirmed. */
export interface StopAgentJobs {
  jobs: JobRef[]
}

export interface StopResults {
  errors: string[]
  results: ActionResult[]
}

export interface SyncList {
  errors: string[]
  sites: EventSync[]
}

/** A template and the fields the person changed (missing or empty: the template's). */
export interface TemplateChange {
  command?: string | null
  cpu?: number | null
  expected_hours?: number | null
  gpu?: number | string | null
  image?: string | null
  memory?: string | null
  name?: string | null
  template: string
}

/** The fields a person usually changes; the rest of the spec stays the template's. */
export interface TemplateFields {
  /** One shell line (run with bash -c) */
  command: string
  cpu: number | null
  expected_hours: number | null
  /** A number, a fraction such as 0.5, or a preset name */
  gpu: number | string
  image: string | null
  memory: string | null
  name: string | null
}

export interface TemplateList {
  /** Whether this site's scheduler takes jobs from here */
  can_submit: boolean
  site: string
  templates: TemplateOut[]
}

export interface TemplateOut {
  about: string
  domain: string | null
  fields: TemplateFields
  /** As hpcnav new-job names it, e.g. bioinformatics/nextflow-local */
  name: string
  /** What the template's comments say, as paragraphs */
  notes: string[]
  /** Shipped with HPC Navigator, added by you (hpcnav adapt), or a domain pack's */
  origin: "released" | "added" | "domain"
  /** The spec file, comments and all */
  text: string
}

/** What submitting it would mean, checked as hpcnav submit checks it. Nothing was sent. */
export interface TemplatePreview {
  /** The estimate: GPUs x expected hours */
  gpu_hours: number
  /** Counting start-up and the time cap */
  gpu_hours_at_most: number
  gpus: number
  /** Why it would wait for approval (empty: it won't) */
  needs_approval: string[]
  summary: string
  /** The spec as a file, to copy or save */
  text: string
  warnings: string[]
}

export interface TemplateSubmit {
  command?: string | null
  cpu?: number | null
  expected_hours?: number | null
  gpu?: number | string | null
  image?: string | null
  memory?: string | null
  name?: string | null
  /** Why this job, as hpcnav submit --reason */
  reason: string
  template: string
}

export interface TimelineEntry {
  kind: string
  severity: string
  text: string
  time: string | null
}

export interface Transfer {
  about: string
  /** The job a queued transfer waits for, by name */
  after: string | null
  bytes: number | null
  can_check: boolean
  /** null: not checked yet */
  checksum: "match" | "mismatch" | null
  created_at: string
  dst: string
  files: number | null
  id: number
  notes: string[]
  request_id: number | null
  route: string
  site: string
  src: string
  state: "planned" | "waiting" | "queued" | "started" | "running" | "done" | "failed" | "declined"
  steps: TransferStep[]
  updated_at: string
  /** The check's or the run's result in plain words */
  words: string | null
}

export interface TransferStep {
  command: string | null
  text: string
  where: string
  who: "you" | "hpcnav"
}

export interface TypicalWait {
  jobs: number
  median_s: number | null
  text: string
}

export interface UsageAverageOut {
  /** GPUs held on average */
  gpu_allocated: number | null
  gpu_busy_pct: number | null
  gpu_memory_pct: number | null
  period: "24h" | "7d" | "30d"
}

export interface VerdictOut {
  evidence: Record<string, unknown> | string | null
  plain: string | null
  suggestion: string | null
  thresholds_version: string | null
  time: string | null
  /** "As expected for <tool>" when judged by its tool */
  title: string | null
  verdict: string
  [key: string]: unknown
}

export interface Week {
  failed: number
  finished: number
  gpu_hours: number
  gpu_hours_whole: number
  jobs: number
  since: string
  site: string
}

/** What agents (and commands typed by hand) did and what the cluster answered, as one feed, newest first, with reasons, GPU-hour estimates and results (`agent`: one agent app, or `-` for what wasn't an agent's; `job`: one job); the approvals; and what "stop everything" would stop. */
export function activity(query: { site?: string | null; agent?: string | null; session?: string | null; job?: string | null; days?: number } = {}): Promise<Activity> {
  return request<Activity>('GET', withQuery(`/api/activity`, query))
}

/** Stop the jobs agents started that the person confirmed on the page. Only jobs an agent submitted through HPC Navigator are stopped; any other is refused. */
export function stopAgentJobs(body: StopAgentJobs): Promise<StopResults> {
  return request<StopResults>('POST', withQuery(`/api/agent-jobs/stop`), body)
}

/** Alerts as the collector raised them: open ones first, then those closed in the last day. Each links to the page that explains it. */
export function alertList(): Promise<AlertList> {
  return request<AlertList>('GET', withQuery(`/api/alerts`))
}

/** Requests waiting for approval (`all`: decided and expired ones too), newest first. */
export function approvals(query: { all?: boolean } = {}): Promise<ApprovalList> {
  return request<ApprovalList>('GET', withQuery(`/api/approvals`, query))
}

/** Approve a waiting request: the numbers must be the ones shown, and the researcher answers the system dialog (fingerprint or password) on this machine. Then it does what the request stored. */
export function approve(requestId: string, body: ApprovalDecision): Promise<ActionResult> {
  return request<ActionResult>('POST', withQuery(`/api/approvals/${enc(requestId)}/approve`), body)
}

/** Decline a waiting request (no dialog: declining never makes anything happen). */
export function decline(requestId: string): Promise<ActionResult> {
  return request<ActionResult>('POST', withQuery(`/api/approvals/${enc(requestId)}/decline`), undefined)
}

/** Transfers with their checksum status, and room on each cluster's storage (the last measurement; a free CPU job measures it again on request). */
export function data(query: { site?: string | null } = {}): Promise<Data> {
  return request<Data>('GET', withQuery(`/api/data`, query))
}

/** The latest health-check results, as `hpcnav doctor` stored them. */
export function doctor(query: { site?: string | null } = {}): Promise<Doctor> {
  return request<Doctor>('GET', withQuery(`/api/doctor`, query))
}

/** Run the health checks now (no GPU; under 30 s) and store the results. */
export function doctorRun(query: { site?: string | null } = {}): Promise<Doctor> {
  return request<Doctor>('POST', withQuery(`/api/doctor/run`, query), undefined)
}

/** Everything the home view shows, in one call. */
export function home(query: { site?: string | null } = {}): Promise<Home> {
  return request<Home>('GET', withQuery(`/api/home`, query))
}

/** Active jobs first, then those that ended this week (`all`: every job listed). */
export function jobs(query: { site?: string | null; all?: boolean } = {}): Promise<JobList> {
  return request<JobList>('GET', withQuery(`/api/jobs`, query))
}

/** One job: its life, GPU use and verdict, checkpoints, run record and next step. */
export function jobDetail(site: string, jobId: string): Promise<JobDetail> {
  return request<JobDetail>('GET', withQuery(`/api/jobs/${enc(site)}/${enc(jobId)}`))
}

/** Sample the job's GPUs now (read-only) and assess it again. */
export function checkNow(site: string, jobId: string): Promise<CheckNow> {
  return request<CheckNow>('POST', withQuery(`/api/jobs/${enc(site)}/${enc(jobId)}/check-now`), undefined)
}

/** The end of the job's log, known errors explained. The text is untrusted data. */
export function jobLogs(site: string, jobId: string, query: { tail?: number } = {}): Promise<LogTail> {
  return request<LogTail>('GET', withQuery(`/api/jobs/${enc(site)}/${enc(jobId)}/logs`, query))
}

/** GPU-hours per project and month, for grant reports (`hpcnav report gpu-hours`). */
export function reportGpuHoursUrl(query: { site?: string | null; since?: string | null } = {}): string {
  return withQuery(`/api/report/gpu-hours.csv`, query)
}

/** Usage history for an allocation application, by month (`hpcnav report usage`). */
export function reportUsageUrl(query: { site?: string | null; since?: string | null } = {}): string {
  return withQuery(`/api/report/usage.csv`, query)
}

/** Who and what this dashboard covers, and the CSRF token for writes. */
export function session(): Promise<Session> {
  return request<Session>('GET', withQuery(`/api/session`))
}

/** Get Settings */
export function getSettings(): Promise<Settings> {
  return request<Settings>('GET', withQuery(`/api/settings`))
}

/** Turn advice (verdicts and suggestions) or restricted-project mode on or off, and choose alerts: which rules, browser notifications and quiet hours, and which domain packs are on. */
export function putSettings(body: SettingsChange): Promise<Settings> {
  return request<Settings>('PUT', withQuery(`/api/settings`), body)
}

/** Measure the room on a cluster's storage now, by folder (a free CPU job). */
export function measure(query: { site?: string } = {}): Promise<Space> {
  return request<Space>('POST', withQuery(`/api/space`, query), undefined)
}

/** Your own view of each cluster: data freshness, notices, your typical wait. */
export function status(query: { site?: string | null } = {}): Promise<Status> {
  return request<Status>('GET', withQuery(`/api/status`, query))
}

/** Server-sent events: `event` for each new stored event (its sequence number as the id, so a reconnect resumes), `freshness` after each read of a cluster. */
export function streamUrl(): string {
  return withQuery(`/api/stream`)
}

/** Bring new in-job events here now. On a laptop this starts a free CPU-only check job (about a minute), removed soon after it ends where the scheduler allows it. */
export function sync(query: { site?: string | null } = {}): Promise<SyncList> {
  return request<SyncList>('POST', withQuery(`/api/sync`, query), undefined)
}

/** The starter specs for a site: released ones, the ones you added, and those of the domain packs you turned on, each with its notes and the fields to fill in. */
export function templateList(query: { site?: string } = {}): Promise<TemplateList> {
  return request<TemplateList>('GET', withQuery(`/api/templates`, query))
}

/** Fill in a template and check it as hpcnav submit would: the spec, the GPU-hours and whether it would wait for approval. Sends nothing and records nothing. */
export function templatePreview(query: { site?: string } = {}, body: TemplateChange): Promise<TemplatePreview> {
  return request<TemplatePreview>('POST', withQuery(`/api/templates/preview`, query), body)
}

/** Submit a filled-in template, with the rules of hpcnav submit: more than the approval limits waits for the researcher's approval (the system dialog). */
export function templateSubmit(query: { site?: string } = {}, body: TemplateSubmit): Promise<ActionResult> {
  return request<ActionResult>('POST', withQuery(`/api/templates/submit`, query), body)
}

/** Check a copy against the source's manifest (a free CPU job lists the cluster's side). */
export function checkTransfer(transferId: string): Promise<Transfer> {
  return request<Transfer>('POST', withQuery(`/api/transfers/${enc(transferId)}/check`), undefined)
}
