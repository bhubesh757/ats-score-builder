import { afterEach, describe, expect, it, vi } from 'vitest'
import {
  buildQuery, createJobRadarClient, JobRadarError, loadToken, saveToken, TOKEN_KEY, type JobRadarOptions,
} from '../src/jobradar/api'
import type { Settings } from '../src/jobradar/types'

/* ---------- fixtures ---------- */

const run = {
  id: 7, trigger: 'manual', status: 'success', startedAt: '2026-12-31T06:00:00Z', finishedAt: '2026-12-31T06:00:04Z',
  durationMs: 4200, fetched: 120, newJobs: 9, matched: 3, error: '',
}
const totals = { runs: 28, success: 24, partial: 3, failed: 1, interrupted: 0, skipped: 0 }
const status = {
  enabled: true, paused: false, schedulerRunning: true, schedule: { hours: [0, 6, 12, 18], timezone: 'Asia/Kolkata' },
  lastRun: run, lastSuccessAt: '2026-12-31T06:00:04Z', nextRunAt: '2026-12-31T12:30:00Z', activeRunId: null,
  alerts: [{ kind: 'source_unhealthy', message: 'lever failed 3 times', source: 'lever' }], totals,
  llm: { provider: 'gemini', model: 'gemini-3.8-flash' },
}
const job = {
  id: 'j1', company: 'Acme', title: 'SRE', location: 'Bengaluru', postedAt: null, score: 82, decision: 'match',
  rejectReason: '', reason: 'Matched Python', status: 'shortlisted', sources: ['greenhouse'],
  links: [{ source: 'greenhouse', url: 'https://boards.greenhouse.io/acme/1' }], matchedSkills: ['Python'],
  missingSkills: ['Kubernetes'], minExperience: 1, salary: '', closed: false, applyforgeJobId: null,
  firstSeenAt: '2026-12-30T00:00:00Z', lastSeenAt: '2026-12-31T00:00:00Z',
}
const jobDetail = {
  ...job, jdText: 'We need an SRE.',
  requirements: { mustHave: ['Python'], niceToHave: [], matched: ['Python'], gaps: ['Kubernetes'], minExperience: 1 },
  breakdown: { skills: 30, experience: 20, title: 15, domain: 10, company: 7 },
  events: [{ from: 'new', to: 'shortlisted', at: '2026-12-31T01:00:00Z' }],
}
const runDetail = {
  ...run,
  sources: [{ source: 'greenhouse', status: 'ok', fetched: 100, durationMs: 1200, errorCode: '', errorText: '' }],
  logs: [{ at: '2026-12-31T06:00:01Z', level: 'info', stage: 'fetch', source: 'greenhouse', message: 'ok' }],
  agents: [{ agent: 'triage', model: 'gemini', status: 'ok', itemsIn: 9, itemsOut: 3, llmCalls: 2, durationMs: 900, note: '' }],
}
const settings: Settings = {
  filters: {
    roles: ['SRE'], maxMinExperience: 2, stretchExperience: 3, locations: ['Bengaluru'], companiesAllow: [],
    companiesBlock: [], blockWords: ['campus only'], maxAgeDays: 14, skills: ['Python'], thresholds: { match: 70, review: 50 },
  },
  sources: {
    samples: { enabled: true }, greenhouse: ['acme'], lever: [], ashby: [],
    adzuna: { enabled: false, country: 'in', what: 'sre', where: '', maxDaysOld: 7, pages: 1 },
    gmail: { enabled: false, query: '' },
  },
  schedule: { hours: [0, 6, 12, 18], timezone: 'Asia/Kolkata' },
  llm: { maxCallsPerRun: 40, triageReview: true },
}

/* ---------- fake fetch ---------- */

interface Call { url: string; method: string; headers: Record<string, string>; body: unknown }

function fake(responseBody: unknown, statusCode = 200, raw?: string) {
  const calls: Call[] = []
  const fn = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    calls.push({
      url: String(input),
      method: init?.method ?? 'GET',
      headers: (init?.headers ?? {}) as Record<string, string>,
      body: typeof init?.body === 'string' ? JSON.parse(init.body) : init?.body,
    })
    return new Response(raw ?? (responseBody === undefined ? '' : JSON.stringify(responseBody)), { status: statusCode })
  })
  return { fetch: fn as unknown as typeof fetch, calls }
}

function client(body: unknown, statusCode = 200, extra: JobRadarOptions = {}) {
  const f = fake(body, statusCode)
  return { api: createJobRadarClient({ baseUrl: 'http://api.test', fetch: f.fetch, ...extra }), calls: f.calls }
}

const BASE = 'http://api.test/api/jobradar'

async function expectError(p: Promise<unknown>): Promise<JobRadarError> {
  try { await p } catch (e) { expect(e).toBeInstanceOf(JobRadarError); return e as JobRadarError }
  throw new Error('expected a JobRadarError')
}

/* ---------- endpoints ---------- */

describe('job radar client: endpoints', () => {
  it('GET /status parses the status', async () => {
    const { api, calls } = client(status)
    const s = await api.getStatus()
    expect(calls[0]).toMatchObject({ url: `${BASE}/status`, method: 'GET', body: undefined })
    expect(s.totals.runs).toBe(28)
    expect(s.lastRun?.id).toBe(7)
    expect(s.alerts[0].source).toBe('lever')
  })

  it('POST /pause sends {paused}', async () => {
    const { api, calls } = client({ ...status, paused: true })
    const s = await api.setPaused(true)
    expect(calls[0]).toMatchObject({ url: `${BASE}/pause`, method: 'POST', body: { paused: true } })
    expect(calls[0].headers['Content-Type']).toBe('application/json')
    expect(s.paused).toBe(true)
  })

  it('GET /jobs builds the query string and drops empty filters', async () => {
    const { api, calls } = client({ items: [job], total: 1, page: 2, pageSize: 50 })
    const r = await api.listJobs({ status: 'shortlisted', decision: '', minScore: 60, source: 'greenhouse', q: ' sre ', page: 2, pageSize: 50 })
    expect(calls[0].url).toBe(`${BASE}/jobs?status=shortlisted&minScore=60&source=greenhouse&q=sre&page=2&pageSize=50`)
    expect(calls[0].method).toBe('GET')
    expect(r.items[0].title).toBe('SRE')
  })

  it('GET /jobs with no filters has no query string', async () => {
    const { api, calls } = client({ items: [], total: 0, page: 1, pageSize: 50 })
    await api.listJobs()
    expect(calls[0].url).toBe(`${BASE}/jobs`)
  })

  it('GET /jobs keeps minScore 0', async () => {
    const { api, calls } = client({ items: [], total: 0, page: 1, pageSize: 50 })
    await api.listJobs({ minScore: 0 })
    expect(calls[0].url).toBe(`${BASE}/jobs?minScore=0`)
  })

  it('GET /jobs/{id} encodes the id', async () => {
    const { api, calls } = client(jobDetail)
    const j = await api.getJob('gh/1 2')
    expect(calls[0].url).toBe(`${BASE}/jobs/gh%2F1%202`)
    expect(j.breakdown.skills).toBe(30)
    expect(j.events).toHaveLength(1)
  })

  it('PATCH /jobs/{id} sends the new status', async () => {
    const { api, calls } = client({ ...jobDetail, status: 'sent_to_applyforge' })
    const j = await api.setJobStatus('j1', 'sent_to_applyforge')
    expect(calls[0]).toMatchObject({ url: `${BASE}/jobs/j1`, method: 'PATCH', body: { status: 'sent_to_applyforge' } })
    expect(j.status).toBe('sent_to_applyforge')
  })

  it('POST /jobs/{id}/applyforge has no body', async () => {
    const { api, calls } = client({ ok: true, applyforgeJobId: 'af-9', alreadySent: false })
    const r = await api.sendToApplyForge('j1')
    expect(calls[0]).toMatchObject({ url: `${BASE}/jobs/j1/applyforge`, method: 'POST', body: undefined })
    expect(calls[0].headers['Content-Type']).toBeUndefined()
    expect(r).toEqual({ ok: true, applyforgeJobId: 'af-9', alreadySent: false })
  })

  it('POST /jobs/paste sends url and text, and leaves out empty text', async () => {
    const a = client(jobDetail)
    await a.api.pasteJob('https://x.test/j', 'JD body')
    expect(a.calls[0]).toMatchObject({ url: `${BASE}/jobs/paste`, method: 'POST', body: { url: 'https://x.test/j', text: 'JD body' } })
    const b = client(jobDetail)
    await b.api.pasteJob('https://x.test/j', '  ')
    expect(b.calls[0].body).toEqual({ url: 'https://x.test/j' })
  })

  it('POST /jobs/check-links', async () => {
    const { api, calls } = client({ checked: 12, closed: 2 })
    expect(await api.checkLinks()).toEqual({ checked: 12, closed: 2 })
    expect(calls[0]).toMatchObject({ url: `${BASE}/jobs/check-links`, method: 'POST' })
  })

  it('GET /runs sends page and pageSize', async () => {
    const { api, calls } = client({ items: [run], total: 1, totals })
    const r = await api.listRuns(3, 20)
    expect(calls[0].url).toBe(`${BASE}/runs?page=3&pageSize=20`)
    expect(r.totals.success).toBe(24)
  })

  it('GET /runs defaults to page 1, 20 per page', async () => {
    const { api, calls } = client({ items: [], total: 0, totals })
    await api.listRuns()
    expect(calls[0].url).toBe(`${BASE}/runs?page=1&pageSize=20`)
  })

  it('GET /runs/{id} parses sources, logs and agents', async () => {
    const { api, calls } = client(runDetail)
    const r = await api.getRun(7)
    expect(calls[0].url).toBe(`${BASE}/runs/7`)
    expect(r.sources[0].source).toBe('greenhouse')
    expect(r.logs[0].level).toBe('info')
    expect(r.agents[0].llmCalls).toBe(2)
  })

  it('POST /runs accepts 202 {runId}', async () => {
    const { api, calls } = client({ runId: 8 }, 202)
    expect(await api.startRun()).toEqual({ runId: 8 })
    expect(calls[0]).toMatchObject({ url: `${BASE}/runs`, method: 'POST', body: undefined })
  })

  it('GET /settings and PUT /settings round-trip the whole object', async () => {
    const g = client(settings)
    expect(await g.api.getSettings()).toEqual(settings)
    expect(g.calls[0]).toMatchObject({ url: `${BASE}/settings`, method: 'GET' })
    const p = client(settings)
    await p.api.saveSettings(settings)
    expect(p.calls[0]).toMatchObject({ url: `${BASE}/settings`, method: 'PUT', body: settings })
  })

  it('POST /settings/preview wraps the filters', async () => {
    const { api, calls } = client({ total: 10, match: 3, review: 4, rejected: 3, changed: [{ id: 'j1', title: 'SRE', company: 'Acme', from: 'review', to: 'match' }] })
    const r = await api.previewFilters(settings.filters)
    expect(calls[0]).toMatchObject({ url: `${BASE}/settings/preview`, method: 'POST', body: { filters: settings.filters } })
    expect(r.changed[0].to).toBe('match')
  })

  it('GET /insights/skill-gaps sends limit', async () => {
    const { api, calls } = client({ items: [{ skill: 'Kubernetes', count: 5 }], basedOn: 12 })
    const r = await api.skillGaps(5)
    expect(calls[0].url).toBe(`${BASE}/insights/skill-gaps?limit=5`)
    expect(r.basedOn).toBe(12)
  })

  it('GET /insights/sources', async () => {
    const { api, calls } = client({ items: [{ source: 'lever', lastStatus: 'failed', consecutiveFailures: 3, consecutiveZero: 0, healthy: false, message: 'HTTP 500' }] })
    const r = await api.sourceHealth()
    expect(calls[0].url).toBe(`${BASE}/insights/sources`)
    expect(r.items[0].healthy).toBe(false)
  })

  it('GET /digest and POST /digest/mark-sent', async () => {
    const d = client({ since: null, count: 2, subject: '2 new jobs', text: 'a\nb', html: '<p>a</p>' })
    expect((await d.api.getDigest()).subject).toBe('2 new jobs')
    expect(d.calls[0]).toMatchObject({ url: `${BASE}/digest`, method: 'GET' })
    const m = client({ sentAt: '2026-12-31T07:00:00Z' })
    expect(await m.api.markDigestSent()).toEqual({ sentAt: '2026-12-31T07:00:00Z' })
    expect(m.calls[0]).toMatchObject({ url: `${BASE}/digest/mark-sent`, method: 'POST' })
  })

  it('POST /profile/from-resume sends resumeText', async () => {
    const { api, calls } = client({ skills: ['Python', 'MCP'], years: 1 })
    const r = await api.profileFromResume('my resume')
    expect(calls[0]).toMatchObject({ url: `${BASE}/profile/from-resume`, method: 'POST', body: { resumeText: 'my resume' } })
    expect(r).toEqual({ skills: ['Python', 'MCP'], years: 1 })
  })

  it('uses API_BASE (empty in tests) when no baseUrl is given', async () => {
    const f = fake(status)
    await createJobRadarClient({ fetch: f.fetch }).getStatus()
    expect(f.calls[0].url).toBe('/api/jobradar/status')
  })
})

/* ---------- auth header ---------- */

describe('job radar client: auth header', () => {
  it('sends Authorization: Bearer only when a token is set', async () => {
    const withToken = client(status, 200, { token: 'secret-1' })
    await withToken.api.getStatus()
    expect(withToken.calls[0].headers.Authorization).toBe('Bearer secret-1')

    const without = client(status)
    await without.api.getStatus()
    expect(without.calls[0].headers.Authorization).toBeUndefined()
  })

  it('treats a blank token as no token', async () => {
    const { api, calls } = client(status, 200, { token: '   ' })
    await api.getStatus()
    expect(calls[0].headers.Authorization).toBeUndefined()
  })

  it('sends the token on writes too', async () => {
    const { api, calls } = client({ runId: 1 }, 202, { token: 't' })
    await api.startRun()
    expect(calls[0].headers.Authorization).toBe('Bearer t')
  })
})

/* ---------- errors ---------- */

describe('job radar client: errors', () => {
  it('maps a 409 conflict body', async () => {
    const { api } = client({ error: { kind: 'conflict', message: 'A run is already active.' } }, 409)
    const e = await expectError(api.startRun())
    expect(e).toMatchObject({ kind: 'conflict', message: 'A run is already active.', status: 409 })
  })

  it('maps a 401 auth body', async () => {
    const { api } = client({ error: { kind: 'auth', message: 'Token required.' } }, 401)
    const e = await expectError(api.getStatus())
    expect(e).toMatchObject({ kind: 'auth', status: 401, message: 'Token required.' })
  })

  it('maps a 404 not_found body (Job Radar disabled)', async () => {
    const { api } = client({ error: { kind: 'not_found', message: 'Job Radar is disabled.' } }, 404)
    const e = await expectError(api.getStatus())
    expect(e).toMatchObject({ kind: 'not_found', status: 404 })
  })

  it('maps a 502 network body from ApplyForge', async () => {
    const { api } = client({ error: { kind: 'network', message: 'ApplyForge unreachable' } }, 502)
    const e = await expectError(api.sendToApplyForge('j1'))
    expect(e).toMatchObject({ kind: 'network', status: 502 })
  })

  it('falls back to a kind from the status code when the body is not JSON', async () => {
    const f = fake(undefined, 409, '<html>conflict</html>')
    const e = await expectError(createJobRadarClient({ fetch: f.fetch }).setJobStatus('j1', 'offer'))
    expect(e.kind).toBe('conflict')
    expect(e.status).toBe(409)
    expect(e.message).toContain('409')
  })

  it('falls back to auth / not_found / server by status', async () => {
    expect((await expectError(client(undefined, 401).api.getStatus())).kind).toBe('auth')
    expect((await expectError(client(undefined, 404).api.getStatus())).kind).toBe('not_found')
    expect((await expectError(client({}, 500).api.getStatus())).kind).toBe('server')
  })

  it('maps a thrown fetch to kind network with status 0', async () => {
    const failing = (async () => { throw new TypeError('Failed to fetch') }) as unknown as typeof fetch
    const e = await expectError(createJobRadarClient({ fetch: failing }).getStatus())
    expect(e).toMatchObject({ kind: 'network', status: 0 })
  })

  it('maps a response that fails the schema to invalid_response', async () => {
    const { api } = client({ ...status, totals: undefined })
    const e = await expectError(api.getStatus())
    expect(e).toMatchObject({ kind: 'invalid_response', status: 200 })
  })

  it('rejects an unknown job status in a list as invalid_response', async () => {
    const { api } = client({ items: [{ ...job, status: 'ghosted' }], total: 1, page: 1, pageSize: 50 })
    expect((await expectError(api.listJobs())).kind).toBe('invalid_response')
  })

  it('treats an empty 200 body as invalid_response', async () => {
    const f = fake(undefined, 200, '')
    expect((await expectError(createJobRadarClient({ fetch: f.fetch }).checkLinks())).kind).toBe('invalid_response')
  })
})

/* ---------- lenient parsing ---------- */

describe('job radar schemas', () => {
  it('fills nullable strings and lists with defaults', async () => {
    const { api } = client({ ...jobDetail, salary: null, rejectReason: null, links: null, events: undefined, applyforgeJobId: undefined })
    const j = await api.getJob('j1')
    expect(j.salary).toBe('')
    expect(j.rejectReason).toBe('')
    expect(j.links).toEqual([])
    expect(j.events).toEqual([])
    expect(j.applyforgeJobId).toBeNull()
  })
})

/* ---------- query + token helpers ---------- */

describe('buildQuery', () => {
  it('skips undefined, null, empty and non-finite values', () => {
    expect(buildQuery({ a: 'x', b: '', c: null, d: undefined, e: Number.NaN, f: 0 })).toBe('?a=x&f=0')
    expect(buildQuery({})).toBe('')
  })
  it('url-encodes values', () => {
    expect(buildQuery({ q: 'C++ & Go' })).toBe('?q=C%2B%2B+%26+Go')
  })
})

describe('token storage', () => {
  afterEach(() => { vi.unstubAllGlobals() })

  it('returns "" and does not throw when there is no localStorage', () => {
    vi.stubGlobal('localStorage', undefined)
    expect(loadToken()).toBe('')
    expect(() => saveToken('x')).not.toThrow()
  })

  it('saves, loads and removes the token under jobradar.token', () => {
    const store = new Map<string, string>()
    vi.stubGlobal('localStorage', {
      getItem: (k: string) => store.get(k) ?? null,
      setItem: (k: string, v: string) => { store.set(k, v) },
      removeItem: (k: string) => { store.delete(k) },
    })
    saveToken('  abc  ')
    expect(store.get(TOKEN_KEY)).toBe('abc')
    expect(TOKEN_KEY).toBe('jobradar.token')
    expect(loadToken()).toBe('abc')
    saveToken('')
    expect(store.has(TOKEN_KEY)).toBe(false)
    expect(loadToken()).toBe('')
  })

  it('survives a localStorage that throws', () => {
    vi.stubGlobal('localStorage', {
      getItem: () => { throw new Error('denied') },
      setItem: () => { throw new Error('denied') },
      removeItem: () => { throw new Error('denied') },
    })
    expect(loadToken()).toBe('')
    expect(() => saveToken('x')).not.toThrow()
  })
})

import { cleanToken } from '../src/jobradar/api'

describe('cleanToken', () => {
  it('keeps only the token from a pasted env line, quotes or Bearer prefix', () => {
    expect(cleanToken('  abc123  ')).toBe('abc123')
    expect(cleanToken('JOBRADAR_TOKEN=abc123\n')).toBe('abc123')
    expect(cleanToken('export JOBRADAR_TOKEN="abc123"')).toBe('abc123')
    expect(cleanToken("Bearer abc123")).toBe('abc123')
  })
})
