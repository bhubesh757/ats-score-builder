import { DEFAULT_MODEL } from '../api/client'

export interface Settings { model: string; target: number }

const K = { model: 'kindred-model', target: 'kindred-target' }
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
  return {
    model: get(K.model) ?? DEFAULT_MODEL,
    target: Number.isFinite(t) && t >= 50 && t <= 100 ? t : 80,
  }
}

export function saveSettings(s: Settings) {
  set(K.model, s.model)
  set(K.target, String(s.target))
}

export function loadTheme(): Theme {
  const stored = get(THEME_KEY)
  if (stored === 'dark' || stored === 'light') return stored
  return typeof window !== 'undefined' && window.matchMedia?.('(prefers-color-scheme: dark)').matches ? 'dark' : 'light'
}

export function saveTheme(theme: Theme) { set(THEME_KEY, theme) }
