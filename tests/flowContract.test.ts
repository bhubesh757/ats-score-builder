import { describe, expect, it, vi } from 'vitest'
import type { z } from 'zod'
import { JobRadarError } from '../src/jobradar/api'
import { createFlowClient } from '../src/jobradar/flow/flowApi'
import {
  CustomPluginListSchema, FlowListSchema, PluginListSchema, RunDetailSchema, TEMPLATE_IDS, TemplateListSchema, TestResultSchema,
} from '../src/jobradar/flow/flowTypes'

const FIXTURES = import.meta.glob<unknown>('./fixtures/flow/*.json', { eager: true, import: 'default' })
const load = (name: string): any => FIXTURES[`./fixtures/flow/${name}.json`]

const cases: [string, z.ZodType][] = [
  ['plugins', PluginListSchema], ['flows', FlowListSchema], ['test-result', TestResultSchema], ['run-detail', RunDetailSchema],
  ['custom-plugins', CustomPluginListSchema], ['templates', TemplateListSchema],
]

describe('Flow API contract fixtures (FLOW-SPEC 6.3)', () => {
  it.each(cases)('%s parses', (name, schema) => {
    const r = schema.safeParse(load(name))
    expect(r.success, r.success ? '' : JSON.stringify(r.error.issues.slice(0, 3))).toBe(true)
  })

  it('has a template for all six types', () => {
    expect(TemplateListSchema.parse(load('templates')).items.map((t) => t.template)).toEqual([...TEMPLATE_IDS])
  })

  it('keeps definition keys it does not know, so editing never drops them', () => {
    const list = structuredClone(load('custom-plugins'))
    list.items[0].definition.configSchema.properties.q.extra = 1
    const parsed = CustomPluginListSchema.parse(list)
    expect(parsed.items[0].definition.configSchema.properties.q).toHaveProperty('extra', 1)
  })

  it('a run without steps (an older run) has an empty list', () => {
    const { steps: _steps, ...old } = load('run-detail')
    expect(RunDetailSchema.parse(old).steps).toEqual([])
  })
})

function fake(body: unknown, status = 200) {
  const calls: { url: string; method: string; body: unknown; auth?: string }[] = []
  const fetch = vi.fn(async (url: RequestInfo | URL, init?: RequestInit) => {
    const headers = (init?.headers ?? {}) as Record<string, string>
    calls.push({ url: String(url), method: init?.method ?? 'GET', body: init?.body ? JSON.parse(String(init.body)) : undefined, auth: headers.Authorization })
    return new Response(JSON.stringify(body), { status })
  }) as unknown as typeof globalThis.fetch
  return { calls, client: createFlowClient({ baseUrl: 'http://api.test', fetch, token: 't' }) }
}
const BASE = 'http://api.test/api/jobradar'

describe('flow client routes (FLOW-SPEC 6.2)', () => {
  const plugin = load('plugins').items[0]
  const flow = load('flows').items[0]
  const custom = load('custom-plugins').items[0]
  const result = load('test-result')
  const def = custom.definition
  const doc = { jobradarPlugin: 1 as const, template: 'http_json' as const, definition: def }
  type C = ReturnType<typeof createFlowClient>

  const routes: [string, (c: C) => Promise<unknown>, unknown, string, string, unknown?][] = [
    ['plugins', (c) => c.listPlugins(), load('plugins'), 'GET', '/plugins'],
    ['secrets', (c) => c.savePluginSecrets('adzuna', { appId: null }), plugin, 'PUT', '/plugins/adzuna/secrets', { secrets: { appId: null } }],
    ['test', (c) => c.testPlugin('remotive', { config: {}, limit: 5 }), result, 'POST', '/plugins/remotive/test', { config: {}, limit: 5 }],
    ['flows', (c) => c.listFlows(), load('flows'), 'GET', '/flows'],
    ['create flow', (c) => c.createFlow({ name: 'A' }), flow, 'POST', '/flows', { name: 'A' }],
    ['get flow', (c) => c.getFlow('default'), flow, 'GET', '/flows/default'],
    ['save flow', (c) => c.saveFlow('default', flow), flow, 'PUT', '/flows/default'],
    ['delete flow', (c) => c.deleteFlow('x'), { ok: true }, 'DELETE', '/flows/x'],
    ['run flow', (c) => c.runFlow('x'), { runId: 3 }, 'POST', '/flows/x/run', {}],
    ['runs', (c) => c.listRuns('x'), { items: [], total: 0, totals: { runs: 0, success: 0, partial: 0, failed: 0, interrupted: 0, skipped: 0 } }, 'GET', '/runs?page=1&pageSize=10&flowId=x'],
    ['run', (c) => c.getRun(42), load('run-detail'), 'GET', '/runs/42'],
    ['custom list', (c) => c.listCustomPlugins(), load('custom-plugins'), 'GET', '/custom-plugins'],
    ['templates', (c) => c.listTemplates(), load('templates'), 'GET', '/custom-plugins/templates'],
    ['validate', (c) => c.validatePlugin('http_json', def), { ok: false, issues: [{ path: 'spec.fields.url', message: 'required' }] }, 'POST', '/custom-plugins/validate', { template: 'http_json', definition: def }],
    ['draft test', (c) => c.testDraftPlugin({ template: 'http_json', definition: def, config: {} }), result, 'POST', '/custom-plugins/test', { template: 'http_json', definition: def, config: {} }],
    ['import', (c) => c.importPlugin(doc), custom, 'POST', '/custom-plugins/import', doc],
    ['create plugin', (c) => c.createPlugin('http_json', def), custom, 'POST', '/custom-plugins', { template: 'http_json', definition: def }],
    ['get plugin', (c) => c.getCustomPlugin('custom.a'), custom, 'GET', '/custom-plugins/custom.a'],
    ['update plugin', (c) => c.updatePlugin('custom.a', def, { k: 'v' }), custom, 'PUT', '/custom-plugins/custom.a', { definition: def, secrets: { k: 'v' } }],
    ['saved test', (c) => c.testCustomPlugin('custom.a', { config: {}, send: true }), result, 'POST', '/custom-plugins/custom.a/test', { config: {}, send: true }],
    ['export', (c) => c.exportPlugin('custom.a'), doc, 'GET', '/custom-plugins/custom.a/export'],
    ['delete plugin', (c) => c.deletePlugin('custom.a'), { ok: true }, 'DELETE', '/custom-plugins/custom.a'],
  ]

  it.each(routes)('%s', async (_name, call, response, method, path, body) => {
    const { client, calls } = fake(response)
    await call(client)
    expect(calls[0]).toMatchObject({ method, url: `${BASE}${path}`, auth: 'Bearer t' })
    if (body !== undefined) expect(calls[0].body).toEqual(body)
  })

  it('passes on the server error kind and message', async () => {
    const { client } = fake({ error: { kind: 'conflict', message: 'used by flow Default' } }, 409)
    const e = await client.deletePlugin('custom.a').then(() => null, (x: unknown) => x)
    expect(e).toBeInstanceOf(JobRadarError)
    expect(e).toMatchObject({ kind: 'conflict', message: 'used by flow Default', status: 409 })
  })
})
