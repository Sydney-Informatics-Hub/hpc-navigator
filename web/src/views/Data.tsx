// "Data" (WP2.3): transfers and whether each copy checked out, and the room left on each
// cluster's storage. Transfers are planned and started from the command line or by an agent
// (`hpcnav move`); starting one waits for your approval, shown on Your work.
import { useState } from 'react'
import { checkTransfer, data, measure, type Space, type Transfer } from '../api/generated'
import { Icon } from '../components/Icon'
import { Empty, Loading, ProblemNote } from '../components/States'
import { ago, plural, size } from '../lib/format'
import { useNow, usePageTitle } from '../lib/hooks'
import { refreshAll } from '../lib/live'
import { useSession } from '../lib/session'
import type { Tone } from '../lib/tones'
import { problemOf, useApi, type Problem } from '../lib/useApi'

export function DataView() {
  usePageTitle('Data')
  const d = useApi('data', () => data())
  const now = useNow()
  return (
    <>
      <div className="page-head">
        <h1>Data</h1>
      </div>
      {d.problem && !d.data ? <ProblemNote problem={d.problem} onRetry={d.reload} title="The data view couldn’t be loaded" /> : null}
      {!d.data && !d.problem ? <Loading what="your data" /> : null}
      {d.data?.errors.map((e) => (
        <p key={e} className="note note-warn">
          <Icon tone="warn" />
          <span>{e}</span>
        </p>
      ))}
      {d.data ? (
        <>
          {d.data.space.map((s) => (
            <Room key={s.site} space={s} now={now} />
          ))}
          <Transfers transfers={d.data.transfers} now={now} />
        </>
      ) : null}
    </>
  )
}

function Room({ space, now }: { space: Space; now: Date }) {
  const session = useSession()
  const name = session?.sites.find((x) => x.site === space.site)?.display_name ?? space.site
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState<Problem | null>(null)
  const id = `room-${space.site}`
  const used = space.total_bytes !== null && space.free_bytes !== null ? space.total_bytes - space.free_bytes : null

  async function again() {
    setBusy(true)
    setProblem(null)
    try {
      await measure({ site: space.site })
      refreshAll()
    } catch (err) {
      setProblem(problemOf(err))
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="card" aria-labelledby={id}>
      <h2 id={id}>Room on {name}’s storage</h2>
      {space.measured_at === null ? (
        <p className="muted">Not measured yet.</p>
      ) : (
        <>
          <p>
            <strong>{size(space.free_bytes)} free</strong> of {size(space.total_bytes)}
            <span className="muted"> (shared by everyone in the project; measured {ago(space.measured_at, now)})</span>
          </p>
          {used !== null && space.total_bytes ? (
            <meter min={0} max={space.total_bytes} value={used} aria-label="Storage used" className="usage-meter" />
          ) : null}
          {space.folders.length ? (
            <div className="table-wrap" tabIndex={0} role="region" aria-label={`Your folders on ${name}`}>
              <table>
                <caption>Your folders, largest first</caption>
                <thead>
                  <tr>
                    <th scope="col">Folder</th>
                    <th scope="col" className="num">
                      Size
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {space.folders.slice(0, 15).map((f) => (
                    <tr key={f.path}>
                      <th scope="row">
                        <code className="wrap">{f.path || `${space.root ?? ''} (all of it)`}</code>
                      </th>
                      <td className="num">{size(f.bytes)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : null}
        </>
      )}
      {space.can_measure ? (
        <div className="actions-row">
          <button type="button" className="button" disabled={busy} onClick={() => void again()}>
            {busy ? 'Measuring…' : 'Measure now'}
          </button>
          <span className="muted">A free CPU job; it takes a minute or two.</span>
        </div>
      ) : (
        <p className="muted">To measure it, fill in your folder (storage.workdir) in the site config.</p>
      )}
      {problem ? <ProblemNote problem={problem} title="It couldn’t be measured" /> : null}
    </section>
  )
}

const STATE_WORDS: Record<Transfer['state'], [string, Tone]> = {
  planned: ['Planned, not started', 'info'],
  waiting: ['Waiting for your approval', 'warn'],
  queued: ['Approved, waiting for its job', 'info'],
  started: ['Approved: yours to run', 'warn'],
  running: ['Running', 'info'],
  done: ['Done', 'good'],
  failed: ['Failed its check', 'bad'],
  declined: ['Declined', 'info'],
}

function Transfers({ transfers, now }: { transfers: Transfer[]; now: Date }) {
  return (
    <section className="card" aria-labelledby="transfers-h">
      <h2 id="transfers-h">Transfers</h2>
      {transfers.length === 0 ? (
        <Empty title="No transfers yet">
          <p>
            Plan one with <code>hpcnav move plan SRC DST</code>, such as{' '}
            <code>hpcnav move plan rds:/rds/PRJ-…/data cluster:data</code>. Planning sends nothing; starting asks for
            your approval.
          </p>
        </Empty>
      ) : (
        <ol className="transfers">
          {transfers.map((t) => (
            <TransferItem key={t.id} t={t} now={now} />
          ))}
        </ol>
      )}
    </section>
  )
}

function TransferItem({ t, now }: { t: Transfer; now: Date }) {
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState<Problem | null>(null)
  const [stateWords, tone] = STATE_WORDS[t.state]
  const words = t.state === 'queued' && t.after ? `Starts when ${t.after} finishes` : stateWords
  const shown = t.checksum === 'mismatch' ? (['Failed its check', 'bad'] as const) : ([words, tone] as const)

  async function check() {
    setBusy(true)
    setProblem(null)
    try {
      await checkTransfer(String(t.id))
      refreshAll()
    } catch (err) {
      setProblem(problemOf(err))
    } finally {
      setBusy(false)
    }
  }

  return (
    <li className="transfer">
      <Icon tone={shown[1]} />
      <div>
        <p className="attention-title">
          {shown[0]}: <code className="wrap">{t.src}</code> to <code className="wrap">{t.dst}</code>
        </p>
        <p className="muted">
          Transfer {t.id} by {t.route}
          {t.files !== null ? `, ${plural(t.files, 'file')}, ${size(t.bytes)}` : ''}; changed {ago(t.updated_at, now)}.
          {t.words ? ` ${t.words[0].toUpperCase()}${t.words.slice(1)}.` : ''}
        </p>
        {t.state === 'started' || t.state === 'planned' ? (
          <details open={t.state === 'started'}>
            <summary>The steps</summary>
            <ol className="steps">
              {t.steps.map((s, i) => (
                <li key={i}>
                  {s.who === 'you' ? 'You' : 'HPC Navigator'}, in {s.where}: {s.text}
                  {s.command ? (
                    <pre className="wrap">
                      <code>{s.command}</code>
                    </pre>
                  ) : null}
                </li>
              ))}
            </ol>
          </details>
        ) : null}
        {t.notes.length ? (
          <ul className="why">
            {t.notes.map((n) => (
              <li key={n}>{n}</li>
            ))}
          </ul>
        ) : null}
        {t.can_check && t.route !== 'in_pod_download' ? (
          <div className="actions-row">
            <button type="button" className="button" disabled={busy} onClick={() => void check()}>
              {busy ? 'Checking…' : t.state === 'started' ? 'Check the copy' : 'Check again'}
              {' '}
              <span className="visually-hidden">transfer {t.id}</span>
            </button>
            <span className="muted">Compares it with the source’s list of files and checksums.</span>
          </div>
        ) : null}
        {problem ? <ProblemNote problem={problem} title="The check didn’t work" /> : null}
      </div>
    </li>
  )
}
