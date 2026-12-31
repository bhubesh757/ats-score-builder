// Packs extension-dist/ into extension-dist.zip with the repo's own zip writer (src/export/zip.ts, no dependency).
// Node 22.18+ loads the .ts file directly (type stripping). Usage: node scripts/zip-extension.mjs [dir] [out.zip]
import { readdirSync, readFileSync, statSync, writeFileSync, existsSync } from 'node:fs'
import { join, relative, resolve, sep } from 'node:path'
import { createZip, readZip } from '../src/export/zip.ts'

const dir = resolve(process.argv[2] ?? 'extension-dist')
const out = resolve(process.argv[3] ?? 'extension-dist.zip')
if (!existsSync(join(dir, 'manifest.json'))) {
  console.error(`No ${join(dir, 'manifest.json')}. Run npm run build:extension first.`)
  process.exit(1)
}

const walk = (d) => readdirSync(d).sort().flatMap((n) => (statSync(join(d, n)).isDirectory() ? walk(join(d, n)) : [join(d, n)]))
// manifest.json first, at the zip root, as the Chrome Web Store expects
const name = (f) => relative(dir, f).split(sep).join('/')
const files = walk(dir).sort((a, b) => Number(name(b) === 'manifest.json') - Number(name(a) === 'manifest.json'))
const entries = files.map((f) => ({ name: name(f), data: new Uint8Array(readFileSync(f)) }))
const bytes = createZip(entries)
const check = readZip(bytes)
if (check.length !== entries.length || check.some((e) => !e.crcOk)) {
  console.error('Zip self-check failed')
  process.exit(1)
}
writeFileSync(out, bytes)
console.log(`Wrote ${relative(process.cwd(), out)}: ${entries.length} files, ${(bytes.length / 1024).toFixed(0)} KB`)
