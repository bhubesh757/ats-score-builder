import { describe, expect, it } from 'vitest'
import type { FitResult, Resume } from '../src/ai/schemas'
import { computeYears, parseMonthIndex, scoreImpact, scoreKeywords, scoreReadability, scoreRequirementsFit, scoreResume } from '../src/score/scorer'
import { MAX } from '../src/score/weights'
import { parseHealth } from '../src/parse/parseHealth'
import { ALL_MET_FIT, NOW, STRONG_RESUME_TEXT, WEAK_RESUME_TEXT, backendJd, marketingJd, strongResume, weakResume } from './fixtures/resume'

const noneMet: FitResult = { items: backendJd.mustHave.map((r) => ({ requirement: r, status: 'not_met', evidence: null })), titleDomainRelevance: 0, notes: '' }

const baseResume = (bullets: string[]): Resume => ({
  ...strongResume,
  experience: [{ title: 'Engineer', company: 'Acme', location: undefined, start: 'Jan 2020', end: 'Present', bullets }],
  projects: [],
})

describe('scoreResume determinism and shape', () => {
  it('the same input gives an identical report twice', () => {
    const input = { resume: strongResume, jd: backendJd, fit: ALL_MET_FIT, rawText: STRONG_RESUME_TEXT, now: NOW }
    expect(scoreResume(input)).toEqual(scoreResume(input))
    expect(JSON.stringify(scoreResume(input))).toBe(JSON.stringify(scoreResume({ ...input })))
  })

  it('category maxima are 40/20/15/10/10/5 and sum to 100', () => {
    expect(MAX).toEqual({ keywords: 40, requirements: 20, experience: 15, parse: 10, impact: 10, readability: 5 })
    expect(Object.values(MAX).reduce((a, b) => a + b, 0)).toBe(100)
    const r = scoreResume({ resume: weakResume, jd: marketingJd, fit: noneMet, rawText: WEAK_RESUME_TEXT, now: NOW })
    for (const [k, c] of Object.entries(r.breakdown)) {
      expect(c.max, k).toBe(MAX[k as keyof typeof MAX])
      expect(c.score, k).toBeGreaterThanOrEqual(0)
      expect(c.score, k).toBeLessThanOrEqual(c.max)
    }
  })

  it('total is between 0 and 100 for strong and weak resumes', () => {
    const strong = scoreResume({ resume: strongResume, jd: backendJd, fit: ALL_MET_FIT, rawText: STRONG_RESUME_TEXT, now: NOW })
    const weak = scoreResume({ resume: weakResume, jd: backendJd, fit: noneMet, rawText: WEAK_RESUME_TEXT, now: NOW })
    for (const r of [strong, weak]) {
      expect(r.total).toBeGreaterThanOrEqual(0)
      expect(r.total).toBeLessThanOrEqual(100)
    }
    expect(strong.total).toBeGreaterThan(weak.total)
  })

  it('a strong resume against its own JD scores at least 80 (the default target)', () => {
    const r = scoreResume({ resume: strongResume, jd: backendJd, fit: ALL_MET_FIT, rawText: STRONG_RESUME_TEXT, now: NOW })
    expect(r.total).toBeGreaterThanOrEqual(80)
  })

  it('a weak marketing resume against the backend JD is below 80', () => {
    const r = scoreResume({ resume: weakResume, jd: backendJd, fit: noneMet, rawText: WEAK_RESUME_TEXT, now: NOW })
    expect(r.total).toBeLessThan(80)
  })
})

describe('keyword match (40)', () => {
  it('must-have terms count double', () => {
    // Python (weight 3, mustHave) and Kubernetes (weight 2, not mustHave) — only one is present.
    const onlyPython = scoreKeywords('Python only', backendJd).score
    const onlyK8s = scoreKeywords('Kubernetes only', backendJd).score
    expect(onlyPython).toBeGreaterThan(onlyK8s)
  })

  it('reports matched and missing keywords with points', () => {
    const k = scoreKeywords(STRONG_RESUME_TEXT, backendJd, ALL_MET_FIT)
    expect(k.matched).toEqual(expect.arrayContaining(['Python', 'AWS', 'Docker', 'REST APIs', 'PostgreSQL', 'Kubernetes']))
    expect(k.missing.map((m) => m.term)).toEqual(expect.arrayContaining(['CI/CD', 'Generative AI']))
    for (const m of k.missing) expect(m.points).toBeGreaterThanOrEqual(0)
  })

  it('a synonym counts as a match (K8s matches Kubernetes)', () => {
    const k = scoreKeywords('Ran workloads on K8s', { ...backendJd, keywordsWithSynonyms: [{ term: 'Kubernetes', synonyms: ['K8s'], weight: 2 }] })
    expect(k.matched).toEqual(['Kubernetes'])
  })
})

describe('impact (10)', () => {
  it('rises when more bullets carry numbers', () => {
    const none = scoreImpact(baseResume(['Worked on the payments system', 'Helped the team ship features', 'Owned the search backend']))
    const some = scoreImpact(baseResume(['Cut latency by 35% on payments', 'Helped the team ship features', 'Owned the search backend']))
    const all = scoreImpact(baseResume(['Cut latency by 35% on payments', 'Reduced costs by 20% in search', 'Shipped 14 endpoints in Q3']))
    expect(some.score).toBeGreaterThan(none.score)
    expect(all.score).toBeGreaterThan(some.score)
    expect(all.score).toBeLessThanOrEqual(MAX.impact)
  })

  it('returns zero when there are no bullets', () => {
    expect(scoreImpact(baseResume([])).score).toBe(0)
  })
})

describe('readability (5)', () => {
  it('penalises keyword stuffing (one word repeated very often)', () => {
    const normal = baseResume([
      'Built payment services in Python for regional banks and partners',
      'Designed reporting pipelines that serve finance teams every morning',
      'Mentored junior engineers on testing habits and code review practice',
      'Migrated legacy invoicing jobs onto a managed queue with retries',
      'Wrote runbooks and alert rules that cut pager noise for the group',
    ])
    const stuffed = baseResume([
      'Python Python Python Python Python Python Python Python Python Python',
      'Python Python Python Python Python Python Python Python Python Python',
      'Python Python Python Python Python Python Python Python Python Python',
      'Python Python Python Python Python Python Python Python Python Python',
      'Python Python Python Python Python Python Python Python Python Python',
    ])
    const a = scoreReadability(normal)
    const b = scoreReadability(stuffed)
    expect(b.score).toBeLessThan(a.score)
    expect(b.notes.join(' ')).toMatch(/keyword stuffing/)
  })

  it('stays within 0..5', () => {
    const r = scoreReadability(strongResume)
    expect(r.score).toBeGreaterThanOrEqual(0)
    expect(r.score).toBeLessThanOrEqual(5)
  })
})

describe('requirements fit (20)', () => {
  it('scores met=1, partial=0.5, not_met=0 proportionally', () => {
    const fit: FitResult = {
      items: [
        { requirement: 'a', status: 'met', evidence: null },
        { requirement: 'b', status: 'partial', evidence: null },
        { requirement: 'c', status: 'not_met', evidence: null },
        { requirement: 'd', status: 'met', evidence: null },
      ],
      titleDomainRelevance: 0, notes: '',
    }
    expect(scoreRequirementsFit(fit).score).toBe(12.5) // (1 + 0.5 + 0 + 1) / 4 * 20
  })
})

describe('computeYears (fixed now)', () => {
  it('counts overlapping spans once and runs "Present" to the fixed reference date', () => {
    // Mar 2021 -> Dec 2026 (70 months, inclusive) plus Jun 2018 -> Feb 2021 (33 months) = 103 months = 8.6 years
    expect(computeYears(strongResume.experience, NOW)).toBe(8.6)
  })

  it('is stable for a fixed now and changes when now moves', () => {
    expect(computeYears(strongResume.experience, NOW)).toBe(computeYears(strongResume.experience, NOW))
    expect(computeYears(strongResume.experience, new Date('2027-12-20T00:00:00Z'))).toBeGreaterThan(computeYears(strongResume.experience, NOW))
  })

  it('merges overlapping jobs instead of double counting', () => {
    // Months are counted inclusively: Jan 2020 -> Dec 2022 = 36 months (merged span).
    const exp = [
      { title: 'A', company: 'X', start: 'Jan 2020', end: 'Dec 2021', location: undefined, bullets: [] },
      { title: 'B', company: 'Y', start: 'Jun 2021', end: 'Dec 2022', location: undefined, bullets: [] },
    ]
    expect(computeYears(exp, NOW)).toBe(3)
  })

  it('counts Jan 2020 - Dec 2020 as one full year', () => {
    const exp = [{ title: 'A', company: 'X', start: 'Jan 2020', end: 'Dec 2020', location: undefined, bullets: [] }]
    expect(computeYears(exp, NOW)).toBe(1)
  })

  it('ignores unparseable dates rather than throwing', () => {
    const exp = [{ title: 'A', company: 'X', start: 'sometime', end: 'later', location: undefined, bullets: [] }]
    expect(computeYears(exp, NOW)).toBe(0)
  })

  it('parseMonthIndex reads month names, numeric months and "Present"', () => {
    expect(parseMonthIndex('Mar 2020', NOW, false)).toBe(2020 * 12 + 2)
    expect(parseMonthIndex('03/2020', NOW, false)).toBe(2020 * 12 + 2)
    expect(parseMonthIndex('Present', NOW, true)).toBe(2026 * 12 + 11)
  })
})

describe('parseHealth', () => {
  it('recognises the email, phone, headings, length and page checks on a complete resume', () => {
    const h = parseHealth(STRONG_RESUME_TEXT)
    expect(h.passed).toEqual(expect.arrayContaining([
      'Experience section found', 'Education section found', 'Skills section found', 'Email found', 'Phone number found',
    ]))
    expect(h.pages).toBe(1)
    expect(h.wordCount).toBeGreaterThan(150)
  })

  it('does not flag pipe-separated title lines as tables', () => {
    expect(parseHealth(STRONG_RESUME_TEXT).issues).toEqual([])
  })

  it('flags a missing email', () => {
    const h = parseHealth(STRONG_RESUME_TEXT.replace('priya.raman@example.com', 'not available'))
    expect(h.issues.join(' ')).toMatch(/No email/)
    expect(h.passed).not.toContain('Email found')
  })

  it('flags a missing phone number when the text has no digit runs', () => {
    const plain = 'Jo Doe\njo@example.com\nExperience\nEngineer at Acme building tools for the whole team\nEducation\nBA Arts\nSkills\nWriting\n'
    const h = parseHealth(plain)
    expect(h.issues.join(' ')).toMatch(/No phone/)
    expect(h.issues.join(' ')).not.toMatch(/No email/)
  })

  it('flags missing Experience, Education and Skills headings', () => {
    const noHeadings = STRONG_RESUME_TEXT.replace(/^(Experience|Education|Skills)$/gm, 'Details')
    const issues = parseHealth(noHeadings).issues.join(' ')
    expect(issues).toMatch(/Experience/)
    expect(issues).toMatch(/Education/)
    expect(issues).toMatch(/Skills/)
  })

  it('flags a very short resume', () => {
    expect(parseHealth('Jo\nEmail jo@example.com\n').issues.join(' ')).toMatch(/very short/)
  })

  it('does not treat a date range like "2014 - 2018" as a phone number', () => {
    const noPhone = STRONG_RESUME_TEXT.replace('+1 (415) 555-0142', 'available on request')
    expect(parseHealth(noPhone).passed).not.toContain('Phone number found')
  })
})
