import { describe, expect, it } from 'vitest'
import type { Outreach, Resume, RewriteResult } from '../src/ai/schemas'
import { band, estimateChances, requirementRatio, yearsFactor, ESTIMATE_LABEL } from '../src/estimate/oa'
import { buildRolePack, cvFileName, outreachFileName, packFolder, resumeToMarkdown, slug } from '../src/export/rolePack'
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
  it('names the folder <Name>_<Company or Role>_<date> and the files after the candidate and company', () => {
    expect(slug('Site Reliability Engineer I, AI/ML')).toBe('Site-Reliability-Engineer-I-AIML')
    expect(packFolder('Priya Raman', backendJd, 'Acme Corp.', NOW)).toBe('Priya_Raman_Acme_Corp_2026-12-20')
    expect(packFolder('Priya Raman', backendJd, undefined, NOW)).toBe('Priya_Raman_Halcyon_Cloud_2026-12-20')
    expect(packFolder('', { ...backendJd, company: undefined }, ' ', NOW)).toBe('Resume_Backend_Engineer_2026-12-20')
    expect(packFolder('Zoë', { ...backendJd, title: '', company: undefined }, '', NOW)).toBe('Zoe_Role_2026-12-20')
    expect(cvFileName('Priya Raman', 'tex')).toBe('CV_Priya_Raman_Tailored.tex')
    expect(outreachFileName('Acme & Co', 'docx')).toBe('Outreach_Acme_Co.docx')
  })

  it('renders the resume as Markdown with every section', () => {
    const md = resumeToMarkdown(strongResume)
    for (const h of ['# Priya Raman', '## Technical Skills', '## Experience', '### Senior Software Engineer, Northwind Logistics', '## Education', '## Certifications'])
      expect(md).toContain(h)
  })

  it('holds exactly the CV (PDF + LaTeX), the outreach (DOCX + PDF) and README.txt, flat in one folder', () => {
    const before = weakReport()
    const tailored: Resume = { ...structuredClone(weakResume), summary: 'Marketing coordinator for social media and event planning.' }
    const after = scoreResume({ resume: tailored, jd: marketingJd, fit: weakFit, now: NOW })
    const pack = buildRolePack({
      original: weakResume, tailored, jd: marketingJd, before, after,
      changes: [{ field: 'summary', before: 'a', after: 'b', reason: 'JD terminology' }],
      gaps: [{ kind: 'keyword', term: 'SEO', reason: 'Not in your resume.', points: 3, canTick: true }],
      outreach: drafts, company: 'Acme', jobUrl: 'https://jobs.example.com/1', generatedAt: NOW,
    })
    expect(pack.folder).toBe('Jordan_Lee_Acme_2026-12-20')
    const files = readZip(pack.bytes)
    expect(files.every((f) => f.crcOk)).toBe(true)
    expect(files.map((f) => f.name)).toEqual([
      'Jordan_Lee_Acme_2026-12-20/CV_Jordan_Lee_Tailored.pdf',
      'Jordan_Lee_Acme_2026-12-20/CV_Jordan_Lee_Tailored.tex',
      'Jordan_Lee_Acme_2026-12-20/Outreach_Acme.docx',
      'Jordan_Lee_Acme_2026-12-20/Outreach_Acme.pdf',
      'Jordan_Lee_Acme_2026-12-20/README.txt',
    ])
    const raw = (n: string) => pack.files.find((f) => f.name.endsWith(`/${n}`))!.data
    const get = (n: string) => files.find((f) => f.name.endsWith(`/${n}`))!.text
    const latin1 = (b: Uint8Array) => Array.from(b, (x) => String.fromCharCode(x)).join('')

    const cv = latin1(raw('CV_Jordan_Lee_Tailored.pdf') as Uint8Array)
    expect(cv.startsWith('%PDF-')).toBe(true)
    expect(cv).toContain('(Jordan Lee)')
    expect(cv).toContain('Marketing coordinator for social media')
    expect(get('CV_Jordan_Lee_Tailored.tex')).toContain('{\\LARGE\\bfseries Jordan Lee}')
    expect(get('CV_Jordan_Lee_Tailored.tex')).toContain('Marketing coordinator for social media and event planning.')

    const doc = readZip(raw('Outreach_Acme.docx') as Uint8Array).find((e) => e.name === 'word/document.xml')!.text
    for (const h of ['Referral email', 'LinkedIn connection note', 'LinkedIn message']) expect(doc).toContain(`<w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t xml:space="preserve">${h}</w:t>`)
    expect(doc).toContain(drafts.referralEmail.subject)
    expect(doc).toContain('Would you refer me?')
    expect(doc).toContain(drafts.linkedinMessage)
    const opdf = latin1(raw('Outreach_Acme.pdf') as Uint8Array)
    expect(opdf).toContain('(LINKEDIN CONNECTION NOTE)')
    expect(opdf).toContain('Referral request: Backend Engineer at Acme')

    const readme = get('README.txt')
    expect(readme).toContain(`ATS score: ${before.total} -> ${after.total} / 100`)
    expect(readme).toContain(`OA chance: ${pack.estimate.oa.low}-${pack.estimate.oa.high}% (${pack.estimate.oa.band})`)
    expect(readme).toContain('- summary: JD terminology')
    expect(readme).toContain('- SEO: Not in your resume.')
    expect(readme).toContain('Job link: https://jobs.example.com/1')
    expect(readme).toContain('Open the .tex in Overleaf: New Project → Upload Project, or paste into main.tex; compile with pdfLaTeX')
    expect(readme).not.toContain('Outreach drafts are not included')
  })

  it('without drafts it leaves the outreach files out and says so', () => {
    const r = strongReport()
    const pack = buildRolePack({ original: strongResume, tailored: strongResume, jd: backendJd, before: r, after: r, changes: [], gaps: [], generatedAt: NOW })
    const files = readZip(pack.bytes)
    expect(files.map((f) => f.name.split('/')[1])).toEqual(['CV_Priya_Raman_Tailored.pdf', 'CV_Priya_Raman_Tailored.tex', 'README.txt'])
    const readme = files.find((f) => f.name.endsWith('README.txt'))!.text
    expect(readme).toContain('Outreach drafts are not included')
    expect(readme).toContain('None: your original resume was kept.')
  })

  it('uses the user edits for the CV files', () => {
    const r = strongReport()
    const pack = buildRolePack({ original: strongResume, tailored: strongResume, jd: backendJd, before: r, after: r, changes: [], gaps: [], generatedAt: NOW, editedText: 'Priya Raman\n\nSUMMARY\nEdited by hand.' })
    const tex = readZip(pack.bytes).find((f) => f.name.endsWith('.tex'))!.text
    expect(tex).toContain('Edited by hand.')
    expect(tex).not.toContain('Northwind')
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
    const files = readZip(pack.bytes)
    expect(files.map((f) => f.name.split('/')[1])).toEqual(['CV_Jordan_Lee_Tailored.pdf', 'CV_Jordan_Lee_Tailored.tex', 'Outreach_Acme.docx', 'Outreach_Acme.pdf', 'README.txt'])
    expect(files.find((f) => f.name.endsWith('README.txt'))!.text).toContain(`ATS score: ${fixed.before} -> ${fixed.after} / 100`)
    expect(files.find((f) => f.name.endsWith('.tex'))!.text).toContain('email newsletters, event planning and budget tracking')
  })

  it('without a rewrite the pack uses the original resume and its gaps', async () => {
    const b = makeBackendFetch({ resumes: [{ text: WEAK_RESUME_TEXT, resume: weakResume }], jd: marketingJd })
    const state = await analyze(WEAK_RESUME_TEXT, 'JD', settings, { fetch: b.fetch, now: NOW })
    const pack = rolePack(state, null, null, { now: NOW })
    const readme = readZip(pack.bytes).find((f) => f.name.endsWith('README.txt'))!.text
    expect(readme).toContain(`ATS score: ${state.report.total} -> ${state.report.total} / 100`)
    expect(readme.split('HONEST GAPS')[1]).not.toContain('None found.')
    expect(readme).toContain('Outreach drafts are not included')
  })
})
