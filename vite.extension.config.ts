/**
 * Chrome extension build (Manifest V3): `npm run build:extension` -> extension-dist/.
 * - side panel (extension/sidepanel.html) and the service worker (background.js, an ES module)
 * - content.js, built separately as an IIFE so it can be injected more than once with chrome.scripting
 * - manifest.json (version from package.json) and PNG icons drawn at build time
 * - the pdf.js worker is bundled as a local file (src/parse/pdf.ts imports it with ?worker&url): no remote code
 * The build fails if a file the manifest names is missing, or if any HTML/JS has remote code, inline scripts or the
 * Gemini key/endpoint strings that CI also bans from the web bundle.
 */
import { build, defineConfig, type Plugin } from 'vite'
import { existsSync, readdirSync, readFileSync, statSync } from 'node:fs'
import { join, relative, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { deflateSync } from 'node:zlib'
import { buildManifest, codeProblems, INJECTED_FILES, referencedFiles, SECRET_PATTERN, type Manifest } from './extension/build/manifest'
import { ICON_SIZES, iconPng } from './extension/build/icons'

const repo = fileURLToPath(new URL('.', import.meta.url))
const root = resolve(repo, 'extension')
const outDir = resolve(repo, 'extension-dist')
const DEFAULT_API = 'https://nova.tail3f778a.ts.net'

function walk(dir: string): string[] {
  return readdirSync(dir).flatMap((n) => {
    const p = join(dir, n)
    return statSync(p).isDirectory() ? walk(p) : [p]
  })
}

/** Throws with every problem found in the built extension. */
function verify(dir: string) {
  const manifest = JSON.parse(readFileSync(join(dir, 'manifest.json'), 'utf8')) as Manifest
  const problems: string[] = []
  for (const f of [...referencedFiles(manifest), ...INJECTED_FILES]) if (!existsSync(join(dir, f))) problems.push(`missing ${f}`)
  for (const file of walk(dir)) {
    const name = relative(dir, file)
    if (!/\.(m?js|html|css|json)$/.test(name)) continue
    const text = readFileSync(file, 'utf8')
    problems.push(...codeProblems(name, text))
    if (SECRET_PATTERN.test(text)) problems.push(`${name}: Gemini key name or endpoint`)
  }
  if (problems.length) throw new Error(`Extension build check failed:\n- ${problems.join('\n- ')}`)
}

function extensionPlugin(): Plugin {
  return {
    name: 'kindred-extension',
    apply: 'build',
    generateBundle() {
      const src = JSON.parse(readFileSync(join(root, 'manifest.json'), 'utf8')) as Manifest
      const pkg = JSON.parse(readFileSync(join(repo, 'package.json'), 'utf8')) as { version: string }
      this.emitFile({ type: 'asset', fileName: 'manifest.json', source: JSON.stringify(buildManifest(src, pkg.version), null, 2) + '\n' })
      for (const size of ICON_SIZES) {
        this.emitFile({ type: 'asset', fileName: `icons/icon${size}.png`, source: iconPng(size, (raw) => new Uint8Array(deflateSync(raw, { level: 9 }))) })
      }
    },
    async closeBundle() {
      await build({
        configFile: false,
        root,
        logLevel: 'warn',
        publicDir: false,
        build: {
          outDir,
          emptyOutDir: false,
          target: 'chrome116',
          lib: { entry: join(root, 'src/content.ts'), formats: ['iife'], name: 'kindredContent', fileName: () => 'content.js' },
        },
      })
      verify(outDir)
    },
  }
}

export default defineConfig({
  root,
  base: './',
  publicDir: false,
  // the side panel starts on this server; the user can pick another in the panel (stored in chrome.storage.local)
  define: { 'import.meta.env.VITE_API_URL': JSON.stringify(DEFAULT_API) },
  worker: { format: 'es' },
  plugins: [extensionPlugin()],
  build: {
    outDir,
    emptyOutDir: true,
    target: 'chrome116',
    modulePreload: { polyfill: false },
    chunkSizeWarningLimit: 2000,
    rollupOptions: {
      input: { sidepanel: join(root, 'sidepanel.html'), background: join(root, 'src/background.ts') },
      output: { entryFileNames: (chunk) => (chunk.name === 'background' ? 'background.js' : 'assets/[name]-[hash].js') },
    },
  },
})
