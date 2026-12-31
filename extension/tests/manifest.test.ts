import { describe, expect, it } from 'vitest'
import srcManifest from '../manifest.json'
import { buildManifest, chromeVersion, codeProblems, INJECTED_FILES, referencedFiles, type Manifest } from '../build/manifest'
import { ICON_SIZES, iconPixels, iconPng } from '../build/icons'
import { crc32 } from '../../src/export/zip'

const env = (globalThis as unknown as { process?: { env: Record<string, string | undefined>; cwd(): string } }).process
type Fs = { existsSync(p: string): boolean; readFileSync(p: string, enc: string): string }
const fsName = 'node:fs'
const fs = (await import(/* @vite-ignore */ fsName)) as Fs
const repo = env?.cwd() ?? '.'

const manifest = buildManifest(srcManifest as Manifest, '0.4.1')

describe('extension manifest', () => {
  it('is MV3 with the side panel, the five permissions and only the nova host', () => {
    expect(manifest.manifest_version).toBe(3)
    expect(manifest.version).toBe('0.4.1')
    expect(manifest.side_panel?.default_path).toBe('sidepanel.html')
    expect(manifest.background).toEqual({ service_worker: 'background.js', type: 'module' })
    expect(manifest.permissions).toEqual(['sidePanel', 'storage', 'activeTab', 'scripting', 'contextMenus'])
    expect(manifest.host_permissions).toEqual(['https://nova.tail3f778a.ts.net/*'])
    expect(manifest.optional_host_permissions).toEqual(['https://*/*'])
    expect(manifest.content_scripts).toBeUndefined() // the content script is injected on demand only
    expect(String((manifest.content_security_policy as { extension_pages: string }).extension_pages)).not.toMatch(/unsafe-eval|unsafe-inline|https?:/)
  })

  it('names every icon size and the files the build produces', () => {
    expect(referencedFiles(manifest).sort()).toEqual([
      'background.js', 'icons/icon128.png', 'icons/icon16.png', 'icons/icon32.png', 'icons/icon48.png', 'sidepanel.html',
    ])
    expect(Object.keys(manifest.icons ?? {}).map(Number)).toEqual([...ICON_SIZES])
  })

  it('every referenced file has a source the build turns into it', () => {
    const sources: Record<string, string> = {
      'sidepanel.html': 'extension/sidepanel.html',
      'background.js': 'extension/src/background.ts',
      'content.js': 'extension/src/content.ts',
    }
    for (const f of [...referencedFiles(manifest), ...INJECTED_FILES]) {
      if (f.startsWith('icons/')) continue // drawn at build time by extension/build/icons.ts
      expect(sources[f], f).toBeTruthy()
      expect(fs.existsSync(`${repo}/${sources[f]}`), sources[f]).toBe(true)
    }
  })

  it('turns package versions into Chrome versions', () => {
    expect(chromeVersion('0.4.1')).toBe('0.4.1')
    expect(chromeVersion('1.2.3-beta.1')).toBe('1.2.3')
    expect(chromeVersion('01.02.03.04.05')).toBe('1.2.3.4')
  })

  it('flags remote code and inline scripts, but not plain links', () => {
    expect(codeProblems('a.js', 'import("https://cdn.example.com/x.js")')).toHaveLength(1)
    expect(codeProblems('a.js', 'importScripts("https://cdn.example.com/w.js")')).toHaveLength(1)
    expect(codeProblems('a.html', '<script src="https://cdn.example.com/x.js"></script>')).toHaveLength(1)
    expect(codeProblems('a.html', '<script>alert(1)</script>')).toEqual(['a.html: inline <script>'])
    expect(codeProblems('a.html', '<button onclick="x()">')).toHaveLength(1)
    expect(codeProblems('a.html', '<script type="module" crossorigin src="./assets/a.js"></script>')).toEqual([])
    expect(codeProblems('a.js', 'const keyUrl = "https://openrouter.ai/keys"; fetch(`${base}/api/x`)')).toEqual([])
  })
})

describe('extension icons', () => {
  it('writes valid PNG chunks (signature, IHDR, CRCs)', () => {
    const png = iconPng(16, (raw) => raw) // identity "deflate" is enough to check the container
    expect([...png.subarray(0, 8)]).toEqual([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a])
    const dv = new DataView(png.buffer, png.byteOffset)
    let p = 8
    const types: string[] = []
    while (p < png.length) {
      const len = dv.getUint32(p)
      const type = String.fromCharCode(...png.subarray(p + 4, p + 8))
      expect(dv.getUint32(p + 8 + len), type).toBe(crc32(png.subarray(p + 4, p + 8 + len)))
      if (type === 'IHDR') expect([dv.getUint32(p + 8), dv.getUint32(p + 12), png[p + 16], png[p + 17]]).toEqual([16, 16, 8, 6])
      types.push(type)
      p += 12 + len
    }
    expect(types).toEqual(['IHDR', 'IDAT', 'IEND'])
  })

  it('draws a green rounded square with a white k', () => {
    const size = 48
    const px = iconPixels(size)
    const at = (x: number, y: number) => [...px.subarray((y * size + x) * 4, (y * size + x) * 4 + 4)]
    expect(at(0, 0)[3]).toBe(0) // rounded corner is transparent
    expect(at(6, 24)).toEqual([0x44, 0x7a, 0x61, 255]) // green background
    expect(at(Math.round(0.37 * size), Math.round(0.3 * size))).toEqual([255, 255, 255, 255]) // stem of the k
  })
})

// After `npm run build:extension`, also check the real output (skipped when there is no build).
const dist = `${repo}/extension-dist`
describe.skipIf(!fs.existsSync(`${dist}/manifest.json`))('built extension (extension-dist/)', () => {
  it('has every file its manifest references, plus content.js, and no remote code', () => {
    const built = JSON.parse(fs.readFileSync(`${dist}/manifest.json`, 'utf8')) as Manifest
    for (const f of [...referencedFiles(built), ...INJECTED_FILES]) expect(fs.existsSync(`${dist}/${f}`), f).toBe(true)
    const html = fs.readFileSync(`${dist}/sidepanel.html`, 'utf8')
    expect(codeProblems('sidepanel.html', html)).toEqual([])
    expect(fs.readFileSync(`${dist}/content.js`, 'utf8')).toContain('__kindredExtract')
  })
})
