import type { EvidenceItem } from '../api/client'

export const METHOD_LABEL: Record<string, string> = { SEMANTIC: 'Semantic', BM25: 'Lexical', GRAPH: 'Graph' }
export const METHOD_ORDER = ['SEMANTIC', 'BM25', 'GRAPH'] as const

export const FACTOR_LABEL: Record<string, string> = {
  query_relevance: 'Match to your question',
  patient_relevance: 'Match to case context',
  graph_relevance: 'Knowledge-graph link',
  evidence_quality: 'Evidence type / quality',
  evidence_recency: 'Publication recency',
}

/**
 * Short excerpt made of whole sentences only, so qualifiers and negations ("not", "no benefit")
 * are never cut off mid-sentence. The full passage is always one click away.
 */
/**
 * Leading reference markers left by PDF extraction ("702,703 The ALPHEUS…", "660 A year earlier…").
 * Only stripped before a capitalised word, and never a year (19xx/20xx), so real numbers stay.
 */
const LEADING_REFS = /^(?:(?!(?:19|20)\d\d\b)\d{1,4}(?:[,–-]\d{1,4})*[.,]?\s+)+(?=[A-Z(“"])/

export function stripLeadingRefs(text: string): string {
  return text.replace(LEADING_REFS, '')
}

export function excerpt(text: string, target = 300): { text: string; truncated: boolean } {
  const clean = stripLeadingRefs(text.trim())
  if (clean.length <= target) return { text: clean, truncated: false }
  // Sentence ends = terminal punctuation followed by whitespace or the end. Slicing between them keeps every
  // character, including text whose full stops are glued to reference numbers ("risk.660 A year…").
  const sentences: string[] = []
  let start = 0
  for (const match of clean.matchAll(/[.!?]+(?=\s|$)\s*/g)) {
    const end = (match.index ?? 0) + match[0].length
    sentences.push(clean.slice(start, end))
    start = end
  }
  if (start < clean.length) sentences.push(clean.slice(start))
  let out = ''
  for (const sentence of sentences) {
    if (out && out.length + sentence.length > target) break
    out += sentence
  }
  out = out.trim()
  return { text: out, truncated: out.length < clean.length }
}

/** Distinguish expert consensus / position statements from formal guidelines. */
export function documentKind(item: Pick<EvidenceItem, 'title' | 'document_type'>): { label: string; consensus: boolean } {
  if (/consensus|position statement|expert opinion|scientific statement/i.test(item.title ?? '')) {
    return { label: 'Expert consensus', consensus: true }
  }
  return { label: item.document_type ?? 'Publication', consensus: false }
}

export const formatScore = (value: number | null | undefined) => (value == null ? 'Not available' : value.toFixed(2))
