import { useEffect, useState } from 'react'

/** The current time, ticking every `ms`, so "6 min ago" stays true while a page is open. */
export function useNow(ms = 30_000): Date {
  const [now, setNow] = useState(() => new Date())
  useEffect(() => {
    const t = setInterval(() => setNow(new Date()), ms)
    return () => clearInterval(t)
  }, [ms])
  return now
}

/** The browser tab's title for this page. */
export function usePageTitle(title: string): void {
  useEffect(() => {
    document.title = `${title} · HPC Navigator`
  }, [title])
}
