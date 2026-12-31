import { describe, expect, it } from 'vitest'
import {
  BUILTIN_PROVIDERS, apiGetSettings, apiProviderModels, apiProviders, apiPutSettings, apiTestKey, savedKeys,
} from '../src/api/client'
import { analyze, fix } from '../src/pipeline'
import { filterModels, groupModels, modelForProvider, providerOptionLabel, settingsUpdate } from '../src/lib/providers'
import { loadSettings, migrateModel } from '../src/lib/storage'
import { makeBackendFetch } from './fixtures/backendMock'
import { NOW, WEAK_RESUME_TEXT, marketingJd, weakResume } from './fixtures/resume'

type Call = { url: string; method: string; headers: Record<string, string>; body: any }

function server(routes: Record<string, (c: Call) => [number, unknown]>) {
  const calls: Call[] = []
  const f = (async (url: string, init: RequestInit) => {
    const c: Call = { url, method: init.method ?? 'GET', headers: init.headers as Record<string, string>, body: init.body ? JSON.parse(String(init.body)) : undefined }
    calls.push(c)
    const route = routes[`${c.method} ${url}`]
    if (!route) return new Response(JSON.stringify({ error: { kind: 'not_found', message: 'no route' } }), { status: 404 })
    const [status, body] = route(c)
    return new Response(JSON.stringify(body), { status })
  }) as unknown as typeof fetch
  return { f, calls }
}

const catalog = {
  defaultProvider: 'gemini',
  providers: [
    { id: 'openrouter', label: 'OpenRouter', kind: 'openai_compat', keyUrl: 'https://openrouter.ai/keys', keyPrefix: 'sk-or-v1-', defaultModel: 'google/gemini-3.8-flash', models: [{ id: 'google/gemini-3.8-flash', label: 'Gemini 3.8 Flash' }], needsKey: true, serverKey: true },
    { id: 'gemini', label: 'Google Gemini', kind: 'gemini', keyUrl: 'https://aistudio.google.com/apikey', keyPrefix: 'AIza', defaultModel: 'gemini-3.8-flash', models: [{ id: 'gemini-3.8-flash', label: 'Gemini 3.8 Flash' }], needsKey: true, serverKey: false },
    { id: 'ollama', label: 'Ollama', kind: 'openai_compat', keyUrl: null, keyPrefix: null, defaultModel: 'llama3', models: [], needsKey: false, serverKey: false },
  ],
}

describe('X-LLM-Provider threading', () => {
  it('apiTestKey sends the provider header and the provider-native model in the body', async () => {
    const { f, calls } = server({ 'POST /api/llm/test': () => [200, { ok: true, provider: 'gemini', model: 'gemini-3.8-flash', keySource: 'saved', latencyMs: 9 }] })
    const r = await apiTestKey({ fetch: f, baseUrl: '', provider: 'gemini', model: 'gemini-3.8-flash' })
    expect(r.keySource).toBe('saved')
    expect(calls[0].headers['X-LLM-Provider']).toBe('gemini')
    expect(calls[0].body.model).toBe('gemini-3.8-flash')
    expect(calls[0].headers['X-LLM-Key']).toBeUndefined()
  })

  it('analyze and every fix call carry the provider and key', async () => {
    const b = makeBackendFetch({
      resumes: [{ text: WEAK_RESUME_TEXT, resume: weakResume }], jd: marketingJd,
      rewrite: (body) => ({ resume: body.resume, changes: [], guard: { ok: true, violations: [] } }),
    })
    const settings = { provider: 'anthropic', model: 'claude-sonnet-4-5', target: 99, apiKey: 'sk-ant-test' }
    const state = await analyze(WEAK_RESUME_TEXT, 'JD', settings, { fetch: b.fetch, now: NOW })
    await fix(state, [], settings, undefined, { fetch: b.fetch, now: NOW })
    expect(b.count('/api/fix/rewrite')).toBeGreaterThan(0)
    for (const c of b.calls) {
      expect(c.headers['X-LLM-Provider']).toBe('anthropic')
      expect(c.headers['X-LLM-Key']).toBe('sk-ant-test')
      expect(c.body.model).toBe('claude-sonnet-4-5')
    }
  })

  it('omits the header when no provider is chosen (server default)', async () => {
    const { f, calls } = server({ 'POST /api/llm/test': () => [200, { ok: true, provider: 'openrouter', model: 'm', keySource: 'server', latencyMs: 1 }] })
    await apiTestKey({ fetch: f, baseUrl: '' })
    expect(calls[0].headers['X-LLM-Provider']).toBeUndefined()
  })
})

describe('provider catalog and models', () => {
  it('reads /api/providers and keeps the default provider', async () => {
    const { f, calls } = server({ 'GET /api/providers': () => [200, catalog] })
    const c = await apiProviders({ fetch: f, baseUrl: '' })
    expect(c.source).toBe('server')
    expect(c.defaultProvider).toBe('gemini')
    expect(c.providers.map((p) => p.id)).toEqual(['openrouter', 'gemini', 'ollama'])
    expect(c.providers[2]).toMatchObject({ needsKey: false, keyUrl: '', keyPrefix: '' })
    expect(calls[0].headers['X-LLM-Key']).toBeUndefined()
  })

  it('falls back to the built-in list when the call fails or the body is wrong', async () => {
    const cases: Record<string, (c: Call) => [number, unknown]>[] = [{}, { 'GET /api/providers': () => [200, { nope: 1 }] }]
    for (const routes of cases) {
      const c = await apiProviders({ fetch: server(routes).f, baseUrl: '' })
      expect(c.source).toBe('builtin')
      expect(c.providers).toBe(BUILTIN_PROVIDERS)
      expect(c.defaultProvider).toBe('openrouter')
    }
    const failing = (async () => { throw new TypeError('offline') }) as unknown as typeof fetch
    expect((await apiProviders({ fetch: failing, baseUrl: '' })).source).toBe('builtin')
  })

  it('the built-in list covers the main providers and never names the Gemini host', () => {
    expect(BUILTIN_PROVIDERS.map((p) => p.id)).toEqual(['openrouter', 'gemini', 'openai', 'anthropic', 'groq', 'mistral', 'deepseek', 'xai', 'together'])
    for (const p of BUILTIN_PROVIDERS) expect(p.models.map((m) => m.id)).toContain(p.defaultModel)
    expect(JSON.stringify(BUILTIN_PROVIDERS)).not.toMatch(/generativelanguage/)
  })

  it('fetches a provider model list with the typed key and the provider header', async () => {
    const { f, calls } = server({ 'GET /api/providers/openrouter/models': () => [200, { models: [{ id: 'anthropic/claude-x', label: 'Claude X' }], source: 'live' }] })
    const r = await apiProviderModels('openrouter', { fetch: f, baseUrl: '', apiKey: 'sk-or-v1-abc' })
    expect(r).toEqual({ models: [{ id: 'anthropic/claude-x', label: 'Claude X' }], source: 'live' })
    expect(calls[0].headers['X-LLM-Key']).toBe('sk-or-v1-abc')
    expect(calls[0].headers['X-LLM-Provider']).toBe('openrouter')
    expect(calls[0].headers['X-Workspace']).toBeTruthy()
    await expect(apiProviderModels('nope', { fetch: f, baseUrl: '' })).rejects.toMatchObject({ kind: 'not_found' })
  })

  it('groups OpenRouter ids by vendor, filters, and picks the model for a provider', () => {
    const ms = [{ id: 'google/gemini-3.8-flash', label: 'Gemini' }, { id: 'anthropic/claude-x', label: 'Claude' }, { id: 'google/gemma', label: 'Gemma' }, { id: 'openrouter/auto', label: 'Auto' }]
    expect(groupModels(ms).map((g) => [g.label, g.models.length])).toEqual([['Google', 2], ['Anthropic', 1], ['Openrouter', 1]])
    expect(groupModels([{ id: 'gpt-x', label: '' }])).toEqual([{ label: '', models: [{ id: 'gpt-x', label: '' }] }])
    expect(filterModels(ms, 'claude').map((m) => m.id)).toEqual(['anthropic/claude-x'])
    expect(filterModels(ms, 'claude', 'google/gemma').map((m) => m.id)).toEqual(['anthropic/claude-x', 'google/gemma'])
    const [or, gem] = catalog.providers as any
    expect(modelForProvider(gem, { provider: 'openrouter', model: 'google/x' })).toBe('gemini-3.8-flash')
    expect(modelForProvider(or, { provider: 'openrouter', model: 'google/x' })).toBe('google/x')
  })

  it('labels providers with their key state', () => {
    const [or, gem, oll] = BUILTIN_PROVIDERS.slice(0, 2).concat([{ ...BUILTIN_PROVIDERS[0], label: 'Ollama', needsKey: false }])
    expect(providerOptionLabel(or, { hasKey: true, keyHint: '…abcd' })).toBe('OpenRouter · key saved …abcd')
    expect(providerOptionLabel({ ...gem, serverKey: true }, undefined)).toBe('Google Gemini · server key')
    expect(providerOptionLabel(gem, undefined)).toBe('Google Gemini · needs your key')
    expect(providerOptionLabel(gem, undefined, 'AIzaXYZ1234')).toBe('Google Gemini · key saved in this browser …1234')
    expect(providerOptionLabel(oll, undefined)).toBe('Ollama · no key needed')
  })
})

describe('settings with per-provider keys', () => {
  it('PUT sends provider, model, target and the typed key only for that provider', async () => {
    const saved = { provider: 'gemini', model: 'gemini-3.8-flash', target: 85, keys: { gemini: { hasKey: true, keyHint: '…1234' }, openrouter: { hasKey: true, keyHint: '…abcd' } }, hasKey: true, keyHint: '…1234' }
    const { f, calls } = server({ 'PUT /api/settings': () => [200, saved] })
    const st = await apiPutSettings(settingsUpdate({ provider: 'gemini', model: 'gemini-3.8-flash', target: 85, typedKey: '  AIza-new-1234 ' }), { fetch: f, baseUrl: '' })
    expect(calls[0].body).toEqual({ provider: 'gemini', model: 'gemini-3.8-flash', target: 85, keys: { gemini: 'AIza-new-1234' } })
    expect(calls[0].headers['X-LLM-Key']).toBeUndefined()
    expect(savedKeys(st)).toEqual(saved.keys)
    expect(settingsUpdate({ provider: 'openai', model: 'gpt-x', target: 80, typedKey: '  ' })).toEqual({ provider: 'openai', model: 'gpt-x', target: 80 })
  })

  it('removing a key sends an empty string for that provider only', async () => {
    const { f, calls } = server({ 'PUT /api/settings': () => [200, { provider: 'gemini', model: null, target: null, keys: {}, hasKey: false, keyHint: null }] })
    await apiPutSettings({ keys: { openrouter: '' } }, { fetch: f, baseUrl: '' })
    expect(calls[0].body).toEqual({ keys: { openrouter: '' } })
  })

  it('GET tolerates an older server that reports one key without provider or keys', async () => {
    const { f } = server({ 'GET /api/settings': () => [200, { model: 'gemini-3.8-flash', target: 80, hasKey: true, keyHint: '…wxyz' }] })
    const st = await apiGetSettings({ fetch: f, baseUrl: '' })
    expect(st.provider).toBeNull()
    expect(savedKeys(st)).toEqual({ openrouter: { hasKey: true, keyHint: '…wxyz' } })
  })

  it('storage_disabled surfaces as its own error kind (the app then keeps settings in this browser)', async () => {
    const { f } = server({ 'GET /api/settings': () => [503, { error: { kind: 'storage_disabled', message: 'No database.' } }] })
    await expect(apiGetSettings({ fetch: f, baseUrl: '' })).rejects.toMatchObject({ kind: 'storage_disabled' })
  })

  it('migrates bare Gemini names to OpenRouter ids and leaves other providers alone', () => {
    expect(migrateModel('openrouter', 'gemini-3.8-flash')).toBe('google/gemini-3.8-flash')
    expect(migrateModel('openrouter', 'anthropic/claude-x')).toBe('anthropic/claude-x')
    expect(migrateModel('gemini', 'gemini-3.8-flash')).toBe('gemini-3.8-flash')
    expect(migrateModel('openrouter', null)).toBeNull()
    expect(loadSettings().model).toBeTruthy() // no localStorage in node: defaults, no throw
  })
})
