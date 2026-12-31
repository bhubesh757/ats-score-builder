import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import { bindingSignature, changeLeaf, issuesAt, ruleValue, splitRowIssues } from '../src/jobradar/flow/builder/builderLogic'
import {
  catalogGroups, cleanConfig, defaultConfig, flowInput, flowReducer, isFlowDirty, jsonFromText, jsonFromValue, kindMap,
  moveInstance, newInstanceId, parseInstanceError, readImport, savesNothing, validateConfig, widgetFor, type FlowEdit,
} from '../src/jobradar/flow/flowLogic'
import { FlowListSchema, PluginListSchema, CustomPluginListSchema, type ConfigSchema } from '../src/jobradar/flow/flowTypes'
import { SchemaForm } from '../src/jobradar/flow/SchemaForm'
import flowsJson from './fixtures/flow/flows.json'
import pluginsJson from './fixtures/flow/plugins.json'
import customJson from './fixtures/flow/custom-plugins.json'

const plugins = PluginListSchema.parse(pluginsJson).items
const kinds = kindMap(plugins)
const flow = FlowListSchema.parse(flowsJson).items[0]
const plugin = (id: string) => plugins.find((p) => p.id === id)!

/** Every property shape FLOW-SPEC 1.3 allows. */
const schema: ConfigSchema = {
  type: 'object',
  required: ['name', 'links'],
  properties: {
    name: { type: 'string', title: 'Name', minLength: 2, maxLength: 5, pattern: '^[a-z]+$' },
    pick: { type: 'string', enum: ['a', 'b'], default: 'a' },
    note: { type: 'string', format: 'textarea' },
    site: { type: 'string', format: 'uri' },
    count: { type: 'integer', minimum: 1, maximum: 5, default: 2 },
    ratio: { type: 'number' },
    on: { type: 'boolean', title: 'Switch', default: true },
    tags: { type: 'array', items: { type: 'string' }, maxItems: 2 },
    providers: { type: 'array', items: { type: 'string', enum: ['x', 'y'] }, default: ['x', 'y'] },
    links: { type: 'array', maxItems: 50, items: { type: 'object', required: ['url'], properties: { url: { type: 'string', title: 'URL' }, text: { type: 'string' } } } },
  },
}
const valid = { name: 'abc', links: [{ url: 'https://a.test' }] }

describe('schema forms', () => {
  it('picks a widget for every supported property', () => {
    expect(Object.values(schema.properties).map(widgetFor)).toEqual(
      ['text', 'select', 'textarea', 'text', 'number', 'number', 'checkbox', 'list', 'checks', 'rows'])
  })

  it('renders labelled fields in property order, with defaults', () => {
    const html = renderToStaticMarkup(createElement(SchemaForm, { schema, value: valid, onChange: () => {}, errors: { count: 'Too big' } }))
    expect(html.indexOf('Name *')).toBeLessThan(html.indexOf('>pick<'))
    expect(html).toContain('type="number" min="1" max="5" step="1"')
    expect(html).toContain('value="2"')
    expect(html).toContain('type="url"')
    expect(html).toContain('<legend>providers</legend>')
    expect(html).toContain('value="https://a.test"')
    expect(html).toContain('aria-invalid="true"')
    expect(html).toContain('Too big')
  })

  it('accepts a valid config and the defaults', () => {
    expect(validateConfig(schema, valid)).toEqual({})
    expect(defaultConfig(schema)).toEqual({ pick: 'a', count: 2, on: true, providers: ['x', 'y'] })
  })

  it.each([
    ['name', '', 'required'], ['name', 'a', 'at least'], ['name', 'abcdef', 'at most'], ['name', 'AB', 'format'],
    ['pick', 'c', 'listed'], ['site', 'ftp://a', 'http'], ['count', 9, 'at most'], ['count', 1.5, 'whole'], ['ratio', 'x', 'number'],
    ['tags', ['1', '2', '3'], 'At most'], ['providers', ['z'], 'not allowed'], ['links', [{ text: 't' }], 'URL is required'],
  ])('rejects %s = %j', (key, value, message) => {
    expect(validateConfig(schema, { ...valid, [key]: value })[key]).toContain(message)
  })

  it('leaves optional empty values alone', () => {
    expect(validateConfig(schema, { ...valid, note: '', site: '', ratio: null })).toEqual({})
  })

  it('drops cleared numbers and blank rows before sending, but keeps empty text', () => {
    expect(cleanConfig({ count: null, ratio: Number.NaN, note: '', links: [{ url: 'u' }, {}] })).toEqual({ note: '', links: [{ url: 'u' }] })
  })

  it('reads the instance and field from a server error', () => {
    expect(parseInstanceError('instance s1: limit: must be at most 500')).toEqual({ instanceId: 's1', field: 'limit', rule: 'must be at most 500' })
    expect(parseInstanceError('Flow name is required')).toBeNull()
  })
})

describe('reorder', () => {
  const list = ['remotive', 'adzuna', 'dedupe', 'location_filter', 'store'].map((p) => ({ instanceId: p, pluginId: p, enabled: true, config: {} }))
  const ids = (x: { instanceId: string }[]) => x.map((i) => i.instanceId)

  it('moves within a kind group only', () => {
    expect(ids(moveInstance(list, 'adzuna', -1, kinds))).toEqual(['adzuna', 'remotive', 'dedupe', 'location_filter', 'store'])
    expect(ids(moveInstance(list, 'dedupe', 1, kinds))).toEqual(['remotive', 'adzuna', 'location_filter', 'dedupe', 'store'])
    expect(moveInstance(list, 'dedupe', -1, kinds)).toBe(list)
    expect(moveInstance(list, 'adzuna', 1, kinds)).toBe(list)
    expect(moveInstance(list, 'nope', 1, kinds)).toBe(list)
  })

  it('gives a unique, legal instance id', () => {
    const id = newInstanceId('custom.a-very-long-plugin-name-that-goes-on-and-on', [])
    expect(id).toMatch(/^[A-Za-z0-9_-]{1,40}$/)
    expect(newInstanceId('store', [{ instanceId: 'store-1', pluginId: 'store', enabled: true, config: {} }])).toBe('store-2')
  })
})

describe('flow edit reducer', () => {
  const loaded: FlowEdit = flowReducer({ saved: null, draft: null }, { type: 'load', flow })

  it('adds a plugin with its defaults after the others of its kind', () => {
    const s = flowReducer(loaded, { type: 'add', plugin: plugin('adzuna'), kinds })
    expect(s.draft!.instances.map((i) => i.pluginId)).toEqual(['remotive', 'adzuna', 'location_filter', 'store'])
    expect(s.draft!.instances[1]).toMatchObject({ instanceId: 'adzuna-1', enabled: true, config: { country: 'in' } })
    expect(isFlowDirty(s)).toBe(true)
  })

  it('stops at 30 plugins', () => {
    let s = loaded
    for (let i = 0; i < 40; i++) s = flowReducer(s, { type: 'add', plugin: plugin('dedupe'), kinds })
    expect(s.draft!.instances).toHaveLength(30)
  })

  it('toggles, edits, removes and notices an undo', () => {
    let s = flowReducer(loaded, { type: 'toggle', instanceId: 'o1', enabled: false })
    expect(savesNothing(s.draft!)).toBe(true)
    s = flowReducer(s, { type: 'toggle', instanceId: 'o1', enabled: true })
    expect(isFlowDirty(s)).toBe(false)
    s = flowReducer(s, { type: 'config', instanceId: 's1', config: { search: 'sre' } })
    expect(s.draft!.instances[0].config).toEqual({ search: 'sre' })
    s = flowReducer(s, { type: 'remove', instanceId: 's1' })
    expect(s.draft!.instances.map((i) => i.instanceId)).toEqual(['f1', 'o1'])
    s = flowReducer(s, { type: 'patch', patch: { name: ' New ' } })
    expect(flowInput(s.draft!)).toMatchObject({ name: 'New', llm: { maxCallsPerRun: 20 } })
    expect(Object.keys(flowInput(s.draft!))).toEqual(['name', 'instances', 'schedule', 'llm'])
    expect(s.saved).toBe(loaded.saved)
  })
})

describe('catalog', () => {
  it('groups by origin then kind and searches name and description', () => {
    const [builtin, custom] = catalogGroups(plugins, '')
    expect(builtin.kinds.map((k) => k.kind)).toEqual(['source', 'step', 'output'])
    expect(custom.kinds[0].items[0].name).toBe('Himalayas custom')
    expect(catalogGroups(plugins, 'same job')[0].kinds[0].items.map((p) => p.id)).toEqual(['dedupe'])
  })
})

describe('form and JSON editor stay in sync', () => {
  const def = CustomPluginListSchema.parse(customJson).items[0].definition
  const start = jsonFromValue(def)

  it('shows the form value as JSON', () => {
    expect(JSON.parse(start.text)).toEqual(def)
  })

  it('takes a valid edit from the text', () => {
    const s = jsonFromText(start, start.text.replace('Himalayas custom', 'Renamed'))
    expect(s.error).toBe('')
    expect(s.value.name).toBe('Renamed')
  })

  it('keeps the text and the last good value while the JSON is broken', () => {
    const s = jsonFromText(start, '{"name":')
    expect(s.text).toBe('{"name":')
    expect(s.error).toContain('Not valid JSON')
    expect(s.value).toBe(start.value)
  })

  it('refuses JSON that is not a definition', () => {
    expect(jsonFromText(start, '{"name":"x"}').error).not.toBe('')
    expect(jsonFromText(start, '[1]').value).toBe(start.value)
  })

  it('reads an export file and explains a wrong one', () => {
    expect(readImport(JSON.stringify({ jobradarPlugin: 1, template: 'rss', definition: {} }))).toMatchObject({ template: 'rss' })
    expect(readImport('{')).toContain('not valid JSON')
    expect(readImport('{}')).toContain('not a Job Radar plugin')
  })
})

describe('builder helpers', () => {
  it('keeps a rule leaf consistent when the field changes', () => {
    expect(changeLeaf({ field: 'title', op: 'contains', value: 'x' }, { field: 'score' })).toEqual({ field: 'score', op: 'gt', value: 0 })
    expect(changeLeaf({ field: 'location', op: 'isRemote' }, { field: 'title' })).toEqual({ field: 'title', op: 'contains', value: '' })
    expect(ruleValue('contains', 'a, b')).toEqual(['a', 'b'])
    expect(ruleValue('inLocations', 'Pune')).toEqual(['Pune'])
    expect(ruleValue('regex', 'a{1,3}')).toBe('a{1,3}')
  })

  it('matches issues to fields and notices URL changes', () => {
    const issues = [{ path: 'spec.fields.url', message: 'required' }]
    expect(issuesAt(issues, 'spec.fields')).toBe('required')
    expect(issuesAt(issues, 'spec.field')).toBe('')
    const def = CustomPluginListSchema.parse(customJson).items[0].definition
    expect(bindingSignature(def)).not.toBe(bindingSignature({ ...def, spec: { ...def.spec, url: 'https://other.test' } }))
    expect(bindingSignature(def)).toBe(bindingSignature({ ...def, name: 'x' }))
  })

  it('flags every change that makes the server drop saved secrets, and nothing else', () => {
    const def = CustomPluginListSchema.parse(customJson).items[0].definition
    const base = { ...def, spec: { url: 'https://a.test', headers: { A: '1', B: '2' }, body: { x: 1, y: 2 } } }
    const sig = (spec: Record<string, unknown>) => bindingSignature({ ...base, spec: { ...base.spec, ...spec } })
    for (const change of [{ query: { q: 'x' } }, { method: 'POST' }, { headers: { A: '1' } }, { body: { x: true, y: 2 } },
      { tool: 'search' }, { arguments: { q: 'x' } }]) expect(sig(change)).not.toBe(sig({}))
    expect(bindingSignature({ ...base, allowedHosts: ['new.test'] })).not.toBe(bindingSignature(base))
    // Defaults the server fills in, key order and unrelated spec fields change nothing.
    expect(sig({ method: 'GET', query: {}, arguments: {}, headers: { B: '2', A: '1' }, body: { y: 2, x: 1 }, items: 'jobs[*]' })).toBe(sig({}))
  })

  it('puts credential issues on the header or query row they name', () => {
    const issues = [
      { path: 'spec.headers.Authorization', message: 'use a secret' },
      { path: 'spec.headers.X-Gone', message: 'no such row' },
      { path: 'spec.query.api_key', message: 'query' },
    ]
    expect(splitRowIssues(issues, 'spec.headers', ['Accept', 'Authorization', ''])).toEqual({ byRow: ['', 'use a secret', ''], rest: 'no such row' })
    expect(splitRowIssues(issues, 'spec.query', ['api_key'])).toEqual({ byRow: ['query'], rest: '' })
  })
})
