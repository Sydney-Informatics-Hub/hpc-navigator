// How the generated client (generated.ts) talks to `hpcnav serve`. Same origin only; every write
// carries the CSRF token that GET /api/session hands out.

export class ApiProblem extends Error {
  readonly status: number
  readonly fix: string | null

  constructor(status: number, error: string, fix: string | null = null) {
    super(error)
    this.name = 'ApiProblem'
    this.status = status
    this.fix = fix
  }
}

let csrfToken: string | null = null

/** Remember the token from GET /api/session (the session call does this itself). */
export function setCsrfToken(token: string | null): void {
  csrfToken = token
}

export function enc(part: string): string {
  return encodeURIComponent(part)
}

type QueryValue = string | number | boolean | null | undefined

export function withQuery(path: string, query: Record<string, QueryValue> = {}): string {
  const params = new URLSearchParams()
  for (const [key, value] of Object.entries(query)) {
    if (value !== undefined && value !== null) params.set(key, String(value))
  }
  const text = params.toString()
  return text ? `${path}?${text}` : path
}

async function token(): Promise<string> {
  if (csrfToken === null) {
    const r = await fetch('/api/session', { credentials: 'same-origin' })
    const body = (await r.json()) as { csrf_token: string }
    csrfToken = body.csrf_token
  }
  return csrfToken
}

export async function request<T>(method: string, url: string, body?: unknown): Promise<T> {
  const headers: Record<string, string> = { accept: 'application/json' }
  if (method !== 'GET') headers['x-hpcnav-csrf'] = await token()
  if (body !== undefined) headers['content-type'] = 'application/json'
  const r = await fetch(url, {
    method,
    headers,
    credentials: 'same-origin',
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  const data: unknown = await r.json().catch(() => null)
  if (!r.ok) {
    const p = (data ?? {}) as { error?: string; fix?: string | null; detail?: unknown }
    throw new ApiProblem(r.status, p.error ?? `The server answered ${r.status}`, p.fix ?? null)
  }
  if (url.startsWith('/api/session')) {
    setCsrfToken((data as { csrf_token: string }).csrf_token)
  }
  return data as T
}
