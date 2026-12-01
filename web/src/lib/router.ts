// A few routes, no router library: the server sends index.html for every page path.
import { useSyncExternalStore } from 'react'

export type Route =
  | { view: 'home' }
  | { view: 'job'; site: string; jobId: string }
  | { view: 'status' }
  | { view: 'settings' }
  | { view: 'activity' }
  | { view: 'alerts' }
  | { view: 'data' }
  | { view: 'templates' }
  | { view: 'missing'; path: string }

export function parseRoute(path: string): Route {
  const clean = path.replace(/\/+$/, '') || '/'
  if (clean === '/') return { view: 'home' }
  if (clean === '/status') return { view: 'status' }
  if (clean === '/settings') return { view: 'settings' }
  if (clean === '/activity') return { view: 'activity' }
  if (clean === '/alerts') return { view: 'alerts' }
  if (clean === '/data') return { view: 'data' }
  if (clean === '/templates') return { view: 'templates' }
  const job = /^\/jobs\/([^/]+)\/([^/]+)$/.exec(clean)
  if (job) return { view: 'job', site: decodeURIComponent(job[1]), jobId: decodeURIComponent(job[2]) }
  return { view: 'missing', path }
}

export function jobPath(site: string, jobId: string): string {
  return `/jobs/${encodeURIComponent(site)}/${encodeURIComponent(jobId)}`
}

const listeners = new Set<() => void>()

function subscribe(listener: () => void): () => void {
  listeners.add(listener)
  window.addEventListener('popstate', listener)
  return () => {
    listeners.delete(listener)
    window.removeEventListener('popstate', listener)
  }
}

export function navigate(to: string): void {
  if (to === window.location.pathname + window.location.search) return
  window.history.pushState(null, '', to)
  window.scrollTo?.(0, 0)
  for (const l of listeners) l()
}

export function usePath(): string {
  return useSyncExternalStore(subscribe, () => window.location.pathname)
}
