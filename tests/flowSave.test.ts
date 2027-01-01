import { describe, expect, it } from 'vitest'
import { createFlowClient } from '../src/jobradar/flow/flowApi'
import { changedElsewhere, saveFlowChecked } from '../src/jobradar/flow/flowLogic'
import { FlowListSchema, type Flow } from '../src/jobradar/flow/flowTypes'
import flowsJson from './fixtures/flow/flows.json'

const base: Flow = FlowListSchema.parse(flowsJson).items[0]
const draft: Flow = { ...base, name: 'My edit' }

/** A client whose server holds `stored`; records the methods it was called with. */
function server(stored: Flow) {
  const calls: string[] = []
  const fetch = (async (_url: string, init: RequestInit) => {
    calls.push(init.method!)
    const flow = init.method === 'PUT' ? { ...stored, ...JSON.parse(String(init.body)) } : stored
    return new Response(JSON.stringify(flow), { status: 200 })
  }) as unknown as typeof globalThis.fetch
  return { calls, client: createFlowClient({ fetch, baseUrl: '' }) }
}

describe('saving a flow that may have changed elsewhere', () => {
  // What "Save" in Schedule & sources does to the default flow while the Flow tab holds edits.
  const newer: Flow = { ...base, schedule: { ...base.schedule, hours: [3] }, updatedAt: '2027-01-01T00:00:00+00:00' }

  it('does not write over newer settings', async () => {
    const { calls, client } = server(newer)
    const result = await saveFlowChecked(client, base, draft)
    expect(result.conflict?.schedule.hours).toEqual([3])
    expect(calls).toEqual(['GET'])
  })

  it('writes after the user chooses to overwrite', async () => {
    const { calls, client } = server(newer)
    expect((await saveFlowChecked(client, base, draft, true)).flow?.name).toBe('My edit')
    expect(calls).toEqual(['PUT'])
  })

  it('saves straight away when only the timestamp or key order differs', async () => {
    const llm = Object.fromEntries(Object.entries(base.llm).reverse()) as Flow['llm']
    const { calls, client } = server({ ...base, llm, updatedAt: '2027-01-01T00:00:00+00:00' })
    expect((await saveFlowChecked(client, base, draft)).flow?.name).toBe('My edit')
    expect(calls).toEqual(['GET', 'PUT'])
  })

  it('sees a changed plugin setting', () => {
    const [first, ...others] = base.instances
    expect(changedElsewhere(base, { ...base, instances: [{ ...first, enabled: !first.enabled }, ...others] })).toBe(true)
    expect(changedElsewhere(base, structuredClone(base))).toBe(false)
  })
})

describe('server-side version check (baseUpdatedAt)', () => {
  it('sends the updatedAt it read, and turns a 409 conflict into the reload-or-overwrite choice', async () => {
    const sent: unknown[] = []
    const newer: Flow = { ...base, name: 'Changed in between', updatedAt: '2027-02-02T00:00:00+00:00' }
    let gets = 0
    const fetch = (async (_url: string, init: RequestInit) => {
      if (init.method === 'PUT') {
        sent.push(JSON.parse(String(init.body)))
        return new Response(JSON.stringify({ error: { kind: 'conflict', message: 'This flow changed elsewhere.' } }), { status: 409 })
      }
      gets += 1
      return new Response(JSON.stringify(gets === 1 ? base : newer), { status: 200 })
    }) as unknown as typeof globalThis.fetch
    const result = await saveFlowChecked(createFlowClient({ fetch, baseUrl: '' }), base, draft)
    expect((sent[0] as { baseUpdatedAt?: string }).baseUpdatedAt).toBe(base.updatedAt)
    expect(result.conflict?.name).toBe('Changed in between')
  })

  it('overwrite sends no baseUpdatedAt', async () => {
    const sent: unknown[] = []
    const fetch = (async (_url: string, init: RequestInit) => {
      sent.push(JSON.parse(String(init.body)))
      return new Response(JSON.stringify({ ...base, name: 'My edit' }), { status: 200 })
    }) as unknown as typeof globalThis.fetch
    await saveFlowChecked(createFlowClient({ fetch, baseUrl: '' }), base, draft, true)
    expect(sent[0]).not.toHaveProperty('baseUpdatedAt')
  })
})
