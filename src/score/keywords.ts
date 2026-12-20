import { stem } from './stem'

const STOP = new Set(['and', 'or', 'of', 'the', 'for', 'with', 'in', 'to', 'a', 'an', 'on', 'at', 'by', 'as'])

export function tokenize(text: string): string[] {
  return text.toLowerCase().match(/[a-z0-9]+(?:\+\+|#|\+)?/g) ?? []
}

export function stemTokens(text: string): string[] {
  return tokenize(text).map(stem)
}

export function containsSequence(hay: string[], needle: string[]): boolean {
  if (!needle.length || needle.length > hay.length) return false
  outer: for (let i = 0; i <= hay.length - needle.length; i++) {
    for (let j = 0; j < needle.length; j++) if (hay[i + j] !== needle[j]) continue outer
    return true
  }
  return false
}

export type MatchVia = 'exact' | 'stem' | 'synonym'
export interface KeywordMatch { matched: boolean; via?: MatchVia; matchedTerm?: string }

function matchOne(rawTokens: string[], stemmed: string[], term: string): 'exact' | 'stem' | null {
  const t = tokenize(term)
  if (!t.length) return null
  if (containsSequence(rawTokens, t)) return 'exact'
  if (containsSequence(stemmed, t.map(stem))) return 'stem'
  return null
}

/** Case-insensitive exact, stemmed or synonym match; multi-word terms match as a contiguous phrase. */
export function matchKeyword(text: string, term: string, synonyms: string[] = []): KeywordMatch {
  const raw = tokenize(text)
  const stemmed = raw.map(stem)
  const direct = matchOne(raw, stemmed, term)
  if (direct) return { matched: true, via: direct, matchedTerm: term }
  for (const s of synonyms) {
    if (matchOne(raw, stemmed, s)) return { matched: true, via: 'synonym', matchedTerm: s }
  }
  return { matched: false }
}

/** Weaker signal for an unmatched term: some significant word of a multi-word term (or synonym) is present. */
export function hasPartialEvidence(text: string, term: string, synonyms: string[] = []): boolean {
  const have = new Set(stemTokens(text))
  for (const t of [term, ...synonyms]) {
    const sig = tokenize(t).filter((w) => !STOP.has(w) && w.length >= 3).map(stem)
    if (sig.length >= 2 && sig.some((w) => have.has(w))) return true
  }
  return false
}
