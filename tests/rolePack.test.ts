import { describe, expect, it } from 'vitest'
import type { Outreach, Resume, RewriteResult } from '../src/ai/schemas'
import { band, estimateChances, requirementRatio, yearsFactor, ESTIMATE_LABEL } from '../src/estimate/oa'
import { buildRolePack, packFolder, resumeToMarkdown, slug } from '../src/export/rolePack'
import { crc32, createZip, readZip, safeEntryName } from '../src/export/zip'
import { analyze, fix, outreach, rolePack } from '../src/pipeline'
import { scoreResume, type ScoreReport } from '../src/score/scorer'
import { makeBackendFetch } from './fixtures/backendMock'
import { ALL_MET_FIT, NOW, STRONG_RESUME_TEXT, WEAK_RESUME_TEXT, backendJd, marketingJd, strongResume, weakResume } from './fixtures/resume'

const settings = { model: 'gemini-3.8-flash', target: 80 }

const drafts: Outreach = {
  referralEmail: { subject: 'Referral request: Backend Engineer at Acme', body: 'Hi Dana,\n\nWould you refer me?\n\nThanks,\nPriya' },
  linkedinNote: 'Hi Dana, I am applying for the Backend Engineer role at Acme. Would you be open to a referral? Thanks, Priya',
  linkedinMessage: 'Hi Dana, thanks for connecting. Would you be willing to refer me? Thank you, Priya',
  guard: { ok: true, violations: [] },
  source: 'ai',
}

/* ---------- zip ---------- */

describe('zip writer', () => {
  it('computes the standard CRC-32', () => {
    expect(crc32(new TextEncoder().encode('123456789'))).toBe(0xcbf43926)
    expect(crc32(new Uint8Array())).toBe(0)
  })

  it('round-trips UTF-8 names and contents with valid CRCs', () => {
    const z = createZip([{ name: 'a/résumé.txt', data: 'héllo ✓' }, { name: 'a/b.json', data: '{}' }], new Date('2026-12-31T10:20:30'))
    expect([z[0], z[1], z[2], z[3]]).toEqual([0x50, 0x4b, 0x03, 0x04])
    const back = readZip(z)
    expect(back.map((e) => [e.name, e.text, e.crcOk])).toEqual([['a/résumé.txt', 'héllo ✓', true], ['a/b.json', '{}', true]])
  })

  it('refuses unsafe or duplicate entry names', () => {
    expect(() => safeEntryName('../x')).toThrow()
    expect(() => safeEntryName('a//b')).toThrow()
    expect(safeEntryName('/a\\b.txt')).toBe('a/b.txt')
    expect(() => createZip([{ name: 'x', data: '1' }, { name: 'x', data: '2' }])).toThrow(/Duplicate/)
  })

  it('writes an empty archive that is still readable', () => {
    expect(readZip(createZip([]))).toEqual([])
    expect(() => readZip(new Uint8Array([1, 2, 3]))).toThrow(/Not a zip/)
  })
})

/* ---------- OA / shortlist estimate ---------- */

const strongReport = () => scoreResume({ resume: strongResume, jd: backendJd, fit: ALL_MET_FIT, rawText: STRONG_RESUME_TEXT, now: NOW })
const weakFit = { items: marketingJd.mustHave.map((r) => ({ requirement: r, status: 'not_met' as const, evidence: null })), titleDomainRelevance: 0.2, notes: '' }
const weakReport = () => scoreResume({ resume: weakResume, jd: marketingJd, fit: weakFit, rawText: WEAK_RESUME_TEXT, now: NOW })

describe('shortlist and OA estimate', () => {
  it('bands by the middle of the range', () => {
    expect([band(5), band(20), band(40), band(70)]).toEqual(['Low', 'Moderate', 'Good', 'Strong'])
  })

  it('gives a strong resume higher chances than a weak one, and a referral raises both', () => {
    const s = estimateChances(strongReport(), backendJd)
    const w = estimateChances(weakReport(), marketingJd)
    expect(s.fitIndex).toBeGreaterThan(w.fitIndex)
    expect(s.shortlist.mid).toBeGreaterThan(w.shortlist.mid)
    for (const e of [s, w]) {
      expect(e.withReferral.shortlist.mid).toBeGreaterThan(e.shortlist.mid)
      expect(e.oa.mid).toBeGreaterThanOrEqual(e.shortlist.mid)
      expect(e.shortlist.low).toBeLessThanOrEqual(e.shortlist.mid)
      expect(e.shortlist.high).toBeGreaterThanOrEqual(e.shortlist.mid)
      expect(e.oa.high).toBeLessThanOrEqual(95)
      expect(e.label).toBe(ESTIMATE_LABEL)
    }
    expect(w.hurts.some((h) => h.includes('must-have'))).toBe(true)
    expect(s.helps.some((h) => h.includes('must-have'))).toBe(true)
  })

  it('is deterministic', () => {
    expect(estimateChances(strongReport(), backendJd)).toEqual(estimateChances(strongReport(), backendJd))
  })

  it('penalises a years gap, harder when 2+ years short', () => {
    const r = strongReport()
    const at = (shown: number, required?: number): ScoreReport => ({ ...r, years: { shown, required } })
    expect(yearsFactor(at(8, 5))).toBe(1)
    expect(yearsFactor(at(1, undefined))).toBe(1)
    expect(yearsFactor(at(4, 5))).toBeCloseTo(0.8)
    expect(yearsFactor(at(1, 5))).toBeCloseTo(0.1)
    const e = estimateChances(at(1, 5), backendJd)
    expect(e.hurts.some((h) => h.includes('5+ years'))).toBe(true)
    expect(e.nextSteps.some((s) => s.includes('years gap'))).toBe(true)
  })

  it('counts partial requirements as half', () => {
    const r = strongReport()
    expect(requirementRatio({ ...r, requirements: [] })).toBe(1)
    expect(requirementRatio({ ...r, requirements: [
      { requirement: 'a', status: 'met', evidence: null }, { requirement: 'b', status: 'partial', evidence: null },
    ] })).toBe(0.75)
  })
})

/* ---------- role pack ---------- */

describe('role pack', () => {
  it('names the folder after company, role and date', () => {
    expect(slug('Site Reliability Engineer I, AI/ML')).toBe('Site-Reliability-Engineer-I-AIML')
    expect(packFolder(backendJd, 'Acme Corp', NOW)).toBe('Acme-Corp_Backend-Engineer_2026-12-20')
    expect(packFolder({ ...backendJd, title: '' }, undefined, NOW)).toBe('Halcyon-Cloud_Role_2026-12-20')
    expect(packFolder({ ...backendJd, title: '', company: undefined }, ' ', NOW)).toBe('Company_Role_2026-12-20')
  })

  it('renders the resume as Markdown with every section', () => {
    const md = resumeToMarkdown(strongResume)
    for (const h of ['# Priya Raman', '## Skills', '## Experience', '### Senior Software Engineer, Northwind Logistics', '## Education', '## Certifications'])
      expect(md).toContain(h)
  })

  it('holds the tailored resume, both scores, the estimate and the three drafts', () => {
    const before = weakReport()
    const tailored: Resume = { ...structuredClone(weakResume), summary: 'Marketing coordinator for social media and event planning.' }
    const after = scoreResume({ resume: tailored, jd: marketingJd, fit: weakFit, now: NOW })
    const pack = buildRolePack({
      original: weakResume, tailored, jd: marketingJd, before, after,
      changes: [{ field: 'summary', before: 'a', after: 'b', reason: 'JD terminology' }], gaps: [],
      outreach: drafts, company: 'Acme', jobUrl: 'https://jobs.example.com/1', generatedAt: NOW,
    })
    const files = readZip(pack.bytes)
    expect(files.every((f) => f.crcOk)).toBe(true)
    const names = files.map((f) => f.name.split('/')[1])
    expect(names).toEqual(['README.md', 'resume_tailored.docx', 'resume_tailored.pdf', 'resume_tailored.md', 'resume_tailored.txt', 'resume_original.txt', 'changes.md',
      'ats_report.md', 'oa_estimate.md', 'referral_email.txt', 'linkedin_note.txt', 'linkedin_message.txt', 'pack.json'])
    expect(new Set(files.map((f) => f.name.split('/')[0]))).toEqual(new Set([pack.folder]))
    const get = (n: string) => files.find((f) => f.name.endsWith(`/${n}`))!.text
    expect(get('ats_report.md')).toContain(`**Score: ${before.total} → ${after.total} / 100**`)
    expect(get('oa_estimate.md')).toContain('Estimate only')
    expect(get('referral_email.txt')).toMatch(/^DRAFT\. .*\n\nSubject: Referral request/)
    expect(get('linkedin_note.txt')).toContain(`(${drafts.linkedinNote.length} of 300 characters)`)
    expect(get('changes.md')).toContain('+ Marketing coordinator for social media and event planning.')
    expect(get('README.md')).toContain('Job link: https://jobs.example.com/1')
    expect(get('README.md')).toContain('resume_tailored.docx / .pdf')
    const pdf = pack.files.find((f) => f.name.endsWith('/resume_tailored.pdf'))!.data as Uint8Array
    expect(new TextDecoder('latin1').decode(pdf.subarray(0, 5))).toBe('%PDF-')
    const docx = readZip(pack.files.find((f) => f.name.endsWith('/resume_tailored.docx'))!.data as Uint8Array)
    expect(docx.find((e) => e.name === 'word/document.xml')!.text).toContain(tailored.name)
    const json = JSON.parse(get('pack.json'))
    expect(json.score).toEqual({ before: before.total, after: after.total })
    expect(json.role.company).toBe('Acme')
  })

  it('works without drafts or a rewrite (score already at target)', () => {
    const r = strongReport()
    const pack = buildRolePack({ original: strongResume, tailored: strongResume, jd: backendJd, before: r, after: r, changes: [], gaps: [], generatedAt: NOW })
    const names = readZip(pack.bytes).map((f) => f.name.split('/')[1])
    expect(names).not.toContain('referral_email.txt')
    expect(readZip(pack.bytes).find((f) => f.name.endsWith('changes.md'))!.text).toContain('No changes')
  })
})

/* ---------- pipeline: outreach + role pack end to end (mocked backend) ---------- */

describe('pipeline outreach and role pack', () => {
  const honest = (): RewriteResult => {
    const r = structuredClone(weakResume)
    r.summary = 'Marketing coordinator who runs social media, email newsletters, event planning and budget tracking.'
    return { resume: r, changes: [{ field: 'summary', before: '', after: r.summary, reason: 'JD terminology' }], guard: { ok: true, violations: [] } }
  }

  it('sends the tailored resume, the JD and the optional details to /api/outreach', async () => {
    const b = makeBackendFetch({ resumes: [{ text: WEAK_RESUME_TEXT, resume: weakResume }], jd: marketingJd, rewrite: honest, outreach: () => drafts })
    const state = await analyze(WEAK_RESUME_TEXT, 'Marketing Manager JD', settings, { fetch: b.fetch, now: NOW })
    const fixed = await fix(state, [], settings, undefined, { fetch: b.fetch, now: NOW })
    const o = await outreach(state, fixed, { company: 'Acme', referrerName: 'Dana', jobUrl: 'https://jobs.example.com/1' }, settings, { fetch: b.fetch })
    expect(o.source).toBe('ai')
    const call = b.calls.find((c) => c.path.endsWith('/api/outreach'))!
    expect(call.body.resume.summary).toBe(fixed.resume.summary)
    expect(call.body).toMatchObject({ company: 'Acme', referrerName: 'Dana', jobUrl: 'https://jobs.example.com/1', model: 'gemini-3.8-flash' })
    expect(call.body.jd.title).toBe(marketingJd.title)

    const pack = rolePack(state, fixed, o, { company: 'Acme', now: NOW })
    const json = JSON.parse(readZip(pack.bytes).find((f) => f.name.endsWith('pack.json'))!.text)
    expect(json.score).toEqual({ before: fixed.before, after: fixed.after })
    expect(json.tailoredResume.summary).toBe(fixed.resume.summary)
  })

  it('without a rewrite the pack uses the original resume and its gaps', async () => {
    const b = makeBackendFetch({ resumes: [{ text: WEAK_RESUME_TEXT, resume: weakResume }], jd: marketingJd })
    const state = await analyze(WEAK_RESUME_TEXT, 'JD', settings, { fetch: b.fetch, now: NOW })
    const pack = rolePack(state, null, null, { now: NOW })
    const json = JSON.parse(readZip(pack.bytes).find((f) => f.name.endsWith('pack.json'))!.text)
    expect(json.score.before).toBe(json.score.after)
    expect(json.gaps.length).toBeGreaterThan(0)
    expect(json.outreach).toBeNull()
  })
})
