import { DEFAULT_MODEL, DEFAULT_PROVIDER } from '../api/client'

/**
 * provider: AI provider id (openrouter, gemini, openai, …); model is that provider's own model id.
 * apiKey: the user's own key for `provider`, only when the server cannot store it. Kept only in this browser and
 * sent only to our API, per request.
 */
export interface Settings { provider?: string; model: string; target: number; apiKey?: string }

const K = { provider: 'kindred-provider', model: 'kindred-model', target: 'kindred-target', keys: 'kindred-llm-keys', legacyKey: 'kindred-openrouter-key' }
const THEME_KEY = 'kindred-theme'

export type Theme = 'light' | 'dark'

function get(key: string): string | null {
  try { return localStorage.getItem(key) } catch { return null }
}
function set(key: string, value: string | null) {
  try { if (value === null) localStorage.removeItem(key); else localStorage.setItem(key, value) } catch { /* storage disabled */ }
}

export function loadSettings(): Settings {
  set('kindred-api-key', null) // legacy: earlier versions kept a Gemini key here; it now lives only on the server
  const t = Number(get(K.target))
  // no provider saved: earlier versions only spoke OpenRouter, so a saved model means OpenRouter; otherwise leave it
  // unset and let the app adopt the server's default provider
  const provider = get(K.provider) ?? (get(K.model) ? DEFAULT_PROVIDER : undefined)
  return {
    provider,
    model: migrateModel(provider ?? '', get(K.model)) ?? DEFAULT_MODEL,
    target: Number.isFinite(t) && t >= 50 && t <= 100 ? t : 80,
    apiKey: provider ? loadLocalKeys()[provider] ?? '' : '',
  }
}

/** Earlier versions stored bare Gemini names for OpenRouter; OpenRouter ids carry the vendor ("google/…"). */
export function migrateModel(provider: string, model: string | null | undefined): string | null {
  if (!model) return null
  return provider === 'openrouter' && !model.includes('/') && model.startsWith('gemini') ? `google/${model}` : model
}

/** Saves provider, model and target. apiKey: stored for `provider` when given, removed when '', untouched when undefined. */
export function saveSettings(s: Settings) {
  const provider = s.provider ?? DEFAULT_PROVIDER
  set(K.provider, provider)
  set(K.model, s.model)
  set(K.target, String(s.target))
  if (s.apiKey !== undefined) saveLocalKey(provider, s.apiKey)
}

/** Per-provider keys kept in this browser (only used when the server has no database to store them encrypted). */
export function loadLocalKeys(): Record<string, string> {
  let keys: Record<string, string> = {}
  try {
    const parsed: unknown = JSON.parse(get(K.keys) ?? '{}')
    if (parsed && typeof parsed === 'object') keys = Object.fromEntries(Object.entries(parsed).filter(([, v]) => typeof v === 'string' && v)) as Record<string, string>
  } catch { /* corrupt: start over */ }
  const legacy = get(K.legacyKey)
  if (legacy && !keys.openrouter) keys.openrouter = legacy
  return keys
}

export function saveLocalKey(provider: string, key: string) {
  const keys = loadLocalKeys()
  if (key.trim()) keys[provider] = key.trim()
  else delete keys[provider]
  set(K.keys, Object.keys(keys).length ? JSON.stringify(keys) : null)
  set(K.legacyKey, null)
}

export function clearLocalKeys() {
  set(K.keys, null)
  set(K.legacyKey, null)
}

export function loadTheme(): Theme {
  const stored = get(THEME_KEY)
  if (stored === 'dark' || stored === 'light') return stored
  return typeof window !== 'undefined' && window.matchMedia?.('(prefers-color-scheme: dark)').matches ? 'dark' : 'light'
}

export function saveTheme(theme: Theme) { set(THEME_KEY, theme) }
