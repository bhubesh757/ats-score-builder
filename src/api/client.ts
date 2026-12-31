import { z } from 'zod'
import {
  AnalyzeResultSchema, FitSchema, OutreachSchema, RewriteResultSchema,
  type AnalyzeResult, type FitResult, type JD, type Outreach, type Resume, type RewriteResult,
} from '../ai/schemas'
import type { ScoreReport } from '../score/scorer'
import { workspaceSecret } from '../lib/workspace'

/** Fallback model when nothing is saved and the provider catalog is not loaded yet (OpenRouter-native id). */
export const DEFAULT_PROVIDER = 'openrouter'
export const DEFAULT_MODEL = 'google/gemini-3.8-flash'

/** '' in dev (Vite proxies /api to the Python backend); the API origin when deployed. */
export const API_BASE: string = (import.meta.env.VITE_API_URL ?? '').replace(/\/+$/, '')

let apiBase = API_BASE
/** Overrides the API origin at runtime (the Chrome extension lets the user pick its server). '' restores API_BASE. */
export function setApiBase(url: string) { apiBase = url.trim().replace(/\/+$/, '') || API_BASE }
export const getApiBase = (): string => apiBase

export type ApiErrorKind =
  | 'no_key' | 'auth' | 'quota' | 'server' | 'network' | 'not_found'
  | 'schema_unsupported' | 'invalid_response' | 'bad_request' | 'storage_disabled'

export class ApiError extends Error {
  kind: ApiErrorKind
  status?: number
  constructor(kind: ApiErrorKind, message: string, status?: number) {
    super(message)
    this.name = 'ApiError'
    this.kind = kind
    this.status = status
  }
}

/**
 * provider: the AI provider id, sent as X-LLM-Provider on every call.
 * apiKey: the user's own key for that provider, sent in the X-LLM-Key header (the server uses it for that request only).
 */
export interface ApiOptions { fetch?: typeof fetch; baseUrl?: string; provider?: string; model?: string; apiKey?: string }

async function post<T>(path: string, body: unknown, schema: z.ZodType<T>, opts: ApiOptions): Promise<T> {
  return request('POST', path, { ...(body as object), model: opts.model }, schema, opts)
}

/** Every call carries the browser's workspace secret (X-Workspace) and, when set, the provider and the user's key. */
async function request<T>(method: string, path: string, body: unknown, schema: z.ZodType<T> | null, opts: ApiOptions): Promise<T> {
  const f = opts.fetch ?? fetch
  let res: Response
  try {
    res = await f(`${opts.baseUrl ?? apiBase}${path}`, {
      method,
      headers: {
        'Content-Type': 'application/json',
        'X-Workspace': workspaceSecret(),
        ...(opts.provider?.trim() ? { 'X-LLM-Provider': opts.provider.trim() } : {}),
        ...(opts.apiKey?.trim() ? { 'X-LLM-Key': opts.apiKey.trim() } : {}),
      },
      ...(body === undefined ? {} : { body: JSON.stringify(body) }),
    })
  } catch {
    throw new ApiError('network', 'Could not reach the server. Check your connection and try again.')
  }
  const text = await res.text().catch(() => '')
  let json: unknown
  try { json = text ? JSON.parse(text) : undefined } catch { json = undefined }
  if (!res.ok) {
    const e = (json as { error?: { kind?: ApiErrorKind; message?: string } } | undefined)?.error
    throw new ApiError(e?.kind ?? 'server', e?.message ?? `The server returned an error (${res.status}).`, res.status)
  }
  if (schema === null) return undefined as T
  const parsed = schema.safeParse(json)
  if (!parsed.success) throw new ApiError('invalid_response', 'The server returned a response that could not be understood.', res.status)
  return parsed.data
}

export const KeyTestSchema = z.object({
  ok: z.boolean(), provider: z.string(), model: z.string(), keySource: z.string(), latencyMs: z.number(),
})
export type KeyTest = z.infer<typeof KeyTestSchema>

/** One tiny real model call with the given key (or the server's key when none is given). */
export const apiTestKey = (opts: ApiOptions = {}): Promise<KeyTest> => post('/api/llm/test', {}, KeyTestSchema, opts)

/** P1 + P2 in parallel, then P3, in a single round trip. */
export const apiAnalyze = (resumeText: string, jdText: string, opts: ApiOptions = {}): Promise<AnalyzeResult> =>
  post('/api/analyze', { resumeText, jdText }, AnalyzeResultSchema, opts)

/** P3 for a candidate resume (used when re-scoring a rewrite). */
export const apiFit = (resume: Resume, jd: JD, opts: ApiOptions = {}): Promise<FitResult> =>
  post('/api/requirements/fit', { resume, jd }, FitSchema, opts)

/** P4 + fabrication guard + one violations retry, all on the server. */
export const apiRewrite = (
  args: { resume: Resume; original: Resume; jd: JD; report: ScoreReport; tickedSkills: string[] },
  opts: ApiOptions = {},
): Promise<RewriteResult> => post('/api/fix/rewrite', args, RewriteResultSchema, opts)

export interface OutreachInput { company?: string; referrerName?: string; jobUrl?: string; jobId?: string }

/** P5 + outreach guard (one retry, then an honest template), on the server. Drafts only: nothing is sent. */
export const apiOutreach = (
  args: { resume: Resume; jd: JD } & OutreachInput,
  opts: ApiOptions = {},
): Promise<Outreach> => post('/api/outreach', args, OutreachSchema, opts)

// ---------- storage (PostgreSQL on the server, per workspace) ----------

const KeyStateSchema = z.object({ hasKey: z.boolean(), keyHint: z.string().nullish().transform((v) => v ?? null) })
export type KeyState = z.infer<typeof KeyStateSchema>

export const SavedSettingsSchema = z.object({
  provider: z.string().nullish().transform((v) => v ?? null),
  model: z.string().nullable(),
  target: z.number().nullable(),
  keys: z.record(z.string(), KeyStateSchema).nullish().transform((v) => v ?? {}),
  hasKey: z.boolean().default(false),
  keyHint: z.string().nullish().transform((v) => v ?? null),
})
export type SavedSettings = z.infer<typeof SavedSettingsSchema>

/** Throws ApiError('storage_disabled') when the server has no database. */
export const apiGetSettings = (opts: ApiOptions = {}): Promise<SavedSettings> =>
  request('GET', '/api/settings', undefined, SavedSettingsSchema, opts)

/**
 * keys: per provider, a new key (stored encrypted on the server) or '' to delete that provider's saved key.
 * Providers left out keep their saved key.
 */
export interface SettingsUpdate { provider?: string; model?: string; target?: number; keys?: Record<string, string> }
export const apiPutSettings = (s: SettingsUpdate, opts: ApiOptions = {}): Promise<SavedSettings> =>
  request('PUT', '/api/settings', s, SavedSettingsSchema, opts)

/** Saved-key state per provider; older servers only report one key (hasKey/keyHint) for the saved provider. */
export function savedKeys(s: SavedSettings): Record<string, KeyState> {
  if (Object.keys(s.keys).length || !s.hasKey) return s.keys
  return { [s.provider ?? DEFAULT_PROVIDER]: { hasKey: s.hasKey, keyHint: s.keyHint } }
}

// ---------- AI providers and their models ----------

export const ModelOptionSchema = z.object({ id: z.string(), label: z.string().nullish().transform((v) => v ?? '') })
export type ModelOption = z.infer<typeof ModelOptionSchema>

export const ProviderSchema = z.object({
  id: z.string(),
  label: z.string(),
  kind: z.string().default('openai_compat'),
  keyUrl: z.string().nullish().transform((v) => v ?? ''),
  keyPrefix: z.string().nullish().transform((v) => v ?? ''),
  defaultModel: z.string(),
  models: z.array(ModelOptionSchema).default([]),
  needsKey: z.boolean().default(true),
  serverKey: z.boolean().default(false),
})
export type Provider = z.infer<typeof ProviderSchema>

const ProvidersSchema = z.object({ providers: z.array(ProviderSchema), defaultProvider: z.string().nullish().transform((v) => v ?? '') })
export interface ProviderCatalog { providers: Provider[]; defaultProvider: string; source: 'server' | 'builtin' }

const ModelListSchema = z.object({ models: z.array(ModelOptionSchema), source: z.enum(['live', 'static']).catch('static') })
export type ModelList = z.infer<typeof ModelListSchema>

const m = (id: string, label = id): ModelOption => ({ id, label })
const p = (id: string, label: string, keyUrl: string, keyPrefix: string, models: ModelOption[]): Provider =>
  ({ id, label, kind: id === 'gemini' ? 'gemini' : 'openai_compat', keyUrl, keyPrefix, defaultModel: models[0].id, models, needsKey: true, serverKey: false })

/** Used only when GET /api/providers fails (older server, network); the server's own catalog always wins. */
export const BUILTIN_PROVIDERS: Provider[] = [
  p('openrouter', 'OpenRouter', 'https://openrouter.ai/keys', 'sk-or-v1-', [
    m('google/gemini-3.8-flash', 'Gemini 3.8 Flash'), m('google/gemini-3.7-flash', 'Gemini 3.7 Flash'),
    m('google/gemini-3.6-flash', 'Gemini 3.6 Flash'), m('google/gemini-3.5-flash-lite', 'Gemini 3.5 Flash Lite'),
  ]),
  p('gemini', 'Google Gemini', 'https://aistudio.google.com/apikey', 'AIza', [
    m('gemini-3.8-flash', 'Gemini 3.8 Flash'), m('gemini-3.7-flash', 'Gemini 3.7 Flash'),
    m('gemini-3.6-flash', 'Gemini 3.6 Flash'), m('gemini-3.5-flash-lite', 'Gemini 3.5 Flash Lite'),
  ]),
  p('openai', 'OpenAI', 'https://platform.openai.com/api-keys', 'sk-', [m('gpt-4o-mini')]),
  p('anthropic', 'Anthropic', 'https://console.anthropic.com/settings/keys', 'sk-ant-', [m('claude-sonnet-4-5')]),
  p('groq', 'Groq', 'https://console.groq.com/keys', 'gsk_', [m('llama-3.3-70b-versatile')]),
  p('mistral', 'Mistral', 'https://console.mistral.ai/api-keys', '', [m('mistral-small-latest')]),
  p('deepseek', 'DeepSeek', 'https://platform.deepseek.com/api_keys', 'sk-', [m('deepseek-chat')]),
  p('xai', 'xAI', 'https://console.x.ai', 'xai-', [m('grok-4')]),
  p('together', 'Together AI', 'https://api.together.ai/settings/api-keys', '', [m('meta-llama/Llama-3.3-70B-Instruct-Turbo')]),
]

/** The server's provider catalog, or the built-in list when the server cannot give one. Never throws. */
export async function apiProviders(opts: ApiOptions = {}): Promise<ProviderCatalog> {
  try {
    const r = await request('GET', '/api/providers', undefined, ProvidersSchema, { ...opts, provider: undefined, apiKey: undefined })
    if (r.providers.length) {
      const ids = r.providers.map((x) => x.id)
      return { providers: r.providers, defaultProvider: ids.includes(r.defaultProvider) ? r.defaultProvider : ids[0], source: 'server' }
    }
  } catch { /* fall through to the built-in list */ }
  return { providers: BUILTIN_PROVIDERS, defaultProvider: DEFAULT_PROVIDER, source: 'builtin' }
}

/** Live model list for one provider (uses the typed key when given, else the saved or server key). */
export const apiProviderModels = (providerId: string, opts: ApiOptions = {}): Promise<ModelList> =>
  request('GET', `/api/providers/${encodeURIComponent(providerId)}/models`, undefined, ModelListSchema, { ...opts, provider: providerId })

export const HistoryItemSchema = z.object({
  id: z.string(), createdAt: z.string(), company: z.string(), roleTitle: z.string(),
  scoreBefore: z.number().nullable(), scoreAfter: z.number().nullable(),
})
export type HistoryItem = z.infer<typeof HistoryItemSchema>
const HistoryListSchema = z.object({ items: z.array(HistoryItemSchema) })
const HistoryFullSchema = HistoryItemSchema.extend({ data: z.record(z.string(), z.unknown()) })
export type HistoryFull = z.infer<typeof HistoryFullSchema>
export interface HistoryIn { company: string; roleTitle: string; scoreBefore: number | null; scoreAfter: number | null; data: Record<string, unknown> }

export const apiHistoryList = (opts: ApiOptions = {}): Promise<HistoryItem[]> =>
  request('GET', '/api/history', undefined, HistoryListSchema, opts).then((r) => r.items)
export const apiHistoryGet = (id: string, opts: ApiOptions = {}): Promise<HistoryFull> =>
  request('GET', `/api/history/${encodeURIComponent(id)}`, undefined, HistoryFullSchema, opts)
export const apiHistoryAdd = (item: HistoryIn, opts: ApiOptions = {}): Promise<HistoryItem> =>
  request('POST', '/api/history', item, HistoryItemSchema, opts)
export const apiHistoryUpdate = (id: string, item: HistoryIn, opts: ApiOptions = {}): Promise<void> =>
  request('PUT', `/api/history/${encodeURIComponent(id)}`, item, null, opts)
export const apiHistoryDelete = (id: string, opts: ApiOptions = {}): Promise<void> =>
  request('DELETE', `/api/history/${encodeURIComponent(id)}`, undefined, null, opts)
