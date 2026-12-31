/** Manifest helpers shared by the extension build (vite.extension.config.ts) and its tests. No Node types needed. */

export interface Manifest {
  manifest_version: number
  name: string
  version: string
  action?: { default_icon?: Record<string, string>; default_title?: string }
  icons?: Record<string, string>
  side_panel?: { default_path: string }
  background?: { service_worker: string; type?: string }
  permissions?: string[]
  host_permissions?: string[]
  optional_host_permissions?: string[]
  content_scripts?: { js?: string[]; css?: string[] }[]
  web_accessible_resources?: { resources: string[] }[]
  [k: string]: unknown
}

/** Files the extension loads by path from code rather than from the manifest. */
export const INJECTED_FILES = ['content.js'] as const

/** Chrome requires 1-4 dot-separated integers; drops any pre-release suffix from the package version. */
export function chromeVersion(pkgVersion: string): string {
  const v = pkgVersion.split(/[-+]/)[0].split('.').filter((x) => /^\d+$/.test(x)).slice(0, 4)
  return v.length ? v.map((x) => String(Number(x))).join('.') : '0.0.0'
}

export function buildManifest(src: Manifest, pkgVersion: string): Manifest {
  return { ...src, version: chromeVersion(pkgVersion) }
}

/** Every file path the manifest refers to (deduplicated, in a stable order). */
export function referencedFiles(m: Manifest): string[] {
  const out = [
    ...Object.values(m.icons ?? {}),
    ...Object.values(m.action?.default_icon ?? {}),
    ...(m.side_panel ? [m.side_panel.default_path] : []),
    ...(m.background ? [m.background.service_worker] : []),
    ...(m.content_scripts ?? []).flatMap((c) => [...(c.js ?? []), ...(c.css ?? [])]),
    ...(m.web_accessible_resources ?? []).flatMap((w) => w.resources),
  ]
  return [...new Set(out)]
}

const REMOTE_CODE: [RegExp, string][] = [
  [/<script\b[^>]*\bsrc\s*=\s*["']?(?:https?:)?\/\//i, 'remote <script src>'],
  [/<link\b[^>]*\bhref\s*=\s*["']?(?:https?:)?\/\/[^>]*>/i, 'remote <link> (stylesheet or font)'],
  [/\bimport\s*\(\s*["'`](?:https?:)?\/\//, 'dynamic import() of a URL'],
  [/\bfrom\s*["'](?:https?:)?\/\//, 'static import from a URL'],
  [/\bimportScripts\s*\([^)]*["'`](?:https?:)?\/\//, 'importScripts() of a URL'],
  [/\bnew\s+Worker\s*\(\s*["'`](?:https?:)?\/\//, 'Worker from a URL'],
]

/**
 * Problems in one built file: remote code (MV3 forbids it) and, for HTML, inline scripts (the extension CSP blocks
 * them). Plain https links in strings (provider sign-up pages, the API server) are fine: they are not code.
 */
export function codeProblems(fileName: string, text: string): string[] {
  const problems: string[] = []
  if (/\.(m?js|html)$/.test(fileName)) {
    for (const [re, what] of REMOTE_CODE) if (re.test(text)) problems.push(`${fileName}: ${what}`)
  }
  if (fileName.endsWith('.html')) {
    for (const m of text.matchAll(/<script\b([^>]*)>([\s\S]*?)<\/script>/gi)) {
      if (!/\bsrc\s*=/.test(m[1]) || m[2].trim()) problems.push(`${fileName}: inline <script>`)
    }
    if (/\son[a-z]+\s*=\s*["']/i.test(text)) problems.push(`${fileName}: inline event handler attribute`)
  }
  return problems
}

/** Same check the web build runs in CI: no Gemini key name or endpoint may reach a browser bundle. */
export const SECRET_PATTERN = /GEMINI_API_KEY|x-goog-api-key|generativelanguage/
