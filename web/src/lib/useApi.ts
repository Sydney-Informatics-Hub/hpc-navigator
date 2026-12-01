import { useEffect, useState } from 'react'
import { ApiProblem } from '../api/http'
import { useLive } from './live'

export interface Problem {
  error: string
  fix: string | null
}

/** What went wrong, in words a researcher can act on; never a raw exception. */
export function problemOf(err: unknown): Problem {
  if (err instanceof ApiProblem) return { error: err.message, fix: err.fix }
  if (err instanceof TypeError) {
    return {
      error: 'The dashboard isn’t answering',
      fix: 'Start it again with hpcnav serve in a terminal, then reload this page',
    }
  }
  return { error: 'Something unexpected went wrong', fix: 'Reload the page; if it keeps happening, run hpcnav doctor' }
}

export interface Loaded<T> {
  data: T | null
  problem: Problem | null
  loading: boolean
  reload: () => void
}

interface Result<T> {
  key: string
  data: T | null
  problem: Problem | null
}

/**
 * Load `key` with `load`, again whenever live updates arrive (`live`), keeping what is shown
 * while the new answer comes. A failed reload keeps the old data and reports the problem.
 */
export function useApi<T>(key: string, load: () => Promise<T>, { live = true } = {}): Loaded<T> {
  const { version } = useLive()
  const [nonce, setNonce] = useState(0)
  const [result, setResult] = useState<Result<T>>({ key: '', data: null, problem: null })
  const [settled, setSettled] = useState('')
  const round = `${key}#${live ? version : 0}#${nonce}`

  useEffect(() => {
    let current = true
    load().then(
      (data) => {
        if (!current) return
        setResult({ key, data, problem: null })
        setSettled(round)
      },
      (err: unknown) => {
        if (!current) return
        setResult((prev) => ({
          key,
          data: prev.key === key ? prev.data : null,
          problem: problemOf(err),
        }))
        setSettled(round)
      },
    )
    return () => {
      current = false
    }
    // `load` is a new function on each render; `round` says when to load again
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [round])

  const mine = result.key === key
  return {
    data: mine ? result.data : null,
    problem: mine ? result.problem : null,
    loading: settled !== round,
    reload: () => setNonce((n) => n + 1),
  }
}
