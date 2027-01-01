import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it, vi } from 'vitest'
import { AnalyzeResultSchema } from '../src/ai/schemas'
import { createJobRadarClient } from '../src/jobradar/api'
import { FitCheck, FitResultView, fitVerdict, runFit, toAnalysis, type FitResume } from '../src/jobradar/fit'
import { scoreResume } from '../src/score/scorer'

const body = {
  jobId: 'j1', jdText: 'We need an SRE with Python and Kubernetes.',
  ...AnalyzeResultSchema.parse({
    resume: { name: 'A B', experience: [{ title: 'SRE', company: 'X', start: '2024', end: 'Present', bullets: ['Automated deploys with Python, cutting release time by 40%'] }] },
    jd: { title: 'SRE', mustHave: ['Python', 'Kubernetes'] },
    fit: { items: [{ requirement: 'Python scripting', status: 'met' }, { requirement: 'Kubernetes operations', status: 'not_met' }], titleDomainRelevance: 0.8 },
  }),
}
const resume: FitResume = { text: 'A B\nSRE\nPython', name: 'cv.pdf', isSample: false, target: 80 }
const links = [{ source: 'naukri', url: 'https://www.naukri.com/job/2' }]
const noop = () => {}
const actions = { onTailor: noop, onOpenReport: noop, onUpload: noop, onOpenPreferences: noop }
const clientFor = (status: number, json: unknown) => {
  const fetch = vi.fn(async (_u: RequestInfo | URL, _i?: RequestInit) => new Response(JSON.stringify(json), { status }))
  return { fetch, client: createJobRadarClient({ fetch, baseUrl: 'http://x' }) }
}
const render = (jobId: string, r: FitResume, client = createJobRadarClient()) =>
  renderToStaticMarkup(createElement(FitCheck, { jobId, hasJd: true, links, resume: r, client, ...actions }))

describe('fit check', () => {
  it('asks for a resume instead of checking the built-in sample', () => {
    const html = render('sample-guard', { ...resume, isSample: true })
    expect(html).toContain('Upload your resume in Resume match first')
    expect(html).toContain('Go to Resume match')
    expect(html).not.toContain('>Check fit<')
    expect(render('empty', { ...resume, text: ' ' })).toContain('Upload your resume')
  })

  it('posts the resume and shows the same score the ATS scorer gives', async () => {
    const { fetch, client } = clientFor(200, body)
    const entry = await runFit(client, 'j1', resume.text)
    expect(fetch.mock.calls[0][0]).toBe('http://x/api/jobradar/jobs/j1/fit')
    expect(JSON.parse(String(fetch.mock.calls[0][1]?.body))).toEqual({ resumeText: resume.text })
    const expected = scoreResume({ resume: body.resume, jd: body.jd, fit: body.fit, rawText: resume.text }).total
    expect(entry.analysis?.report.total).toBe(expected)
    const html = render('j1', resume, client)
    expect(html).toContain(`>${expected}</span>`)
    expect(html).toContain(fitVerdict(expected, 80).label)
    expect(html).toContain('Python scripting')
    expect(html).toContain('Kubernetes operations')
    expect(html).toContain('Apply on Naukri')
    expect(html).toContain('Open full ATS report')
    expect(html).toContain('Check again')
  })

  it('says to add an API key on 503', async () => {
    const { client } = clientFor(503, { error: { kind: 'not_configured', message: 'no key' } })
    await runFit(client, 'no-key', resume.text)
    const html = render('no-key', resume, client)
    expect(html).toContain('Add an API key in Preferences')
    expect(html).toContain('Open Preferences')
  })

  it('flags a result made for an older resume', () => {
    const html = renderToStaticMarkup(createElement(FitResultView, { analysis: toAnalysis('old', body), resume, links, ...actions }))
    expect(html).toContain('resume has changed')
  })

  it('uses the Resume match cut-offs', () => {
    expect([85, 80, 79, 60, 59].map((n) => fitVerdict(n, 80).label)).toEqual(['Strong fit', 'Strong fit', 'Possible fit', 'Possible fit', 'Weak fit'])
  })
})

describe('review fixes', () => {
  it('sends the Preferences provider and key with Check fit, like Resume match', async () => {
    const seen: RequestInit[] = []
    const fetchMock = (async (_u: string, init: RequestInit) => { seen.push(init); return new Response('{"error":{"kind":"server","message":"x"}}', { status: 500 }) }) as unknown as typeof fetch
    const c = createJobRadarClient({ fetch: fetchMock, baseUrl: 'http://x' })
    await c.checkFit('j1', 'resume', { provider: 'gemini', apiKey: ' k3y ', model: 'gemini-3-flash-preview' }).catch(() => undefined)
    const h = seen[0].headers as Record<string, string>
    expect(h['X-LLM-Provider']).toBe('gemini')
    expect(h['X-LLM-Key']).toBe('k3y')
    expect(h['X-Workspace']).toBeTruthy()
    expect(JSON.parse(String(seen[0].body))).toEqual({ resumeText: 'resume', model: 'gemini-3-flash-preview' })
  })
})
