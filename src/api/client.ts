import { z } from 'zod'
import {
  AnalyzeResultSchema, FitSchema, OutreachSchema, RewriteResultSchema,
  type AnalyzeResult, type FitResult, type JD, type Outreach, type Resume, type RewriteResult,
} from '../ai/schemas'
import type { ScoreReport } from '../score/scorer'
import { workspaceSecret } from '../lib/workspace'

/** Models the server accepts (it validates against its own allowlist too). */
export const DEFAULT_MODEL = 'gemini-3.8-flash'
export const MODEL_OPTIONS = ['gemini-3.8-flash', 'gemini-3.7-flash', 'gemini-3.6-flash', 'gemini-3.5-flash-lite'] as const

/** '' in dev (Vite proxies /api to the Python backend); the API origin when deployed. */
export const API_BASE: string = (import.meta.env.VITE_API_URL ?? '').replace(/\/+$/, '')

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

/** apiKey: the user's own OpenRouter key, sent in the X-LLM-Key header (the server uses it for that request only). */
export interface ApiOptions { fetch?: typeof fetch; baseUrl?: string; model?: string; apiKey?: string }

async function post<T>(path: string, body: unknown, schema: z.ZodType<T>, opts: ApiOptions): Promise<T> {
  return request('POST', path, { ...(body as object), model: opts.model }, schema, opts)
}

/** Every call carries the browser's workspace secret (X-Workspace) and, when set, the user's key (X-LLM-Key). */
async function request<T>(method: string, path: string, body: unknown, schema: z.ZodType<T> | null, opts: ApiOptions): Promise<T> {
  const f = opts.fetch ?? fetch
  let res: Response
  try {
    res = await f(`${opts.baseUrl ?? API_BASE}${path}`, {
      method,
      headers: {
        'Content-Type': 'application/json',
        'X-Workspace': workspaceSecret(),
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

export const SavedSettingsSchema = z.object({
  model: z.string().nullable(), target: z.number().nullable(), hasKey: z.boolean(), keyHint: z.string().nullable(),
})
export type SavedSettings = z.infer<typeof SavedSettingsSchema>

/** Throws ApiError('storage_disabled') when the server has no database. */
export const apiGetSettings = (opts: ApiOptions = {}): Promise<SavedSettings> =>
  request('GET', '/api/settings', undefined, SavedSettingsSchema, opts)

/** apiKey: a new key (encrypted on the server), '' removes the saved key, undefined keeps it. */
export const apiPutSettings = (s: { model?: string; target?: number; apiKey?: string }, opts: ApiOptions = {}): Promise<SavedSettings> =>
  request('PUT', '/api/settings', s, SavedSettingsSchema, opts)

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
