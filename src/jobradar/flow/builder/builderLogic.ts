/* Pure helpers for the plugin builder. */
import { isRecord, stableJson } from '../flowLogic'
import type { CustomDefinition, Issue, TemplateId } from '../flowTypes'

export type Spec = Record<string, unknown>

export const asText = (v: unknown): string => (typeof v === 'string' ? v : typeof v === 'number' ? String(v) : '')
export const asRecord = (v: unknown): Record<string, unknown> => (isRecord(v) ? v : {})
export const asList = (v: unknown): string[] => (Array.isArray(v) ? v.map(String) : typeof v === 'string' && v ? [v] : [])

/** Sets a key, or removes it when the value is undefined. */
export function put<T extends Record<string, unknown>>(obj: T, key: string, value: unknown): T {
  const next: Record<string, unknown> = { ...obj, [key]: value }
  if (value === undefined) delete next[key]
  return next as T
}

/** Issues for one field: the path itself or anything below it. */
export function issuesAt(issues: readonly Issue[], path: string): string {
  return issues.filter((i) => i.path === path || i.path.startsWith(`${path}.`) || i.path.startsWith(`${path}[`))
    .map((i) => i.message).join(' ')
}

/**
 * Where requests, and so saved secrets, may go, and what they carry. Changing any of this makes the server delete the
 * plugin's saved secrets. Mirrors `_binding` in backend/app/jobradar/flow_api.py.
 */
export function bindingSignature({ spec, allowedHosts }: CustomDefinition): string {
  return stableJson([spec.url ?? null, spec.query || {}, [...allowedHosts].sort(), spec.method || 'GET', spec.headers || {},
    spec.body ?? null, spec.tool ?? null, spec.arguments || {}])
}

/** Issues under `path` (query or headers), put on the row whose name they give; the others are returned together. */
export function splitRowIssues(issues: readonly Issue[], path: string, names: readonly string[]) {
  const mine = path ? issues.filter((i) => i.path === path || i.path.startsWith(`${path}.`)) : []
  const rowPath = (name: string) => (name ? `${path}.${name}` : '')
  return {
    byRow: names.map((n) => mine.filter((i) => i.path === rowPath(n)).map((i) => i.message).join(' ')),
    rest: mine.filter((i) => !names.some((n) => i.path === rowPath(n))).map((i) => i.message).join(' '),
  }
}

/* ---------- rules ---------- */

export const STRING_FIELDS = ['title', 'company', 'location', 'jdText', 'salary']
export const NUMBER_FIELDS = ['score', 'minExperience', 'ageDays', 'salaryAnnual']
export const RULE_FIELDS = [...STRING_FIELDS, ...NUMBER_FIELDS]
export const NEW_LEAF = { field: 'title', op: 'contains', value: '' }

export function opsFor(field: string): string[] {
  if (NUMBER_FIELDS.includes(field)) return ['gt', 'gte', 'lt', 'lte', 'eq']
  return field === 'location' ? ['contains', 'notContains', 'regex', 'isRemote', 'inLocations'] : ['contains', 'notContains', 'regex']
}

export type RuleLeaf = { field: string; op: string; value?: unknown }

/** A leaf with its field or operator changed, keeping the value only when it still fits. */
export function changeLeaf(leaf: RuleLeaf, patch: { field?: string; op?: string }): RuleLeaf {
  const field = patch.field ?? leaf.field
  const ops = opsFor(field)
  const op = patch.op ?? (ops.includes(leaf.op) ? leaf.op : ops[0])
  if (op === 'isRemote') return { field, op }
  if (NUMBER_FIELDS.includes(field)) return { field, op, value: typeof leaf.value === 'number' ? leaf.value : 0 }
  if (op === 'regex') return { field, op, value: asList(leaf.value)[0] ?? '' }
  if (op === 'inLocations') return { field, op, value: asList(leaf.value) }
  return { field, op, value: typeof leaf.value === 'number' || leaf.value === undefined ? '' : leaf.value }
}

/** "a, b" is a list; a single entry stays a string. */
export function ruleValue(op: string, text: string): string | string[] {
  if (op === 'regex') return text
  const parts = text.split(',').map((s) => s.trim()).filter(Boolean)
  if (op === 'inLocations') return parts
  return parts.length > 1 ? parts : text.trim()
}

export const TEMPLATE_LABEL: Record<TemplateId, string> = {
  http_json: 'HTTP JSON', rss: 'RSS/Atom', rule: 'Rule', ai: 'AI', webhook: 'Webhook', mcp: 'MCP server',
}

export const TEMPLATE_HINTS: Partial<Record<TemplateId, string>> = {
  ai: 'The model can only tag, flag or reject a job. For exact matching use a Rule step.',
  webhook: 'Each job is delivered once per flow step. A test sends nothing unless you tick "actually send".',
  mcp: 'Connects to a streamable HTTP MCP server. Its answers are treated as plain data.',
}
