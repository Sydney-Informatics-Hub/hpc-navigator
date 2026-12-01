import type { Tone } from '../lib/tones'

// One shape per tone, so the meaning survives without colour (and in forced-colours mode)
const SHAPES: Record<Tone, React.ReactNode> = {
  good: <path d="M4 8.5l2.5 2.5L12 5.5" fill="none" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />,
  warn: (
    <>
      <path d="M8 2.5l6 11H2z" fill="none" strokeWidth="1.6" strokeLinejoin="round" />
      <path d="M8 6.5v3.2M8 11.6v.1" fill="none" strokeWidth="1.8" strokeLinecap="round" />
    </>
  ),
  bad: (
    <>
      <circle cx="8" cy="8" r="6" fill="none" strokeWidth="1.6" />
      <path d="M5.6 5.6l4.8 4.8M10.4 5.6l-4.8 4.8" fill="none" strokeWidth="1.8" strokeLinecap="round" />
    </>
  ),
  info: (
    <>
      <circle cx="8" cy="8" r="6" fill="none" strokeWidth="1.6" />
      <path d="M8 4.8V8l2.2 1.6" fill="none" strokeWidth="1.6" strokeLinecap="round" />
    </>
  ),
  quiet: <circle cx="8" cy="8" r="2.5" strokeWidth="0" />,
}

export function Icon({ tone }: { tone: Tone }) {
  return (
    <svg className={`icon tone-${tone}`} viewBox="0 0 16 16" width="16" height="16" aria-hidden="true" focusable="false">
      {SHAPES[tone]}
    </svg>
  )
}

/** An icon and its word, e.g. a job's state. */
export function Marked({ tone, children }: { tone: Tone; children: React.ReactNode }) {
  return (
    <span className="marked">
      <Icon tone={tone} />
      <span>{children}</span>
    </span>
  )
}
