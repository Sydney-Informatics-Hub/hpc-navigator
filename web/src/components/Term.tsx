import { useEffect, useId, useState } from 'react'
import { findTerms, type Term as TermInfo } from '../lib/glossary'

/**
 * A term with its definition on hover, on keyboard focus or on a tap. The definition stays
 * while the pointer is over it and closes with Escape (WCAG 1.4.13).
 */
export function Term({ term, children }: { term: TermInfo; children: React.ReactNode }) {
  const id = useId()
  const [hover, setHover] = useState(false)
  const [focus, setFocus] = useState(false)
  const [pinned, setPinned] = useState(false)
  const [dismissed, setDismissed] = useState(false)
  // Hover itself is CSS (:hover), which the browser keeps right while the page scrolls
  const open = (focus || pinned) && !dismissed

  useEffect(() => {
    if (!(open || hover)) return
    const onKey = (e: globalThis.KeyboardEvent) => {
      if (e.key === 'Escape') setDismissed(true)
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [open, hover])

  const cls = ['term', open ? 'is-open' : '', dismissed ? 'is-dismissed' : ''].filter(Boolean).join(' ')
  return (
    // The span only notices the pointer, to close the definition on Escape; the button
    // inside is the control.
    // eslint-disable-next-line jsx-a11y/no-static-element-interactions
    <span
      className={cls}
      onMouseEnter={() => setHover(true)}
      onMouseLeave={() => {
        setHover(false)
        setDismissed(false)
      }}
    >
      <button
        type="button"
        className="term-word"
        aria-describedby={id}
        onClick={() => {
          setPinned((p) => !p)
          setDismissed(false)
        }}
        onFocus={() => setFocus(true)}
        onBlur={() => {
          setFocus(false)
          setPinned(false)
          setDismissed(false)
        }}
      >
        {children}
      </button>
      <span role="tooltip" id={id} className="term-tip">
        <strong>{term.word}:</strong> {term.definition}
      </span>
    </span>
  )
}

/** A sentence from the server, with the glossary's terms explained. */
export function TermText({ text }: { text: string | null | undefined }) {
  if (!text) return null
  return (
    <>
      {findTerms(text).map((p, i) =>
        typeof p === 'string' ? (
          p
        ) : (
          <Term key={i} term={p.term}>
            {p.text}
          </Term>
        ),
      )}
    </>
  )
}
