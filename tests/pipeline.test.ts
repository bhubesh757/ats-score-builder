import { describe, expect, it } from 'vitest'
import type { Resume, RewriteResult } from '../src/ai/schemas'
import { ApiError } from '../src/api/client'
import { analyze, fix, type AnalysisState } from '../src/pipeline'
import { makeBackendFetch } from './fixtures/backendMock'
import { STRONG_RESUME_TEXT, WEAK_RESUME_TEXT, backendJd, marketingJd, strongResume, weakResume } from './fixtures/resume'

/** End to end through the browser code: the Python backend is mocked at the HTTP layer; nothing leaves the test process. */
const settings = { model: 'gemini-3.8-flash', target: 80 }
const now = new Date('2026-12-20T12:00:00Z')
const JD_TEXT_MARKETING = 'Marketing Manager. Must have social media, event planning, budget tracking and Google Analytics.'
const JD_TEXT_BACKEND = 'Backend Engineer, 5+ years. Python, AWS, Docker, REST APIs and PostgreSQL required.'

/** The rewrite the model would plausibly return for the weak resume: rephrased, reordered, no new facts. */
function honestRewrite(): Resume {
  const r = structuredClone(weakResume)
  r.summary = 'Marketing coordinator who runs social media, email newsletters, event planning and budget tracking for retail and media clients.'
  r.experience[0].bullets = [
    'Event planning: organised events and vendor meetings for Lakeside Retail',
    'Ran social media posts and email newsletters for Lakeside Retail',
    'Budget tracking: used Excel to track budgets and sales reports',
  ]
  return r
}
const ok = (resume: Resume): RewriteResult => ({ resume, changes: [{ field: 'summary', before: 'old', after: 'new', reason: 'JD terminology' }], guard: { ok: true, violations: [] } })

describe('AI is involved when the ATS score is low (end to end, mocked backend)', () => {
  it('analyze() on a weak resume makes one /api/analyze call, scores locally and lands below 80', async () => {
    const b = makeBackendFetch({ resumes: [{ text: WEAK_RESUME_TEXT, resume: weakResume }], jd: marketingJd })
    const state = await analyze(WEAK_RESUME_TEXT, JD_TEXT_MARKETING, settings, { fetch: b.fetch, baseUrl: '', now })
    expect(state.report.total).toBeLessThan(80)
    expect(b.count('/api/analyze')).toBe(1)
    expect(b.count('/api/fix/rewrite')).toBe(0)
    expect(b.calls[0].path).toBe('/api/analyze')
    expect(b.calls[0].body).toMatchObject({ resumeText: WEAK_RESUME_TEXT, jdText: JD_TEXT_MARKETING, model: 'gemini-3.8-flash' })
  })

  it('sends no API key when none is set (only the workspace id)', async () => {
    const b = makeBackendFetch({ resumes: [{ text: WEAK_RESUME_TEXT, resume: weakResume }], jd: marketingJd, rewrite: () => ok(honestRewrite()) })
    const state = await analyze(WEAK_RESUME_TEXT, JD_TEXT_MARKETING, settings, { fetch: b.fetch, now })
    await fix(state, [], settings, undefined, { fetch: b.fetch, now })
    for (const c of b.calls) {
      expect(Object.keys(c.headers).map((h) => h.toLowerCase())).toEqual(['content-type', 'x-workspace'])
      expect(JSON.stringify(c.body).toLowerCase()).not.toMatch(/apikey|api_key|x-goog/)
    }
  })

  it('fix() on a weak resume calls /api/fix/rewrite, re-scores locally and the score rises', async () => {
    const b = makeBackendFetch({
      resumes: [{ text: WEAK_RESUME_TEXT, resume: weakResume }],
      jd: marketingJd,
      rewrite: () => ok(honestRewrite()),
    })
    const state: AnalysisState = await analyze(WEAK_RESUME_TEXT, JD_TEXT_MARKETING, settings, { fetch: b.fetch, now })
    const result = await fix(state, ['Excel'], settings, undefined, { fetch: b.fetch, now })

    expect(b.count('/api/fix/rewrite')).toBeGreaterThanOrEqual(1)
    expect(b.count('/api/requirements/fit')).toBeGreaterThanOrEqual(1) // re-score asks the server for P3
    expect(result.error).toBeUndefined()
    expect(result.before).toBe(state.report.total)
    expect(result.after).toBeGreaterThan(result.before)

    const sent = b.calls.find((c) => c.path.endsWith('/api/fix/rewrite'))!.body
    expect(sent.original).toEqual(weakResume)
    expect(sent.tickedSkills).toEqual(['Excel'])
    expect(sent.report.missingKeywords.some((m: { term: string; evidenceInResume: boolean }) => m.term === 'Google Analytics' && m.evidenceInResume === false)).toBe(true)
    expect(sent.model).toBe('gemini-3.8-flash')
  })

  it('a server-side guard failure keeps the original resume and surfaces an error', async () => {
    const b = makeBackendFetch({
      resumes: [{ text: WEAK_RESUME_TEXT, resume: weakResume }],
      jd: marketingJd,
      rewrite: () => ({ resume: weakResume, changes: [], guard: { ok: false, violations: ['New number not in the original resume: 40'] } }),
    })
    const state = await analyze(WEAK_RESUME_TEXT, JD_TEXT_MARKETING, settings, { fetch: b.fetch, now })
    const result = await fix(state, [], settings, undefined, { fetch: b.fetch, now })
    expect(result.stopReason).toBe('guard_failed')
    expect(result.error).toMatch(/New number/)
    expect(result.resume).toEqual(weakResume)
    expect(result.after).toBe(result.before)
  })

  it('a strong resume scores at least 80 after analyze(), and fix() never calls /api/fix/rewrite', async () => {
    const b = makeBackendFetch({
      resumes: [{ text: STRONG_RESUME_TEXT, resume: strongResume }],
      jd: backendJd,
      rewrite: () => { throw new Error('rewrite must not be called for a strong resume') },
    })
    const state = await analyze(STRONG_RESUME_TEXT, JD_TEXT_BACKEND, settings, { fetch: b.fetch, now })
    expect(state.report.total).toBeGreaterThanOrEqual(80)
    const result = await fix(state, [], settings, undefined, { fetch: b.fetch, now })
    expect(result.stopReason).toBe('already_at_target')
    expect(result.before).toBe(result.after)
    expect(b.count('/api/fix/rewrite')).toBe(0)
  })
})

describe('backend errors reach the UI as ApiError', () => {
  const failing = (status: number, body: unknown) =>
    (async () => new Response(JSON.stringify(body), { status })) as unknown as typeof fetch

  it('maps the {error:{kind,message}} body', async () => {
    const f = failing(502, { error: { kind: 'auth', message: "The server's Gemini API key is invalid or not permitted." } })
    await expect(analyze('r', 'j', settings, { fetch: f })).rejects.toMatchObject({ name: 'ApiError', kind: 'auth', status: 502, message: expect.stringMatching(/not permitted/) })
  })

  it('maps no_key (503) and a plain-text 500', async () => {
    await expect(analyze('r', 'j', settings, { fetch: failing(503, { error: { kind: 'no_key', message: 'Server is not configured' } }) })).rejects.toMatchObject({ kind: 'no_key' })
    const text = (async () => new Response('Internal Server Error', { status: 500 })) as unknown as typeof fetch
    await expect(analyze('r', 'j', settings, { fetch: text })).rejects.toMatchObject({ kind: 'server', status: 500 })
  })

  it('maps a network failure and a malformed 200', async () => {
    const down = (async () => { throw new TypeError('Failed to fetch') }) as unknown as typeof fetch
    await expect(analyze('r', 'j', settings, { fetch: down })).rejects.toBeInstanceOf(ApiError)
    await expect(analyze('r', 'j', settings, { fetch: down })).rejects.toMatchObject({ kind: 'network' })
    const junk = (async () => new Response('{"resume": 5}', { status: 200 })) as unknown as typeof fetch
    await expect(analyze('r', 'j', settings, { fetch: junk })).rejects.toMatchObject({ kind: 'invalid_response' })
  })
})
