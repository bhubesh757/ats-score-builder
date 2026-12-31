const KEY = 'kindred-workspace'
let cached = ''

/**
 * A random secret that names this browser's workspace on the server (history, saved settings).
 * The server stores only its SHA-256. Anyone holding this value can read the workspace, so it stays in localStorage.
 */
export function workspaceSecret(): string {
  if (cached) return cached
  try {
    const stored = localStorage.getItem(KEY)
    if (stored && /^[A-Za-z0-9_-]{32,128}$/.test(stored)) return (cached = stored)
  } catch { /* storage disabled: per-tab workspace */ }
  const bytes = new Uint8Array(32)
  crypto.getRandomValues(bytes)
  cached = btoa(String.fromCharCode(...bytes)).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '')
  try { localStorage.setItem(KEY, cached) } catch { /* ignore */ }
  return cached
}
