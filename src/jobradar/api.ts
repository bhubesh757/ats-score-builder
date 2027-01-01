import { z } from 'zod'
import { workspaceSecret } from '../lib/workspace'
import { getApiBase } from '../api/client'
import {
  AiAuditSchema, AiBriefSchema, AiPitchSchema, ApplyForgeResultSchema, BulkStatusResultSchema, CheckLinksResultSchema,
  DigestSchema, EnableFreeResultSchema, ExpandedRolesSchema, FitCheckSchema, JobDetailSchema, JobListSchema,
  JobRadarAnalyticsSchema, MarkSentResultSchema, ParsedQuerySchema, PeopleSchema, PreviewResultSchema,
  ProfileSuggestionSchema, RunDetailSchema, RunListSchema, SavedViewListSchema, SavedViewSchema,
  ScanWebsiteResultSchema, SdkInfoSchema, SearchAllResultSchema, SettingsSchema, SkillGapsSchema,
  SourceCoverageSchema, SourceHealthSchema, StartRunResultSchema, StatusSchema, WatchlistListSchema,
  WatchlistSiteSchema,
  type AiAudit, type AiBrief, type AiPitch, type ApplyForgeResult, type BulkStatusResult, type CheckLinksResult,
  type Digest, type EnableFreeResult, type ExpandedRoles, type Filters, type FitCheck, type JobDetail, type JobList,
  type JobRadarAnalytics, type JobStatus, type JobsQuery, type MarkSentResult, type ParsedQuery, type People,
  type PreviewResult, type ProfileSuggestion, type RunDetail, type RunList, type SavedView, type ScanWebsiteResult,
  type SdkInfo, type SearchAllResult, type Settings, type SkillGaps, type SourceCoverage, type SourceHealth,
  type StartRunResult, type Status, type WatchlistSite,
} from './types'

export const JOBRADAR_PATH = '/api/jobradar'
export const TOKEN_KEY = 'jobradar.token'

/** Kinds the contract names, plus the two the client adds ('network', 'invalid_response'). */
export type JobRadarErrorKind =
  | 'auth' | 'not_found' | 'conflict' | 'network' | 'invalid_response' | 'bad_request' | 'server'
  | (string & {})

export class JobRadarError extends Error {
  kind: JobRadarErrorKind
  /** HTTP status; 0 when no response arrived (network failure). */
  status: number
  constructor(kind: JobRadarErrorKind, message: string, status: number) {
    super(message)
    this.name = 'JobRadarError'
    this.kind = kind
    this.status = status
  }
}

export interface JobRadarOptions {
  fetch?: typeof fetch
  /** Origin of the API; defaults to API_BASE. The /api/jobradar prefix is added by the client. */
  baseUrl?: string
  /** Sent as `Authorization: Bearer <token>` when non-empty. */
  token?: string
}

/** The AI choice from Preferences, sent like the Resume match calls so "Check fit" uses the same provider and key. */
export interface FitLlm { provider?: string; model?: string; apiKey?: string }

export function fitHeaders(llm?: FitLlm): Record<string, string> {
  return {
    'X-Workspace': workspaceSecret(),
    ...(llm?.provider?.trim() ? { 'X-LLM-Provider': llm.provider.trim() } : {}),
    ...(llm?.apiKey?.trim() ? { 'X-LLM-Key': llm.apiKey.trim() } : {}),
  }
}

type Method = 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE'

function fallbackKind(status: number): JobRadarErrorKind {
  if (status === 401 || status === 403) return 'auth'
  if (status === 404) return 'not_found'
  if (status === 409) return 'conflict'
  if (status === 400 || status === 422) return 'bad_request'
  return 'server'
}

export async function request<T>(
  method: Method, path: string, schema: z.ZodType<T>, opts: JobRadarOptions, body?: unknown,
  extraHeaders: Record<string, string> = {},
): Promise<T> {
  const f = opts.fetch ?? fetch
  const headers: Record<string, string> = { Accept: 'application/json', ...extraHeaders }
  if (body !== undefined) headers['Content-Type'] = 'application/json'
  const token = opts.token?.trim()
  if (token) headers.Authorization = `Bearer ${token}`
  let res: Response
  try {
    res = await f(`${opts.baseUrl ?? getApiBase()}${JOBRADAR_PATH}${path}`, {
      method,
      headers,
      body: body === undefined ? undefined : JSON.stringify(body),
    })
  } catch {
    throw new JobRadarError('network', 'Could not reach the Job Radar server. Check your connection and try again.', 0)
  }
  const text = await res.text().catch(() => '')
  let json: unknown
  try { json = text ? JSON.parse(text) : undefined } catch { json = undefined }
  if (!res.ok) {
    const e = (json as { error?: { kind?: unknown; message?: unknown } } | undefined)?.error
    const kind = typeof e?.kind === 'string' && e.kind ? e.kind : fallbackKind(res.status)
    const message = typeof e?.message === 'string' && e.message ? e.message : `The server returned an error (${res.status}).`
    throw new JobRadarError(kind, message, res.status)
  }
  const parsed = schema.safeParse(json)
  if (!parsed.success) {
    throw new JobRadarError('invalid_response', 'The server returned a response that could not be understood.', res.status)
  }
  return parsed.data
}

/** Builds `?a=1&b=x`, leaving out undefined, null and empty values. */
export function buildQuery(params: Record<string, string | number | boolean | null | undefined>): string {
  const q = new URLSearchParams()
  for (const [k, v] of Object.entries(params)) {
    if (v === undefined || v === null || v === '' || v === false) continue
    if (typeof v === 'number' && !Number.isFinite(v)) continue
    q.set(k, String(v))
  }
  const s = q.toString()
  return s ? `?${s}` : ''
}

const enc = encodeURIComponent

/** A typed client for every endpoint in docs/job-radar/API.md. */
export function createJobRadarClient(opts: JobRadarOptions = {}) {
  return {
    getStatus: (): Promise<Status> => request('GET', '/status', StatusSchema, opts),
    setPaused: (paused: boolean): Promise<Status> => request('POST', '/pause', StatusSchema, opts, { paused }),

    listJobs: (query: JobsQuery = {}): Promise<JobList> => request('GET', `/jobs${buildQuery({
      status: query.status, decision: query.decision, minScore: query.minScore, source: query.source?.trim(),
      excludeSource: query.excludeSource, q: query.q?.trim(), sort: query.sort, maxAgeDays: query.maxAgeDays,
      remoteOnly: query.remoteOnly, hideClosed: query.hideClosed, hideRejected: query.hideRejected,
      bucket: query.bucket, validity: query.validity, workMode: query.workMode, directOnly: query.directOnly,
      page: query.page, pageSize: query.pageSize,
    })}`, JobListSchema, opts),
    getJob: (id: string): Promise<JobDetail> => request('GET', `/jobs/${enc(id)}`, JobDetailSchema, opts),
    setJobStatus: (id: string, status: JobStatus): Promise<JobDetail> =>
      request('PATCH', `/jobs/${enc(id)}`, JobDetailSchema, opts, { status }),
    bulkSetStatus: (ids: string[], status: JobStatus): Promise<BulkStatusResult> =>
      request('POST', '/jobs/bulk-status', BulkStatusResultSchema, opts, { ids, status }),
    sendToApplyForge: (id: string): Promise<ApplyForgeResult> =>
      request('POST', `/jobs/${enc(id)}/applyforge`, ApplyForgeResultSchema, opts),
    suggestPeople: (id: string): Promise<People> => request('POST', `/jobs/${enc(id)}/people`, PeopleSchema, opts),
    checkFit: (id: string, resumeText: string, llm?: FitLlm): Promise<FitCheck> =>
      request('POST', `/jobs/${enc(id)}/fit`, FitCheckSchema, opts,
        { resumeText, ...(llm?.model ? { model: llm.model } : {}) }, fitHeaders(llm)),
    pasteJob: (url: string, text?: string): Promise<JobDetail> =>
      request('POST', '/jobs/paste', JobDetailSchema, opts, text?.trim() ? { url, text } : { url }),
    checkLinks: (): Promise<CheckLinksResult> => request('POST', '/jobs/check-links', CheckLinksResultSchema, opts),

    scanWebsite: (input: { url: string; label?: string; saveToWatchlist?: boolean; maxPages?: number }): Promise<ScanWebsiteResult> =>
      request('POST', '/scan-website', ScanWebsiteResultSchema, opts, input),
    searchAll: (input: {
      title: string; location?: string; remoteOnly?: boolean; includeWatchlist?: boolean;
      datePosted?: 'all' | 'today' | '3days' | 'week' | 'month'
    }): Promise<SearchAllResult> => request('POST', '/search-all', SearchAllResultSchema, opts, input),

    listWatchlist: (): Promise<{ items: WatchlistSite[] }> => request('GET', '/watchlist', WatchlistListSchema, opts),
    addWatchlistSite: (url: string, label = ''): Promise<WatchlistSite> =>
      request('POST', '/watchlist', WatchlistSiteSchema, opts, { url, label }),
    deleteWatchlistSite: (id: number): Promise<{ ok: boolean }> =>
      request('DELETE', `/watchlist/${enc(String(id))}`, z.object({ ok: z.boolean() }), opts),
    scanWatchlistSite: (id: number): Promise<ScanWebsiteResult> =>
      request('POST', `/watchlist/${enc(String(id))}/scan`, ScanWebsiteResultSchema, opts),

    listViews: (): Promise<{ items: SavedView[] }> => request('GET', '/views', SavedViewListSchema, opts),
    createView: (name: string, query: Record<string, unknown>): Promise<SavedView> =>
      request('POST', '/views', SavedViewSchema, opts, { name, query }),
    deleteView: (id: number): Promise<{ ok: boolean }> =>
      request('DELETE', `/views/${enc(String(id))}`, z.object({ ok: z.boolean() }), opts),

    analytics: (): Promise<JobRadarAnalytics> => request('GET', '/analytics', JobRadarAnalyticsSchema, opts),

    listRuns: (page = 1, pageSize = 20): Promise<RunList> =>
      request('GET', `/runs${buildQuery({ page, pageSize })}`, RunListSchema, opts),
    getRun: (id: number): Promise<RunDetail> => request('GET', `/runs/${enc(String(id))}`, RunDetailSchema, opts),
    startRun: (): Promise<StartRunResult> => request('POST', '/runs', StartRunResultSchema, opts),

    getSettings: (): Promise<Settings> => request('GET', '/settings', SettingsSchema, opts),
    saveSettings: (settings: Settings): Promise<Settings> => request('PUT', '/settings', SettingsSchema, opts, settings),
    previewFilters: (filters: Filters): Promise<PreviewResult> =>
      request('POST', '/settings/preview', PreviewResultSchema, opts, { filters }),

    skillGaps: (limit = 10): Promise<SkillGaps> =>
      request('GET', `/insights/skill-gaps${buildQuery({ limit })}`, SkillGapsSchema, opts),
    sourceHealth: (): Promise<SourceHealth> => request('GET', '/insights/sources', SourceHealthSchema, opts),
    sourceCoverage: (): Promise<SourceCoverage> => request('GET', '/sources/coverage', SourceCoverageSchema, opts),
    enableFreeSources: (): Promise<EnableFreeResult> =>
      request('POST', '/sources/enable-free', EnableFreeResultSchema, opts),
    expandRoles: (title: string, skills: string[] = [], location = ''): Promise<ExpandedRoles> =>
      request('POST', '/ai/expand-roles', ExpandedRolesSchema, opts, { title, skills, location }),
    parseQuery: (query: string): Promise<ParsedQuery> =>
      request('POST', '/ai/parse-query', ParsedQuerySchema, opts, { query }),
    dailyBrief: (): Promise<AiBrief> =>
      request('POST', '/ai/brief', AiBriefSchema, opts),
    aiAudit: (id: string): Promise<AiAudit> =>
      request('POST', `/jobs/${enc(id)}/ai-audit`, AiAuditSchema, opts),
    aiPitch: (id: string): Promise<AiPitch> =>
      request('POST', `/jobs/${enc(id)}/ai-pitch`, AiPitchSchema, opts),
    sdkInfo: (): Promise<SdkInfo> =>
      request('GET', '/sdk/info', SdkInfoSchema, opts),

    getDigest: (): Promise<Digest> => request('GET', '/digest', DigestSchema, opts),
    markDigestSent: (): Promise<MarkSentResult> => request('POST', '/digest/mark-sent', MarkSentResultSchema, opts),

    profileFromResume: (resumeText: string): Promise<ProfileSuggestion> =>
      request('POST', '/profile/from-resume', ProfileSuggestionSchema, opts, { resumeText }),
  }
}

export type JobRadarClient = ReturnType<typeof createJobRadarClient>

/* ---------- API token, kept only in this browser ---------- */

function storage(): Storage | null {
  try { return typeof localStorage === 'undefined' ? null : localStorage } catch { return null }
}

export function loadToken(): string {
  try { return cleanToken(storage()?.getItem(TOKEN_KEY) ?? '') } catch { return '' }
}

/** Accepts a pasted `JOBRADAR_TOKEN=…` line, quotes or stray spaces, and keeps only the token itself. */
export function cleanToken(raw: string): string {
  return raw.trim().replace(/^(export\s+)?JOBRADAR_TOKEN\s*=\s*/i, '').trim().replace(/^(['"])(.*)\1$/, '$2').replace(/^Bearer\s+/i, '').trim()
}

export function saveToken(token: string): void {
  const s = storage()
  if (!s) return
  try {
    const t = cleanToken(token)
    if (t) s.setItem(TOKEN_KEY, t)
    else s.removeItem(TOKEN_KEY)
  } catch { /* storage disabled */ }
}
