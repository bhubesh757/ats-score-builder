import { describe, expect, it } from 'vitest'
import { hasPartialEvidence, matchKeyword, tokenize } from '../src/score/keywords'
import { STRONG_RESUME_TEXT } from './fixtures/resume'

describe('tokenize', () => {
  it('lowercases and keeps C++, C# and dotted tokens split as words', () => {
    expect(tokenize('Python, C++ and C#')).toEqual(['python', 'c++', 'and', 'c#'])
    expect(tokenize('Node.js')).toEqual(['node', 'js'])
  })
})

describe('matchKeyword', () => {
  it('matches exact terms case-insensitively', () => {
    expect(matchKeyword('Built services in PYTHON on aws', 'python')).toEqual({ matched: true, via: 'exact', matchedTerm: 'python' })
  })

  it('matches stemmed forms (automated -> automation)', () => {
    const r = matchKeyword('We automated releases', 'automation')
    expect(r).toEqual({ matched: true, via: 'stem', matchedTerm: 'automation' })
  })

  it('matches multi-word terms only as a contiguous phrase', () => {
    expect(matchKeyword('Designed design systems for web apps', 'design systems').matched).toBe(true)
    expect(matchKeyword('Systems for the design team', 'design systems').matched).toBe(false)
  })

  it('matches a synonym and reports via=synonym (GenAI = generative AI)', () => {
    const r = matchKeyword('Built GenAI copilots for support', 'generative AI', ['GenAI'])
    expect(r).toEqual({ matched: true, via: 'synonym', matchedTerm: 'GenAI' })
  })

  it('matches the reverse synonym direction (resume says generative AI, JD says GenAI)', () => {
    const r = matchKeyword('Shipped generative AI features', 'GenAI', ['generative AI'])
    expect(r.matched).toBe(true)
    expect(r.via).toBe('synonym')
  })

  it('does not match a substring inside a longer word (Java vs JavaScript)', () => {
    expect(matchKeyword('Expert in JavaScript and TypeScript', 'Java').matched).toBe(false)
    expect(matchKeyword('Expert in Java', 'JavaScript').matched).toBe(false)
  })

  it('does not match a short term inside another token (SQL vs MySQL-free text)', () => {
    expect(matchKeyword('Tuned PostgreSQL queries', 'SQL').matched).toBe(false)
  })

  it('returns not matched for an empty term', () => {
    expect(matchKeyword('anything', '   ').matched).toBe(false)
  })

  it('finds real skills in the strong fixture resume', () => {
    expect(matchKeyword(STRONG_RESUME_TEXT, 'Kubernetes').matched).toBe(true)
    expect(matchKeyword(STRONG_RESUME_TEXT, 'REST APIs').matched).toBe(true)
    expect(matchKeyword(STRONG_RESUME_TEXT, 'Go lang').matched).toBe(false)
  })
})

describe('hasPartialEvidence', () => {
  it('is true when one significant word of a multi-word term appears', () => {
    expect(hasPartialEvidence('Organised events and vendor meetings', 'Event planning')).toBe(true)
  })

  it('is false when no significant word appears', () => {
    expect(hasPartialEvidence('Answered customer emails', 'Event planning')).toBe(false)
  })

  it('considers synonyms too', () => {
    expect(hasPartialEvidence('Ran budget reviews', 'Budget forecasting', ['budget management'])).toBe(true)
  })
})
