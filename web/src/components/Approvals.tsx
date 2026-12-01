// Requests waiting for the researcher's approval (WP2.2): what, why it waits, who asked and why,
// with Approve and Decline. Approving here shows the same system dialog as `hpcnav approve`
// (fingerprint or password) on this machine; the page can't approve by itself.
import { useState } from 'react'
import { approve, decline, type ApprovalRequest } from '../api/generated'
import { ago } from '../lib/format'
import { refreshAll } from '../lib/live'
import { problemOf, type Problem } from '../lib/useApi'
import { Icon } from './Icon'
import { ProblemNote } from './States'

export function WaitingApprovals({ requests, now }: { requests: ApprovalRequest[]; now: Date }) {
  if (requests.length === 0) return null
  return (
    <ol className="approvals" aria-label="Waiting for your approval">
      {requests.map((r) => (
        <WaitingRequest key={r.id} r={r} now={now} />
      ))}
    </ol>
  )
}

function WaitingRequest({ r, now }: { r: ApprovalRequest; now: Date }) {
  const [busy, setBusy] = useState<'approve' | 'decline' | null>(null)
  const [done, setDone] = useState('')
  const [problem, setProblem] = useState<Problem | null>(null)

  async function decide(how: 'approve' | 'decline') {
    setBusy(how)
    setProblem(null)
    try {
      const result =
        how === 'approve'
          ? await approve(String(r.id), { gpus: r.gpus, gpu_hours: r.gpu_hours })
          : await decline(String(r.id))
      setDone(result.summary)
      refreshAll()
    } catch (err) {
      setProblem(problemOf(err))
    } finally {
      setBusy(null)
    }
  }

  const who = r.agent ? `${r.agent} asked` : 'Asked from a terminal'
  return (
    <li className="approval">
      <Icon tone="warn" />
      <div>
        <p className="attention-title">
          Waiting for your approval: <span>{r.summary}</span>
        </p>
        <p className="muted">
          {who} {ago(r.created_at, now)}
          {r.reason ? <>: “{r.reason}”</> : null}. It expires {ago(r.expires_at, now)}.
        </p>
        {r.why.length ? (
          <>
            <p className="why-lead">It waits for you because:</p>
            <ul className="why">
              {r.why.map((w) => (
                <li key={w}>{w}</li>
              ))}
            </ul>
          </>
        ) : null}
        {done ? (
          <p role="status" className="said">
            {done}.
          </p>
        ) : (
          <div className="actions-row">
            <button
              type="button"
              className="button button-primary"
              disabled={busy !== null}
              aria-describedby={`approve-d-${r.id}`}
              onClick={() => void decide('approve')}
            >
              Approve{' '}<span className="visually-hidden">request {r.id}</span>
            </button>
            <button type="button" className="button" disabled={busy !== null} onClick={() => void decide('decline')}>
              Decline{' '}<span className="visually-hidden">request {r.id}</span>
            </button>
            <span id={`approve-d-${r.id}`} className="muted" role={busy === 'approve' ? 'status' : undefined}>
              {busy === 'approve'
                ? 'Answer the dialog on this computer: your fingerprint or password.'
                : 'Approving asks for your fingerprint or password.'}
            </span>
          </div>
        )}
        {problem ? <ProblemNote problem={problem} title="That didn’t work" /> : null}
      </div>
    </li>
  )
}
