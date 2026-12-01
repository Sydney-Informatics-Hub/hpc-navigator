// Numbers and times in plain words. Every function takes `now`, so tests can fix the clock.

export function toDate(iso: string | null | undefined): Date | null {
  if (!iso) return null
  const d = new Date(iso)
  return Number.isNaN(d.getTime()) ? null : d
}

/** "just now", "6 min ago", "3 h ago", "2 days ago"; "in 20 min" for the future. */
export function ago(iso: string | null | undefined, now: Date = new Date()): string {
  const d = toDate(iso)
  if (!d) return 'never'
  const s = (now.getTime() - d.getTime()) / 1000
  const future = s < 0
  const span = duration(Math.abs(s))
  if (Math.abs(s) < 45) return 'just now'
  return future ? `in ${span}` : `${span} ago`
}

/** "40 s", "22 min", "3 h", "5 days". */
export function duration(seconds: number): string {
  if (seconds < 90) return `${Math.round(seconds)} s`
  if (seconds < 5400) return `${Math.round(seconds / 60)} min`
  if (seconds < 172800) return `${Math.round(seconds / 3600)} h`
  return `${Math.round(seconds / 86400)} days`
}

const dateTime = new Intl.DateTimeFormat(undefined, {
  day: 'numeric',
  month: 'short',
  year: 'numeric',
  hour: '2-digit',
  minute: '2-digit',
})
const dateOnly = new Intl.DateTimeFormat(undefined, { day: 'numeric', month: 'short', year: 'numeric' })
const timeOnly = new Intl.DateTimeFormat(undefined, { hour: '2-digit', minute: '2-digit' })

/** The date and time in the reader's own time zone, e.g. "21 Oct 2099, 08:00". */
export function when(iso: string | null | undefined): string {
  const d = toDate(iso)
  return d ? dateTime.format(d) : 'unknown'
}

export function day(iso: string | null | undefined): string {
  const d = toDate(iso)
  return d ? dateOnly.format(d) : 'unknown'
}

export function clock(iso: string | null | undefined): string {
  const d = toDate(iso)
  return d ? timeOnly.format(d) : ''
}

/** GPU-hours: "0.03", "2.0", "142". */
export function hours(h: number | null | undefined): string {
  if (h === null || h === undefined) return 'unknown'
  if (h === 0) return '0'
  if (h < 0.1) return h.toFixed(2)
  if (h < 100) return h.toFixed(1)
  return Math.round(h).toString()
}

export function plural(n: number, one: string, many = `${one}s`): string {
  return `${n} ${n === 1 ? one : many}`
}

export function percent(x: number | null | undefined): string {
  return x === null || x === undefined ? 'unknown' : `${Math.round(x)} %`
}

export function gib(bytes: number | null | undefined): string {
  return bytes === null || bytes === undefined ? 'unknown' : `${(bytes / 2 ** 30).toFixed(0)} GiB`
}

/** GPUs: "3", "2.5", "0.1". */
export function gpus(n: number | null | undefined): string {
  if (n === null || n === undefined) return 'unknown'
  return Number.isInteger(n) ? n.toString() : n.toFixed(n < 1 ? 2 : 1).replace(/0$/, '')
}

/** Bytes in decimal gigabytes, as schedulers count memory: "48 GB". */
export function gb(bytes: number | null | undefined): string {
  if (bytes === null || bytes === undefined) return 'unknown'
  const g = bytes / 1e9
  return `${g < 10 ? g.toFixed(1) : Math.round(g)} GB`
}

/** "640 B", "4.2 MB", "1.6 TB" (decimal, as storage is sold). */
export function size(bytes: number | null | undefined): string {
  if (bytes === null || bytes === undefined) return 'unknown'
  const units = ['B', 'KB', 'MB', 'GB', 'TB', 'PB']
  let n = bytes
  let i = 0
  while (n >= 1000 && i < units.length - 1) {
    n /= 1000
    i += 1
  }
  return i === 0 ? `${n} B` : `${n < 10 ? n.toFixed(1) : Math.round(n)} ${units[i]}`
}
