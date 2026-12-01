import { afterEach, describe, expect, it, vi } from 'vitest'
import { checkNow, jobs } from './generated'
import { ApiProblem, setCsrfToken, withQuery } from './http'

function answer(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'content-type': 'application/json' },
  })
}

afterEach(() => {
  vi.unstubAllGlobals()
  setCsrfToken(null)
})

describe('the generated client', () => {
  it('leaves out empty query values', () => {
    expect(withQuery('/api/jobs', { site: null, all: true })).toBe('/api/jobs?all=true')
  })

  it('reads without the CSRF token', async () => {
    const fetchMock = vi.fn().mockResolvedValue(answer(200, { jobs: [], freshness: [], errors: [] }))
    vi.stubGlobal('fetch', fetchMock)
    await jobs({ site: 'apollo' })
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit]
    expect(url).toBe('/api/jobs?site=apollo')
    expect((init.headers as Record<string, string>)['x-hpcnav-csrf']).toBeUndefined()
  })

  it('fetches the token once, then sends it with every write', async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(answer(200, { csrf_token: 't0ken' }))
      .mockResolvedValue(answer(409, { error: 'Only a running job can be checked', fix: null }))
    vi.stubGlobal('fetch', fetchMock)
    await expect(checkNow('apollo', 'job 1')).rejects.toBeInstanceOf(ApiProblem)
    const [url, init] = fetchMock.mock.calls[1] as [string, RequestInit]
    expect(url).toBe('/api/jobs/apollo/job%201/check-now')
    expect((init.headers as Record<string, string>)['x-hpcnav-csrf']).toBe('t0ken')
  })
})
