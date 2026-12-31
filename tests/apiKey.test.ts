import { describe, expect, it } from 'vitest'
import { ApiError, apiTestKey } from '../src/api/client'
import { analyze } from '../src/pipeline'

const KEY = 'sk-or-v1-test-not-real'

function recorder(status = 200, body: unknown = { ok: true, provider: 'openrouter', model: 'google/gemini-3.8-flash', keySource: 'user', latencyMs: 12 }) {
  const calls: { url: string; headers: Record<string, string>; body: Record<string, unknown> }[] = []
  const f = (async (url: string, init: RequestInit) => {
    calls.push({ url, headers: init.headers as Record<string, string>, body: JSON.parse(String(init.body)) })
    return new Response(JSON.stringify(body), { status })
  }) as unknown as typeof fetch
  return { f, calls }
}

describe('user API key', () => {
  it('apiTestKey sends the key in X-LLM-Key, never in the body, and returns the result', async () => {
    const { f, calls } = recorder()
    const r = await apiTestKey({ fetch: f, baseUrl: '', model: 'gemini-3.8-flash', apiKey: `  ${KEY} ` })
    expect(r.ok).toBe(true)
    expect(calls[0].url).toBe('/api/llm/test')
    expect(calls[0].headers['X-LLM-Key']).toBe(KEY)
    expect(JSON.stringify(calls[0].body)).not.toContain(KEY)
  })

  it('sends no key header when no key is set', async () => {
    const { f, calls } = recorder()
    await apiTestKey({ fetch: f, baseUrl: '', apiKey: '' })
    expect(calls[0].headers['X-LLM-Key']).toBeUndefined()
  })

  it('a rejected key surfaces as an auth ApiError', async () => {
    const { f } = recorder(502, { error: { kind: 'auth', message: 'The AI provider rejected the API key.' } })
    await expect(apiTestKey({ fetch: f, baseUrl: '', apiKey: KEY })).rejects.toMatchObject({ kind: 'auth' })
    await expect(apiTestKey({ fetch: f, baseUrl: '', apiKey: KEY })).rejects.toBeInstanceOf(ApiError)
  })

  it('the pipeline passes the saved key on every AI call', async () => {
    const { f, calls } = recorder(500, { error: { kind: 'server', message: 'x' } })
    await expect(analyze('resume', 'jd', { model: 'gemini-3.8-flash', target: 80, apiKey: KEY }, { fetch: f, baseUrl: '' })).rejects.toBeInstanceOf(ApiError)
    expect(calls[0].url).toBe('/api/analyze')
    expect(calls[0].headers['X-LLM-Key']).toBe(KEY)
  })
})
