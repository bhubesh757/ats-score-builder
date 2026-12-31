/* Pure logic for the Flow tab: schema forms, the flow edit reducer, reorder, catalog, JSON editor sync. */
import {
  CustomDefinitionSchema, ExportDocumentSchema, KINDS,
  type ConfigProp, type ConfigSchema, type CustomDefinition, type ExportDocument, type Flow, type FlowInput,
  type Kind, type PluginInfo, type PluginInstance,
} from './flowTypes'

export type Config = Record<string, unknown>

export const MAX_INSTANCES = 30

export const isRecord = (v: unknown): v is Record<string, unknown> => !!v && typeof v === 'object' && !Array.isArray(v)

/* ---------- schema forms (FLOW-SPEC 1.3) ---------- */

export type Widget = 'select' | 'textarea' | 'text' | 'number' | 'checkbox' | 'list' | 'checks' | 'rows'

export function widgetFor(p: ConfigProp): Widget {
  if (p.type === 'boolean') return 'checkbox'
  if (p.type === 'array') return p.items?.type === 'object' ? 'rows' : p.items?.enum ? 'checks' : 'list'
  if (p.enum) return 'select'
  if (p.type === 'integer' || p.type === 'number') return 'number'
  return p.format === 'textarea' ? 'textarea' : 'text'
}

/** What a field shows: the typed value, else the schema default. */
export function effectiveValue(key: string, p: ConfigProp, config: Config): unknown {
  return Object.hasOwn(config, key) ? config[key] : p.default
}

export function defaultConfig(schema: ConfigSchema): Config {
  const out: Config = {}
  for (const [k, p] of Object.entries(schema.properties)) if (p.default !== undefined) out[k] = structuredClone(p.default)
  return out
}

export const parseItems = (text: string): string[] => text.split(/[,\n]/).map((s) => s.trim()).filter(Boolean)

const blankRow = (row: unknown) => isRecord(row) && Object.values(row).every((v) => v === '' || v === false || v == null)

/** What is sent to the server: emptied number/select fields and blank rows are left out. */
export function cleanConfig(config: Config): Config {
  const out: Config = {}
  for (const [k, v] of Object.entries(config)) {
    if (v === null || v === undefined || (typeof v === 'number' && !Number.isFinite(v))) continue
    out[k] = Array.isArray(v) ? v.filter((x) => !blankRow(x)) : v
  }
  return out
}

function isHttpUrl(s: string): boolean {
  try { return ['http:', 'https:'].includes(new URL(s).protocol) } catch { return false }
}

function checkValue(p: ConfigProp, v: unknown): string {
  if (p.type === 'string') {
    if (typeof v !== 'string') return 'Must be text.'
    if (p.enum && !p.enum.includes(v)) return 'Pick one of the listed values.'
    if (p.minLength !== undefined && v.length < p.minLength) return `Use at least ${p.minLength} characters.`
    if (p.maxLength !== undefined && v.length > p.maxLength) return `Use at most ${p.maxLength} characters.`
    if (p.pattern) {
      try { if (!new RegExp(p.pattern).test(v)) return 'Does not match the expected format.' } catch { /* server checks it */ }
    }
    if (p.format === 'uri' && !isHttpUrl(v)) return 'Enter a full http(s) URL.'
    return ''
  }
  if (p.type === 'integer' || p.type === 'number') {
    if (typeof v !== 'number' || !Number.isFinite(v)) return 'Enter a number.'
    if (p.type === 'integer' && !Number.isInteger(v)) return 'Enter a whole number.'
    if (p.enum && !p.enum.includes(v)) return 'Pick one of the listed values.'
    if (p.minimum !== undefined && v < p.minimum) return `Must be at least ${p.minimum}.`
    if (p.maximum !== undefined && v > p.maximum) return `Must be at most ${p.maximum}.`
    return ''
  }
  if (p.type === 'boolean') return typeof v === 'boolean' ? '' : 'Must be on or off.'
  if (!Array.isArray(v)) return 'Must be a list.'
  if (p.maxItems !== undefined && v.length > p.maxItems) return `At most ${p.maxItems} items.`
  if (p.items?.enum && v.some((x) => !p.items!.enum!.includes(String(x)))) return 'Contains a value that is not allowed.'
  if (p.items?.type === 'object') {
    for (const [i, row] of v.entries()) {
      if (blankRow(row)) continue
      for (const name of p.items.required ?? []) {
        if (!isRecord(row) || row[name] === undefined || row[name] === '') {
          return `Row ${i + 1}: ${p.items.properties?.[name]?.title ?? name} is required.`
        }
      }
    }
  }
  return ''
}

/** Field name -> problem. Mirrors the schema keywords; the server has the last word. */
export function validateConfig(schema: ConfigSchema, config: Config): Record<string, string> {
  const errors: Record<string, string> = {}
  for (const [k, p] of Object.entries(schema.properties)) {
    const v = effectiveValue(k, p, config)
    const required = schema.required?.includes(k)
    const empty = v === undefined || v === null || v === '' || (Array.isArray(v) && v.every(blankRow))
    if (empty) { if (required) errors[k] = 'This field is required.'; continue }
    const msg = checkValue(p, v)
    if (msg) errors[k] = msg
  }
  return errors
}

/** "instance s1: limit: must be at most 500" -> the instance and field it names. */
export function parseInstanceError(message: string): { instanceId: string; field: string; rule: string } | null {
  const m = /^instance ([A-Za-z0-9_-]+): (?:([A-Za-z0-9_.-]+): )?(.*)$/s.exec(message)
  return m ? { instanceId: m[1], field: m[2] ?? '', rule: m[3] } : null
}

/* ---------- reorder and the flow edit reducer ---------- */

export type KindMap = Record<string, Kind>

export const kindMap = (plugins: readonly PluginInfo[]): KindMap => Object.fromEntries(plugins.map((p) => [p.id, p.kind]))

/** A plugin that no longer exists is shown with the steps. */
export const kindOf = (i: PluginInstance, kinds: KindMap): Kind => kinds[i.pluginId] ?? 'step'

export function groupInstances(instances: readonly PluginInstance[], kinds: KindMap): Record<Kind, PluginInstance[]> {
  const out: Record<Kind, PluginInstance[]> = { source: [], step: [], output: [] }
  for (const i of instances) out[kindOf(i, kinds)].push(i)
  return out
}

/** Sources, then steps, then outputs (the server rejects any other order). */
const ordered = (instances: readonly PluginInstance[], kinds: KindMap) => {
  const g = groupInstances(instances, kinds)
  return KINDS.flatMap((k) => g[k])
}

/** Moves one place up (-1) or down (+1) within its kind group. */
export function moveInstance(instances: PluginInstance[], instanceId: string, delta: -1 | 1, kinds: KindMap): PluginInstance[] {
  const g = groupInstances(instances, kinds)
  for (const k of KINDS) {
    const at = g[k].findIndex((i) => i.instanceId === instanceId)
    if (at < 0) continue
    const to = at + delta
    if (to < 0 || to >= g[k].length) return instances
    ;[g[k][at], g[k][to]] = [g[k][to], g[k][at]]
    return KINDS.flatMap((x) => g[x])
  }
  return instances
}

export function newInstanceId(pluginId: string, instances: readonly PluginInstance[]): string {
  const base = pluginId.replace(/[^A-Za-z0-9_-]/g, '-').slice(0, 32)
  const used = new Set(instances.map((i) => i.instanceId))
  let n = 1
  while (used.has(`${base}-${n}`)) n++
  return `${base}-${n}`
}

export interface FlowEdit { saved: Flow | null; draft: Flow | null }

export type FlowAction =
  | { type: 'load'; flow: Flow | null }
  | { type: 'add'; plugin: PluginInfo; kinds: KindMap }
  | { type: 'remove'; instanceId: string }
  | { type: 'move'; instanceId: string; delta: -1 | 1; kinds: KindMap }
  | { type: 'toggle'; instanceId: string; enabled: boolean }
  | { type: 'config'; instanceId: string; config: Config }
  | { type: 'patch'; patch: Partial<Pick<Flow, 'name' | 'schedule' | 'llm'>> }

export function flowReducer(state: FlowEdit, action: FlowAction): FlowEdit {
  if (action.type === 'load') return { saved: action.flow, draft: action.flow }
  const d = state.draft
  if (!d) return state
  const set = (instances: PluginInstance[]): FlowEdit => ({ ...state, draft: { ...d, instances } })
  const edit = (id: string, patch: Partial<PluginInstance>) => set(d.instances.map((i) => (i.instanceId === id ? { ...i, ...patch } : i)))
  switch (action.type) {
    case 'add': {
      if (d.instances.length >= MAX_INSTANCES) return state
      const added: PluginInstance = {
        instanceId: newInstanceId(action.plugin.id, d.instances),
        pluginId: action.plugin.id,
        enabled: true,
        config: defaultConfig(action.plugin.configSchema),
      }
      return set(ordered([...d.instances, added], { ...action.kinds, [action.plugin.id]: action.plugin.kind }))
    }
    case 'remove': return set(d.instances.filter((i) => i.instanceId !== action.instanceId))
    case 'move': return set(moveInstance(d.instances, action.instanceId, action.delta, action.kinds))
    case 'toggle': return edit(action.instanceId, { enabled: action.enabled })
    case 'config': return edit(action.instanceId, { config: action.config })
    case 'patch': return { ...state, draft: { ...d, ...action.patch } }
  }
}

export function flowInput(f: Flow): FlowInput {
  return {
    name: f.name.trim(),
    instances: f.instances.map((i) => ({ ...i, config: cleanConfig(i.config) })),
    schedule: f.schedule,
    llm: f.llm,
  }
}

export function isFlowDirty(s: FlowEdit): boolean {
  return !!s.saved && !!s.draft && JSON.stringify(flowInput(s.saved)) !== JSON.stringify(flowInput(s.draft))
}

/** JSON with object keys sorted, so that only a real difference in content counts. */
export const stableJson = (value: unknown): string => JSON.stringify(value, (_, v) =>
  (isRecord(v) ? Object.fromEntries(Object.entries(v).sort(([a], [b]) => (a < b ? -1 : 1))) : v))

/** True when the server's copy of a flow is no longer what the edits started from. */
export const changedElsewhere = (base: Flow, latest: Flow) => stableJson(flowInput(base)) !== stableJson(flowInput(latest))

/**
 * The server has no version check, so read the flow again before writing it. A change made elsewhere (Filters,
 * Schedule & sources, another window) is returned as `conflict` and nothing is written, unless `overwrite` is set.
 */
export async function saveFlowChecked(
  client: { getFlow: (id: string) => Promise<Flow>; saveFlow: (id: string, body: FlowInput, baseUpdatedAt?: string) => Promise<Flow> },
  base: Flow, draft: Flow, overwrite = false,
): Promise<{ flow: Flow; conflict?: never } | { conflict: Flow; flow?: never }> {
  if (!overwrite) {
    const latest = await client.getFlow(draft.id)
    if (changedElsewhere(base, latest)) return { conflict: latest }
    // The server re-checks at write time, closing the gap between the read above and the save.
    try {
      return { flow: await client.saveFlow(draft.id, flowInput(draft), latest.updatedAt) }
    } catch (e) {
      if ((e as { kind?: string }).kind === 'conflict') return { conflict: await client.getFlow(draft.id) }
      throw e
    }
  }
  return { flow: await client.saveFlow(draft.id, flowInput(draft)) }
}

/** True when no enabled output stores jobs, so nothing would appear in Jobs. */
export const savesNothing = (f: Flow) => !f.instances.some((i) => i.pluginId === 'store' && i.enabled)

/* ---------- catalog ---------- */

export function catalogGroups(plugins: readonly PluginInfo[], query: string) {
  const q = query.trim().toLowerCase()
  const hits = plugins.filter((p) => !q || `${p.name} ${p.description}`.toLowerCase().includes(q))
  return (['builtin', 'custom'] as const).map((origin) => ({
    origin,
    kinds: KINDS.map((kind) => ({ kind, items: hits.filter((p) => p.origin === origin && p.kind === kind) }))
      .filter((g) => g.items.length),
  }))
}

/* ---------- form <-> JSON editor ---------- */

export interface JsonSync { value: CustomDefinition; text: string; error: string }

export const jsonFromValue = (value: CustomDefinition): JsonSync => ({ value, text: JSON.stringify(value, null, 2), error: '' })

/** Typing in the JSON editor: the text is always kept; the value changes only when the text is a valid definition. */
export function jsonFromText(state: JsonSync, text: string): JsonSync {
  let raw: unknown
  try { raw = JSON.parse(text) } catch (e) {
    return { value: state.value, text, error: `Not valid JSON: ${e instanceof Error ? e.message : 'syntax error'}` }
  }
  const parsed = CustomDefinitionSchema.safeParse(raw)
  if (!parsed.success) {
    const i = parsed.error.issues[0]
    return { value: state.value, text, error: `${i.path.join('.') || 'definition'}: ${i.message}` }
  }
  return { value: parsed.data, text, error: '' }
}

export function readImport(text: string): ExportDocument | string {
  let raw: unknown
  try { raw = JSON.parse(text) } catch { return 'That file is not valid JSON.' }
  const parsed = ExportDocumentSchema.safeParse(raw)
  return parsed.success ? parsed.data : 'That file is not a Job Radar plugin export.'
}
