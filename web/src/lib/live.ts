// Live updates: one EventSource on /api/stream. Each new stored event, or each fresh read of a
// cluster, bumps a counter that the views watch to load their data again, quietly.
import { useSyncExternalStore } from 'react'
import { streamUrl } from '../api/generated'
import { navigate } from './router'

export type Connection = 'connecting' | 'live' | 'down'

interface LiveState {
  version: number
  connection: Connection
}

let state: LiveState = { version: 0, connection: 'connecting' }
const listeners = new Set<() => void>()
let source: EventSource | null = null
let pending: ReturnType<typeof setTimeout> | null = null

const SETTLE_MS = 1000 // a sync brings many events at once: load once after they settle

function set(next: Partial<LiveState>): void {
  state = { ...state, ...next }
  for (const l of listeners) l()
}

function bump(): void {
  if (pending !== null) return
  pending = setTimeout(() => {
    pending = null
    set({ version: state.version + 1 })
  }, SETTLE_MS)
}

/** Open the stream once (the browser reconnects by itself, resuming from the last event). */
export function startLive(): void {
  if (source !== null || typeof EventSource === 'undefined') return
  source = new EventSource(streamUrl())
  source.onopen = () => set({ connection: 'live' })
  source.onerror = () => set({ connection: source?.readyState === EventSource.CLOSED ? 'down' : 'connecting' })
  source.addEventListener('event', (e: MessageEvent<string>) => {
    bump()
    notify(e.data)
  })
  source.addEventListener('freshness', bump)
}

interface SentAlert {
  kind?: string
  payload?: { channel?: string; title?: string; link?: string; alert_id?: number }
}

/** A new alert the server offered to the browser (on, and not in quiet hours: it decides). */
export function notify(data: string): void {
  if (typeof Notification === 'undefined' || Notification.permission !== 'granted') return
  let e: SentAlert
  try {
    e = JSON.parse(data) as SentAlert
  } catch {
    return
  }
  const p = e.payload
  if (e.kind !== 'alert.sent' || p?.channel !== 'browser' || !p.title) return
  const n = new Notification('HPC Navigator', { body: p.title, tag: `hpcnav-alert-${p.alert_id ?? p.title}` })
  const link = p.link
  n.onclick = () => {
    window.focus()
    if (link) navigate(link)
  }
}

/** Ask every view to load again now (after a change made on this page). */
export function refreshAll(): void {
  set({ version: state.version + 1 })
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener)
  return () => listeners.delete(listener)
}

export function useLive(): LiveState {
  return useSyncExternalStore(subscribe, () => state)
}
