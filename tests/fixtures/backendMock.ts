import type { JD, Outreach, Resume, RewriteResult } from '../../src/ai/schemas'

export interface MockCall { path: string; headers: Record<string, string>; body: Record<string, any> }

const json = (payload: unknown, status = 200) =>
  new Response(JSON.stringify(payload), { status, headers: { 'Content-Type': 'application/json' } })

/**
 * A fetch mock standing in for the Python backend (Gemini is never reached).
 * - POST /api/analyze          -> the resume whose text matches, the JD, and a fit computed like the real P3 would.
 * - POST /api/requirements/fit -> "met" when the resume JSON mentions the must-have, else "not_met".
 * - POST /api/fix/rewrite      -> `rewrite(body, n)` (the server-side guard result is part of its return value).
 * - POST /api/outreach         -> `outreach(body)`.
 */
export function makeBackendFetch(opts: {
  resumes: { text: string; resume: Resume }[]
  jd: JD
  rewrite?: (body: Record<string, any>, n: number) => RewriteResult
  titleDomainRelevance?: number
  outreach?: (body: Record<string, any>) => Outreach
}) {
  const calls: MockCall[] = []
  let rewrites = 0
  const fit = (resume: Resume) => {
    const hay = JSON.stringify(resume).toLowerCase()
    return {
      items: opts.jd.mustHave.map((r) => ({ requirement: r, status: hay.includes(r.toLowerCase()) ? 'met' : 'not_met', evidence: null })),
      titleDomainRelevance: opts.titleDomainRelevance ?? 0.5,
      notes: '',
    }
  }
  const fetchMock = async (input: string | URL | Request, init?: RequestInit) => {
    const path = String(input)
    const body = JSON.parse(String(init?.body ?? '{}')) as Record<string, any>
    const headers = Object.fromEntries(Object.entries((init?.headers ?? {}) as Record<string, string>))
    calls.push({ path, headers, body })
    if (path.endsWith('/api/analyze')) {
      const hit = opts.resumes.find((r) => body.resumeText.includes(r.text))
      if (!hit) return json({ error: { kind: 'bad_request', message: 'mock: unknown resume text' } }, 422)
      return json({ resume: hit.resume, jd: opts.jd, fit: fit(hit.resume) })
    }
    if (path.endsWith('/api/requirements/fit')) return json(fit(body.resume))
    if (path.endsWith('/api/fix/rewrite')) {
      rewrites++
      if (!opts.rewrite) return json({ error: { kind: 'server', message: 'mock: rewrite not configured' } }, 500)
      return json(opts.rewrite(body, rewrites))
    }
    if (path.endsWith('/api/outreach')) {
      if (!opts.outreach) return json({ error: { kind: 'server', message: 'mock: outreach not configured' } }, 500)
      return json(opts.outreach(body))
    }
    return json({ error: { kind: 'not_found', message: 'no such route' } }, 404)
  }
  return {
    fetch: fetchMock as unknown as typeof fetch,
    calls,
    count: (suffix: string) => calls.filter((c) => c.path.endsWith(suffix)).length,
  }
}
