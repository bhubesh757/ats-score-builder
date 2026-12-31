/**
 * Extension storage. The resume, the job being worked on and the API server live in chrome.storage.local (they stay
 * in the extension and survive the panel closing). Settings, local keys and the workspace secret stay in the
 * extension origin's localStorage through the web app's own src/lib/storage.ts and src/lib/workspace.ts.
 */

/** The subset of chrome.storage.StorageArea used here (promise form), so tests can pass an in-memory fake. */
export interface StorageArea {
  get(keys: string | string[]): Promise<Record<string, unknown>>
  set(items: Record<string, unknown>): Promise<void>
  remove(keys: string | string[]): Promise<void>
}

export const DEFAULT_API = 'https://nova.tail3f778a.ts.net'

export const KEYS = {
  resume: 'kindred.resume',
  job: 'kindred.job',
  apiBase: 'kindred.apiBase',
  /** Written by the service worker for "Use selected text as job description"; the panel picks it up. */
  pendingJob: 'kindred.pendingJob',
} as const

export interface StoredResume { name: string; text: string; savedAt: string }
export interface JobDraft { text: string; title: string; company: string; url: string; referrer: string }
export interface PendingJob { text: string; title: string; url: string; at: number }

export const EMPTY_JOB: JobDraft = { text: '', title: '', company: '', url: '', referrer: '' }

const str = (v: unknown, max: number) => (typeof v === 'string' ? v.slice(0, max) : '')
const isObj = (v: unknown): v is Record<string, unknown> => !!v && typeof v === 'object'

export async function loadResume(area: StorageArea): Promise<StoredResume | null> {
  const v = (await area.get(KEYS.resume))[KEYS.resume]
  if (!isObj(v) || typeof v.text !== 'string' || !v.text.trim()) return null
  return { name: str(v.name, 200) || 'Resume', text: v.text, savedAt: str(v.savedAt, 40) }
}

export async function saveResume(area: StorageArea, name: string, text: string, now = new Date()): Promise<StoredResume> {
  const r: StoredResume = { name: name.slice(0, 200) || 'Resume', text, savedAt: now.toISOString() }
  await area.set({ [KEYS.resume]: r })
  return r
}

export const clearResume = (area: StorageArea) => area.remove(KEYS.resume)

export async function loadJob(area: StorageArea): Promise<JobDraft> {
  const v = (await area.get(KEYS.job))[KEYS.job]
  if (!isObj(v)) return { ...EMPTY_JOB }
  return { text: str(v.text, 50_000), title: str(v.title, 200), company: str(v.company, 120), url: str(v.url, 2000), referrer: str(v.referrer, 80) }
}

export const saveJob = (area: StorageArea, job: JobDraft) => area.set({ [KEYS.job]: job })

/**
 * The origin of a user-entered API server, or null when it is not an https URL (the manifest only allows optional
 * https origins). Paths, queries and trailing slashes are dropped: the client appends /api/... itself.
 */
export function normalizeApiBase(input: string): string | null {
  let u: URL
  try { u = new URL(input.trim()) } catch { return null }
  if (u.protocol !== 'https:') return null
  if (u.username || u.password) return null
  return u.origin
}

/** The match pattern chrome.permissions needs for an API origin. */
export const originPattern = (base: string) => `${new URL(base).origin}/*`

export async function loadApiBase(area: StorageArea): Promise<string> {
  const v = (await area.get(KEYS.apiBase))[KEYS.apiBase]
  return (typeof v === 'string' && normalizeApiBase(v)) || DEFAULT_API
}

export async function saveApiBase(area: StorageArea, input: string): Promise<string> {
  const base = normalizeApiBase(input)
  if (!base) throw new Error('Enter an https:// address, for example https://nova.tail3f778a.ts.net')
  if (base === DEFAULT_API) await area.remove(KEYS.apiBase)
  else await area.set({ [KEYS.apiBase]: base })
  return base
}

/** Reads and removes the job queued by the context menu (only if it is recent: older ones are stale). */
export async function takePendingJob(area: StorageArea, now = Date.now(), maxAgeMs = 10 * 60_000): Promise<PendingJob | null> {
  const v = (await area.get(KEYS.pendingJob))[KEYS.pendingJob]
  if (v === undefined) return null
  await area.remove(KEYS.pendingJob)
  if (!isObj(v) || typeof v.text !== 'string' || !v.text.trim()) return null
  const at = typeof v.at === 'number' ? v.at : 0
  if (now - at > maxAgeMs) return null
  return { text: v.text.slice(0, 50_000), title: str(v.title, 200), url: str(v.url, 2000), at }
}

/** An in-memory StorageArea (tests, and a fallback when chrome.storage is unavailable). */
export function memoryArea(seed: Record<string, unknown> = {}): StorageArea & { data: Record<string, unknown> } {
  const data: Record<string, unknown> = structuredClone(seed)
  const list = (k: string | string[]) => (Array.isArray(k) ? k : [k])
  return {
    data,
    async get(keys) { return Object.fromEntries(list(keys).filter((k) => k in data).map((k) => [k, structuredClone(data[k])])) },
    async set(items) { Object.assign(data, structuredClone(items)) },
    async remove(keys) { for (const k of list(keys)) delete data[k] },
  }
}
