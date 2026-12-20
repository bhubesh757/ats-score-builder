import { describe, expect, it } from 'vitest'
import { stem } from '../src/score/stem'
import { matchKeyword } from '../src/score/keywords'
import { ResumeSchema, JDSchema } from '../src/ai/schemas'

const resume = ResumeSchema.parse({
  name: 'A', email: 'a@b.co', phone: '123',
  skills: [{ group: 'x', items: ['Figma'] }],
  experience: [{ title: 'Designer', company: 'Acme', start: '2020', end: 'Present', bullets: ['Improved activation by 28%'] }],
})

describe('smoke', () => {
  it('stems', () => {
    expect(new Set(['automate', 'automated', 'automation', 'automating'].map(stem)).size).toBe(1)
    expect(matchKeyword('We automated releases', 'automation').via).toBe('stem')
  })
  it('zod schemas accept the backend JSON (nulls become undefined)', () => {
    expect(resume.experience[0].location).toBeUndefined()
    const jd = JDSchema.parse({ title: 'T', seniority: 's', yearsRequired: null, company: null, mustHave: [], niceToHave: [], responsibilities: [], keywordsWithSynonyms: [] })
    expect(jd.yearsRequired).toBeUndefined()
  })
})
