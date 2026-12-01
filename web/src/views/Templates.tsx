// "Start from a template": pick a starter job (the general ones, those you added and those of
// the domain packs you turned on), fill in the basics, see what it would cost and whether it
// waits for your approval, then copy or save the spec, or submit it. Submitting has the rules of
// `hpcnav submit`: past the approval limits it waits for your approval on Your work.
import { useMemo, useState } from 'react'
import {
  templateList,
  templatePreview,
  templateSubmit,
  type ActionResult,
  type TemplateChange,
  type TemplateOut,
  type TemplatePreview,
} from '../api/generated'
import { CopyButton } from '../components/Copy'
import { Icon, Marked } from '../components/Icon'
import { Link } from '../components/Link'
import { Empty, Loading, ProblemNote } from '../components/States'
import { TermText } from '../components/Term'
import { usePageTitle } from '../lib/hooks'
import { refreshAll } from '../lib/live'
import { jobPath } from '../lib/router'
import { useSession } from '../lib/session'
import { problemOf, useApi, type Problem } from '../lib/useApi'

const ORIGIN_WORDS: Record<TemplateOut['origin'], string> = {
  domain: 'For your field',
  added: 'Added by you',
  released: 'General',
}

export function TemplatesView() {
  usePageTitle('Start from a template')
  const session = useSession()
  const sites = session?.sites ?? []
  const [site, setSite] = useState<string>('')
  const chosen = site || sites[0]?.site || ''
  return (
    <>
      <div className="page-head">
        <h1>Start from a template</h1>
      </div>
      <p className="lead">
        Pick a starting point and fill in the basics. You see what it would cost, and whether it waits for your
        approval, before anything is sent.
      </p>
      {session?.multi_site ? (
        <p className="filter">
          <label>
            Site{' '}
            <select value={chosen} onChange={(e) => setSite(e.target.value)}>
              {sites.map((s) => (
                <option key={s.site} value={s.site}>
                  {s.display_name}
                </option>
              ))}
            </select>
          </label>
        </p>
      ) : null}
      {chosen ? <Templates key={chosen} site={chosen} /> : <Loading what="your sites" />}
    </>
  )
}

function Templates({ site }: { site: string }) {
  const t = useApi(`templates-${site}`, () => templateList({ site }), { live: false })
  const [picked, setPicked] = useState<string | null>(null)
  if (t.problem && !t.data) return <ProblemNote problem={t.problem} onRetry={t.reload} title="The templates couldn’t be loaded" />
  if (!t.data) return <Loading what="the templates" />
  const list = t.data.templates
  const selected = list.find((x) => x.name === picked) ?? null
  const groups = (['domain', 'added', 'released'] as const).filter((o) => list.some((x) => x.origin === o))
  return (
    <>
      <section className="card" aria-labelledby="pick-h">
        <h2 id="pick-h">Templates</h2>
        {list.length === 0 ? (
          <Empty title="No templates" />
        ) : (
          groups.map((o) => (
            <div key={o}>
              <h3>{ORIGIN_WORDS[o]}</h3>
              <ul className="templates">
                {list
                  .filter((x) => x.origin === o)
                  .map((x) => (
                    <li key={x.name} className="template">
                      <div>
                        <p className="attention-title">
                          <code>{x.name}</code>
                        </p>
                        <p>{x.about}</p>
                      </div>
                      <button
                        type="button"
                        className={x.name === picked ? 'button button-primary' : 'button'}
                        aria-pressed={x.name === picked}
                        aria-label={`Use ${x.name}`}
                        onClick={() => setPicked(x.name)}
                      >
                        {x.name === picked ? 'Chosen' : 'Use this'}
                      </button>
                    </li>
                  ))}
              </ul>
            </div>
          ))
        )}
        <p className="muted">
          A domain pack adds your field’s templates: turn one on in <Link to="/settings">Settings</Link>.
        </p>
      </section>
      {selected ? <Fill key={selected.name} site={site} template={selected} canSubmit={t.data.can_submit} /> : null}
    </>
  )
}

interface Fields {
  name: string
  command: string
  image: string
  gpu: string
  cpu: string
  memory: string
  expected_hours: string
}

function fieldsOf(t: TemplateOut): Fields {
  const f = t.fields
  return {
    name: f.name ?? '',
    command: f.command,
    image: f.image ?? '',
    gpu: String(f.gpu),
    cpu: f.cpu === null ? '' : String(f.cpu),
    memory: f.memory ?? '',
    expected_hours: f.expected_hours === null ? '' : String(f.expected_hours),
  }
}

function change(template: string, f: Fields): TemplateChange {
  const num = (v: string) => (v.trim() === '' ? null : Number(v))
  const gpu = f.gpu.trim() === '' ? null : Number.isNaN(Number(f.gpu)) ? f.gpu.trim() : Number(f.gpu)
  return {
    template,
    name: f.name.trim() || null,
    command: f.command,
    image: f.image.trim() || null,
    gpu,
    cpu: num(f.cpu),
    memory: f.memory.trim() || null,
    expected_hours: num(f.expected_hours),
  }
}

function Fill({ site, template, canSubmit }: { site: string; template: TemplateOut; canSubmit: boolean }) {
  const [f, setF] = useState<Fields>(() => fieldsOf(template))
  const body = useMemo(() => change(template.name, f), [template.name, f])
  const key = JSON.stringify(body)
  const [preview, setPreview] = useState<{ key: string; out: TemplatePreview } | null>(null)
  // A failed check shows beside the check button, a failed submit beside the submit button.
  const [checkProblem, setCheckProblem] = useState<Problem | null>(null)
  const [submitProblem, setSubmitProblem] = useState<Problem | null>(null)
  const [busy, setBusy] = useState(false)
  const [reason, setReason] = useState('')
  const [result, setResult] = useState<ActionResult | null>(null)
  const current = preview?.key === key ? preview.out : null

  async function check() {
    setBusy(true)
    setCheckProblem(null)
    setSubmitProblem(null)
    try {
      setPreview({ key, out: await templatePreview({ site }, body) })
    } catch (err) {
      setCheckProblem(problemOf(err))
    } finally {
      setBusy(false)
    }
  }

  async function submit() {
    setBusy(true)
    setSubmitProblem(null)
    try {
      setResult(await templateSubmit({ site }, { ...body, reason }))
      refreshAll()
    } catch (err) {
      setSubmitProblem(problemOf(err))
    } finally {
      setBusy(false)
    }
  }

  const set = (k: keyof Fields) => (e: { target: { value: string } }) => {
    setResult(null)
    setSubmitProblem(null)
    setF({ ...f, [k]: e.target.value })
  }

  return (
    <>
      <section className="card" aria-labelledby="fill-h">
        <h2 id="fill-h">
          Fill in <code>{template.name}</code>
        </h2>
        {template.notes.length ? (
          <ul className="notes">
            {template.notes.map((n) => (
              <li key={n}>
                <TermText text={n} />
              </li>
            ))}
          </ul>
        ) : null}
        <div className="form">
          <label htmlFor="t-name">Job name</label>
          <input id="t-name" value={f.name} onChange={set('name')} aria-describedby="t-name-d" />
          <p id="t-name-d" className="muted">
            HPC Navigator adds the date and a few letters so it is unique. Keep sample names out: names show in
            lists and alerts.
          </p>
          <label htmlFor="t-command">Command</label>
          <textarea id="t-command" rows={Math.min(12, f.command.split('\n').length + 1)} value={f.command} onChange={set('command')} />
          <label htmlFor="t-image">Container image</label>
          <input id="t-image" value={f.image} onChange={set('image')} />
          <label htmlFor="t-gpu">GPUs</label>
          <input id="t-gpu" value={f.gpu} onChange={set('gpu')} aria-describedby="t-gpu-d" inputMode="decimal" />
          <p id="t-gpu-d" className="muted">
            0 for CPU only; a fraction such as 0.5 where the site allows it.
          </p>
          <label htmlFor="t-cpu">CPU cores</label>
          <input id="t-cpu" value={f.cpu} onChange={set('cpu')} inputMode="decimal" />
          <label htmlFor="t-memory">Memory</label>
          <input id="t-memory" value={f.memory} onChange={set('memory')} aria-describedby="t-memory-d" />
          <p id="t-memory-d" className="muted">
            Such as 16G or 64Gi.
          </p>
          <label htmlFor="t-hours">Expected hours</label>
          <input id="t-hours" value={f.expected_hours} onChange={set('expected_hours')} aria-describedby="t-hours-d" inputMode="decimal" />
          <p id="t-hours-d" className="muted">
            The GPU-hour estimate and the time cap (1.5 times this) come from it.
          </p>
        </div>
        <p className="actions-row">
          <button type="button" className="button" onClick={() => void check()} disabled={busy}>
            {busy && !current ? 'Checking…' : 'Check it and show the cost'}
          </button>
        </p>
        {checkProblem ? <ProblemNote problem={checkProblem} title="That wouldn’t run as it is" /> : null}
      </section>
      {preview && !current ? (
        <p className="note note-warn" role="status">
          <Icon tone="warn" />
          <span>You changed a field: check it again to see the cost before submitting.</span>
        </p>
      ) : null}
      {current ? (
        <Cost
          out={current}
          template={template}
          name={f.name}
          canSubmit={canSubmit}
          reason={reason}
          setReason={setReason}
          busy={busy}
          submit={() => void submit()}
          problem={submitProblem}
          result={result}
          site={site}
        />
      ) : null}
    </>
  )
}

function Cost({
  out,
  template,
  name,
  canSubmit,
  reason,
  setReason,
  busy,
  submit,
  problem,
  result,
  site,
}: {
  out: TemplatePreview
  template: TemplateOut
  name: string
  canSubmit: boolean
  reason: string
  setReason: (r: string) => void
  busy: boolean
  submit: () => void
  problem: Problem | null
  result: ActionResult | null
  site: string
}) {
  const waits = out.needs_approval.length > 0
  const file = `${name || template.name.split('/').pop()}.yaml`
  const href = `data:application/yaml;charset=utf-8,${encodeURIComponent(out.text)}`

  return (
    <section className="card" aria-labelledby="cost-h">
      <h2 id="cost-h">What it would cost</h2>
      <p>
        <TermText text={`${out.summary}.`} />
      </p>
      <p>
        {waits ? (
          <Marked tone="warn">It would wait for your approval: {out.needs_approval.join('; ')}.</Marked>
        ) : (
          <Marked tone="good">Within your approval limits: it would start without asking.</Marked>
        )}
      </p>
      {out.warnings.map((w) => (
        <p key={w} className="note note-warn">
          <Icon tone="warn" />
          <span>{w}</span>
        </p>
      ))}
      <details>
        <summary>The job spec, to copy or save</summary>
        <pre className="log" tabIndex={0}>
          {out.text}
        </pre>
        <p className="actions-row">
          <CopyButton text={out.text} label="Copy the spec" />
          <a className="button" href={href} download={file}>
            Save as {file}
          </a>
        </p>
        <p className="muted">
          From a terminal: <code>hpcnav submit {file} --reason "…"</code>
        </p>
      </details>
      {canSubmit ? (
        <div className="submit">
          <h3>Submit it</h3>
          <label htmlFor="t-reason">Why this job</label>
          <input id="t-reason" value={reason} onChange={(e) => setReason(e.target.value)} aria-describedby="t-reason-d" />
          <p id="t-reason-d" className="muted">
            Kept with the job in the activity record, as every action’s reason is.
          </p>
          <p className="actions-row">
            <button type="button" className="button button-primary" disabled={busy || !reason.trim()} onClick={submit}>
              {waits ? 'Ask for approval to submit' : 'Submit'}
            </button>
          </p>
          {problem ? <ProblemNote problem={problem} title="It wasn’t submitted" /> : null}
        </div>
      ) : (
        <p className="muted">This site doesn’t take jobs from here: copy or save the spec instead.</p>
      )}
      {result ? <Submitted result={result} site={site} /> : null}
    </section>
  )
}

function Submitted({ result, site }: { result: ActionResult; site: string }) {
  if (result.status === 'waiting') {
    return (
      <p className="note note-warn" role="status">
        <Icon tone="warn" />
        <span>
          Waiting for your approval (request {result.request_id}): approve or decline it on{' '}
          <Link to="/">Your work</Link>.
        </span>
      </p>
    )
  }
  return (
    <p className="note" role="status">
      <Icon tone="good" />
      <span>
        {result.summary}{' '}
        {result.job_id ? <Link to={jobPath(site, result.job_id)}>Follow the job</Link> : null}
      </span>
    </p>
  )
}
