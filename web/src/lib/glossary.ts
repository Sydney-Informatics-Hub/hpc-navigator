// The terms that stay (design principle 3), each with a hover definition. Everything else is
// said in plain words in the first place.

export interface Term {
  word: string
  definition: string
}

export const GLOSSARY: Record<string, Term> = {
  fraction: {
    word: 'fraction',
    definition:
      'A share of one GPU, such as half, for work that does not need a whole one. It uses less of your allocation and often starts sooner.',
  },
  preemption: {
    word: 'preemption',
    definition:
      'When the scheduler stops your job to give its GPU to work with a higher priority. The job can carry on from its last checkpoint.',
  },
  pvc: {
    word: 'PVC',
    definition:
      'Persistent volume claim: the shared storage your jobs use. Files there are kept after a job ends.',
  },
  checkpoint: {
    word: 'checkpoint',
    definition:
      'A saved copy of a job’s progress, such as model weights, so it can carry on from there after a stop instead of starting again.',
  },
}

// Which spellings point at which term
const FORMS: [RegExp, keyof typeof GLOSSARY][] = [
  [/\bfractions?\b/i, 'fraction'],
  [/\bpreempt(?:ion|ed|s)?\b/i, 'preemption'],
  [/\bPVCs?\b/, 'pvc'],
  [/\bcheckpoints?\b/i, 'checkpoint'],
]

// Terms from the domain packs the researcher turned on (the session lists them)
let DOMAIN_FORMS: [RegExp, Term][] = []

function escape(text: string): string {
  return text.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
}

/** Use the enabled domain packs' terms too, each matched by its word or other forms. */
export function setDomainTerms(terms: { word: string; forms: string[]; definition: string }[]): void {
  DOMAIN_FORMS = terms.map((t) => {
    const words = [t.word, ...t.forms].map(escape).join('|')
    return [new RegExp(`(?<![\\w-])(?:${words})(?![\\w-])`, 'i'), { word: t.word, definition: t.definition }]
  })
}

export type Piece = string | { text: string; term: Term }

/** Split a sentence so the first mention of each glossary term can carry its definition. */
export function findTerms(text: string): Piece[] {
  const hits: { start: number; end: number; term: Term }[] = []
  for (const [re, key] of FORMS) {
    const m = re.exec(text)
    if (m) hits.push({ start: m.index, end: m.index + m[0].length, term: GLOSSARY[key] })
  }
  for (const [re, term] of DOMAIN_FORMS) {
    const m = re.exec(text)
    if (m) hits.push({ start: m.index, end: m.index + m[0].length, term })
  }
  hits.sort((a, b) => a.start - b.start)
  const out: Piece[] = []
  let at = 0
  for (const h of hits) {
    if (h.start < at) continue
    if (h.start > at) out.push(text.slice(at, h.start))
    out.push({ text: text.slice(h.start, h.end), term: h.term })
    at = h.end
  }
  if (at < text.length) out.push(text.slice(at))
  return out
}
