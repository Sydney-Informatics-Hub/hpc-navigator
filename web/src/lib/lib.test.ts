import { describe, expect, it, vi } from 'vitest'
import { ago, duration, gb, gpus, hours, size } from './format'
import { findTerms, setDomainTerms } from './glossary'
import { progressWords } from './jobs'
import { verdictLabel } from './tones'
import { notify } from './live'
import { parseRoute } from './router'

describe('routes', () => {
  it('reads site-qualified job pages', () => {
    expect(parseRoute('/')).toEqual({ view: 'home' })
    expect(parseRoute('/status/')).toEqual({ view: 'status' })
    expect(parseRoute('/activity')).toEqual({ view: 'activity' })
    expect(parseRoute('/alerts')).toEqual({ view: 'alerts' })
    expect(parseRoute('/data')).toEqual({ view: 'data' })
    expect(parseRoute('/jobs/apollo/esm2%2Dfinetune')).toEqual({ view: 'job', site: 'apollo', jobId: 'esm2-finetune' })
    expect(parseRoute('/jobs/apollo')).toEqual({ view: 'missing', path: '/jobs/apollo' })
  })
})

describe('plain numbers', () => {
  const now = new Date('2026-10-23T10:00:00Z')
  it('says how long ago', () => {
    expect(ago('2026-10-23T09:59:50Z', now)).toBe('just now')
    expect(ago('2026-10-23T09:38:00Z', now)).toBe('22 min ago')
    expect(ago('2026-10-23T07:00:00Z', now)).toBe('3 h ago')
    expect(ago('2026-10-23T10:20:00Z', now)).toBe('in 20 min')
    expect(ago(null, now)).toBe('never')
    expect(duration(3 * 86400)).toBe('3 days')
  })
  it('rounds GPU-hours sensibly', () => {
    expect(hours(0.027778)).toBe('0.03')
    expect(hours(2.000594)).toBe('2.0')
    expect(hours(142.2)).toBe('142')
    expect(hours(null)).toBe('unknown')
  })
  it('says GPUs and memory the way schedulers count them', () => {
    expect(gpus(3)).toBe('3')
    expect(gpus(2.5)).toBe('2.5')
    expect(gpus(0.1)).toBe('0.1')
    expect(gpus(0.25)).toBe('0.25')
    expect(gb(48_000_000_000)).toBe('48 GB')
    expect(gb(7_616_193_000)).toBe('7.6 GB')
    expect(size(640)).toBe('640 B')
    expect(size(4_200_000)).toBe('4.2 MB')
    expect(size(1_587_616_555_008)).toBe('1.6 TB')
    expect(size(null)).toBe('unknown')
  })
})

describe('glossary', () => {
  it('marks the first mention of each term', () => {
    const pieces = findTerms('Ask for a GPU fraction; the PVC keeps checkpoints, and checkpoints again')
    const terms = pieces.filter((p) => typeof p !== 'string').map((p) => (typeof p === 'string' ? p : p.text))
    expect(terms).toEqual(['fraction', 'PVC', 'checkpoints'])
    expect(pieces.map((p) => (typeof p === 'string' ? p : p.text)).join('')).toBe(
      'Ask for a GPU fraction; the PVC keeps checkpoints, and checkpoints again',
    )
  })
  it('leaves other text alone', () => {
    expect(findTerms('Running')).toEqual(['Running'])
  })
  it('adds the terms of the domain packs turned on, by word or other form', () => {
    setDomainTerms([{ word: 'basecalling', forms: ['basecalled'], definition: 'Turning signal into reads.' }])
    const [, hit] = findTerms('1200 reads basecalled so far')
    expect(typeof hit !== 'string' && hit.term.word).toBe('basecalling')
    expect(findTerms('rebasecalledx')).toEqual(['rebasecalledx'])
    setDomainTerms([])
    expect(findTerms('1200 reads basecalled')).toEqual(['1200 reads basecalled'])
  })
})

describe('verdicts and progress', () => {
  it('says "as expected" when the tool’s profile judged it', () => {
    expect(verdictLabel('working_well')).toBe('Working well')
    expect(verdictLabel('working_well', 'As expected for Dorado')).toBe('As expected for Dorado')
  })
  it('counts failed tasks', () => {
    const job = { progress: { done: 5, unit: 'tasks', failed: 1 } } as Parameters<typeof progressWords>[0]
    expect(progressWords(job)).toBe('5 tasks done, 1 failed')
  })
})

describe('browser notifications', () => {
  it('show only alerts the server offered to the browser', () => {
    const shown: unknown[] = []
    const N = Object.assign(
      vi.fn(function (this: unknown, title: string, options: unknown) {
        shown.push([title, options])
      }),
      { permission: 'granted' },
    )
    vi.stubGlobal('Notification', N)
    const sent = (channel: string) =>
      JSON.stringify({ kind: 'alert.sent', payload: { channel, title: 'crashy: restarting', link: '/jobs/demo/1006', alert_id: 3 } })
    notify(sent('in-app'))
    notify(JSON.stringify({ kind: 'job.state', payload: {} }))
    notify('not json')
    expect(shown).toEqual([])
    notify(sent('browser'))
    expect(shown).toEqual([['HPC Navigator', { body: 'crashy: restarting', tag: 'hpcnav-alert-3' }]])
  })
})
