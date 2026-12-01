// A small part of Markdown, for the site pack's pages (written by the site's people, read here):
// headings, paragraphs, lists, **bold**, *italic*, `code`, [links](url) and <url>. It builds React
// elements, never HTML from the text, and only http(s) links become links.
import type { ReactNode } from 'react'

type Block = { kind: 'h'; level: number; text: string } | { kind: 'p'; text: string } | { kind: 'ul' | 'ol'; items: string[] }

function blocks(text: string): Block[] {
  const out: Block[] = []
  let para: string[] = []
  let list: { kind: 'ul' | 'ol'; items: string[] } | null = null
  const flush = () => {
    if (para.length) out.push({ kind: 'p', text: para.join(' ') })
    para = []
    if (list) out.push(list)
    list = null
  }
  for (const raw of text.split('\n')) {
    const line = raw.trimEnd()
    const heading = /^(#{1,4})\s+(.*)$/.exec(line)
    const bullet = /^\s*[-*]\s+(.*)$/.exec(line)
    const numbered = /^\s*\d+\.\s+(.*)$/.exec(line)
    if (!line.trim()) {
      flush()
    } else if (heading) {
      flush()
      out.push({ kind: 'h', level: heading[1].length, text: heading[2] })
    } else if (bullet || numbered) {
      const kind = bullet ? 'ul' : 'ol'
      if (para.length || (list && list.kind !== kind && !/^\s/.test(raw))) flush()
      if (!list) list = { kind, items: [] }
      list.items.push((bullet ?? numbered)?.[1] ?? '')
    } else if (list && /^\s/.test(raw)) {
      list.items[list.items.length - 1] += ` ${line.trim()}`
    } else {
      if (list) flush()
      para.push(line.trim())
    }
  }
  flush()
  return out
}

const INLINE = /(\*\*[^*]+\*\*|\*[^*]+\*|`[^`]+`|\[[^\]]+\]\([^)\s]+\)|<https?:\/\/[^>\s]+>)/

function inline(text: string): ReactNode[] {
  return text.split(INLINE).map((part, i) => {
    if (part.startsWith('**') && part.endsWith('**') && part.length > 4) return <strong key={i}>{part.slice(2, -2)}</strong>
    if (part.startsWith('`') && part.endsWith('`') && part.length > 2) return <code key={i}>{part.slice(1, -1)}</code>
    if (part.startsWith('*') && part.endsWith('*') && part.length > 2) return <em key={i}>{part.slice(1, -1)}</em>
    const link = /^\[([^\]]+)\]\(([^)\s]+)\)$/.exec(part) ?? (/^<(https?:\/\/[^>\s]+)>$/.exec(part) ? [part, part.slice(1, -1), part.slice(1, -1)] : null)
    if (link) {
      const [, label, href] = link
      return /^https?:\/\//.test(href) ? (
        <a key={i} href={href} rel="noreferrer noopener" target="_blank">
          {label}
        </a>
      ) : (
        <span key={i}>{label}</span>
      )
    }
    return part
  })
}

/** ``shift`` moves headings down, so a page's "#" sits under the section that shows it. */
export function Markdown({ text, shift = 2 }: { text: string; shift?: number }) {
  return (
    <>
      {blocks(text).map((b, i) => {
        if (b.kind === 'h') {
          const level = Math.min(6, b.level + shift)
          const H = `h${level}` as 'h3'
          return <H key={i}>{inline(b.text)}</H>
        }
        if (b.kind === 'p') return <p key={i}>{inline(b.text)}</p>
        const L = b.kind
        return (
          <L key={i}>
            {b.items.map((item, j) => (
              <li key={j}>{inline(item)}</li>
            ))}
          </L>
        )
      })}
    </>
  )
}
