import { describe, expect, it } from 'vitest'
import { readZip } from '../src/export/zip'
import { analyze, fix, outreach, rolePack } from '../src/pipeline'

/**
 * Real end-to-end run against a running backend, skipped unless DEMO_API is set. It also writes the sample role pack.
 *
 *   cd backend && LLM_PROVIDER=mock uv run uvicorn app.main:app --port 8000      # offline, no key
 *   DEMO_API=http://127.0.0.1:8000 npm run demo:pack                              # writes demo/role-pack-sample.zip
 *
 * Works the same with LLM_PROVIDER=gemini or openai (then the drafts and rewrite come from the real model).
 * The inputs are the made-up resume and JD in demo/; no real person's data.
 */
const env = (globalThis as unknown as { process?: { env: Record<string, string | undefined> } }).process?.env ?? {}
const API = env.DEMO_API

describe.skipIf(!API)('demo role pack (live backend)', () => {
  it('analyses, rewrites, drafts and writes the sample zip', async () => {
    const fsName = 'node:fs/promises'
    const fs = (await import(/* @vite-ignore */ fsName)) as {
      readFile(p: string, enc: string): Promise<string>
      writeFile(p: string, d: Uint8Array): Promise<void>
    }
    const resumeText = await fs.readFile('demo/sample_resume.txt', 'utf8')
    const jdText = await fs.readFile('demo/sample_jd.txt', 'utf8')
    const settings = { model: 'gemini-3.8-flash', target: 80 }
    const deps = { baseUrl: API, now: new Date('2026-12-31T00:00:00Z') }

    const state = await analyze(resumeText, jdText, settings, deps)
    const fixed = await fix(state, [], settings, undefined, deps)
    const drafts = await outreach(state, fixed, { company: 'Northwind Cloud', referrerName: '', jobUrl: '' }, settings, deps)
    const pack = rolePack(state, fixed, drafts, { company: 'Northwind Cloud', now: deps.now })

    expect(fixed.after).toBeGreaterThanOrEqual(fixed.before)
    expect(fixed.error).toBeUndefined()
    expect(drafts.linkedinNote.length).toBeLessThanOrEqual(300)
    const files = readZip(pack.bytes)
    expect(files.map((f) => f.name.split('/')[1].replace(/_.*\./, '_*.'))).toEqual(['CV_*.pdf', 'CV_*.tex', 'Outreach_*.docx', 'Outreach_*.pdf', 'README.txt'])
    expect(files.every((f) => f.crcOk)).toBe(true)

    const out = env.DEMO_PACK_OUT || 'demo/role-pack-sample.zip'
    await fs.writeFile(out, pack.bytes)
    console.log(`score ${fixed.before} -> ${fixed.after}; shortlist ${pack.estimate.shortlist.low}-${pack.estimate.shortlist.high}%; wrote ${out}`)
  })
})
