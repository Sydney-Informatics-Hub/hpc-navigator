import { useEffect, useId, useRef, useState, type KeyboardEvent, type PointerEvent } from 'react'
import { clock, when } from '../lib/format'

export interface Point {
  time: string
  value: number | null
}

const H = 150
const PAD = { left: 40, right: 12, top: 10, bottom: 24 }

/**
 * One measure over time on a 0–max scale: a 2px line, a crosshair that snaps to the nearest
 * sample (pointer, or arrow keys once focused), the reading above the chart, and a table.
 */
export function TimeChart({
  title,
  points,
  max = 100,
  unit = '%',
  describe,
}: {
  title: string
  points: Point[]
  max?: number
  unit?: string
  describe: string
}) {
  const id = useId()
  const [at, setAt] = useState<number | null>(null)
  // Drawn at its real width, so the axis text keeps its size
  const plot = useRef<HTMLDivElement>(null)
  const [W, setW] = useState(640)
  useEffect(() => {
    const el = plot.current
    if (!el || typeof ResizeObserver === 'undefined') return
    const ro = new ResizeObserver(([entry]) => setW(Math.max(Math.round(entry.contentRect.width), 200)))
    ro.observe(el)
    return () => ro.disconnect()
  }, [])
  const times = points.map((p) => new Date(p.time).getTime())
  const t0 = Math.min(...times)
  const t1 = Math.max(...times)
  const span = Math.max(t1 - t0, 1)
  const x = (t: number) => PAD.left + ((t - t0) / span) * (W - PAD.left - PAD.right)
  const y = (v: number) => PAD.top + (1 - Math.min(Math.max(v / max, 0), 1)) * (H - PAD.top - PAD.bottom)

  let d = ''
  let pen = false
  points.forEach((p, i) => {
    if (p.value === null) {
      pen = false
      return
    }
    d += `${pen ? 'L' : 'M'}${x(times[i]).toFixed(1)},${y(p.value).toFixed(1)}`
    pen = true
  })

  function nearest(clientX: number, box: DOMRect): number {
    const px = ((clientX - box.left) / box.width) * W
    let best = 0
    for (let i = 1; i < times.length; i++) {
      if (Math.abs(x(times[i]) - px) < Math.abs(x(times[best]) - px)) best = i
    }
    return best
  }
  function onMove(e: PointerEvent<SVGSVGElement>) {
    setAt(nearest(e.clientX, e.currentTarget.getBoundingClientRect()))
  }
  function onKey(e: KeyboardEvent) {
    const last = points.length - 1
    if (e.key === 'ArrowLeft') setAt((a) => Math.max((a ?? last) - 1, 0))
    else if (e.key === 'ArrowRight') setAt((a) => Math.min((a ?? -1) + 1, last))
    else if (e.key === 'Home') setAt(0)
    else if (e.key === 'End') setAt(last)
    else if (e.key === 'Escape') setAt(null)
    else return
    e.preventDefault()
  }

  const shown = at === null ? null : points[at]
  const reading = shown
    ? `${clock(shown.time)}: ${shown.value === null ? 'no sample' : `${Math.round(shown.value)} ${unit}`}`
    : describe
  const mid = (t0 + t1) / 2

  return (
    <figure className="chart">
      <figcaption>
        <span className="chart-title" id={`${id}-t`}>
          {title}
        </span>
        <span className="chart-reading" aria-hidden="true">
          {reading}
        </span>
      </figcaption>
      {/* A slider over the samples: the arrow keys move the crosshair */}
      <div
        className="chart-plot"
        ref={plot}
        tabIndex={0}
        role="slider"
        aria-labelledby={`${id}-t`}
        aria-describedby={`${id}-h`}
        aria-valuemin={0}
        aria-valuemax={Math.max(points.length - 1, 0)}
        aria-valuenow={at ?? points.length - 1}
        aria-valuetext={shown ? reading : `${describe}. ${points.length} samples`}
        onKeyDown={onKey}
        onBlur={() => setAt(null)}
      >
        <svg
          viewBox={`0 0 ${W} ${H}`}
          aria-hidden="true"
          onPointerMove={onMove}
          onPointerLeave={() => setAt(null)}
        >
          {[0, max / 2, max].map((v) => (
            <g key={v}>
              <line className="chart-grid" x1={PAD.left} x2={W - PAD.right} y1={y(v)} y2={y(v)} />
              <text className="chart-axis" x={PAD.left - 6} y={y(v) + 4} textAnchor="end">
                {v}
                {unit === '%' ? '%' : ''}
              </text>
            </g>
          ))}
          {[t0, mid, t1].map((t, i) => (
            <text
              key={i}
              className="chart-axis"
              x={x(t)}
              y={H - 6}
              textAnchor={i === 0 ? 'start' : i === 2 ? 'end' : 'middle'}
            >
              {clock(new Date(t).toISOString())}
            </text>
          ))}
          <path className="chart-line" d={d} />
          {shown && at !== null ? (
            <g>
              <line className="chart-cross" x1={x(times[at])} x2={x(times[at])} y1={PAD.top} y2={H - PAD.bottom} />
              {shown.value !== null ? (
                <circle className="chart-dot" cx={x(times[at])} cy={y(shown.value)} r="4" />
              ) : null}
            </g>
          ) : null}
        </svg>
      </div>
      <p className="visually-hidden" id={`${id}-h`}>
        Use the left and right arrow keys to read each sample.
      </p>
      <details className="chart-table">
        <summary>Show as a table</summary>
        <div className="table-wrap" tabIndex={0} role="region" aria-label={`${title}, as a table`}>
          <table>
            <thead>
              <tr>
                <th scope="col">Time</th>
                <th scope="col">{title}</th>
              </tr>
            </thead>
            <tbody>
              {points.map((p) => (
                <tr key={p.time}>
                  <td>{when(p.time)}</td>
                  <td>{p.value === null ? 'no sample' : `${Math.round(p.value)} ${unit}`}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </details>
    </figure>
  )
}
