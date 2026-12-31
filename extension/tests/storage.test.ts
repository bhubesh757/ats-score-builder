import { describe, expect, it } from 'vitest'
import {
  DEFAULT_API, KEYS, clearResume, loadApiBase, loadJob, loadResume, memoryArea, normalizeApiBase, originPattern,
  saveApiBase, saveJob, saveResume, takePendingJob,
} from '../src/storage'

const NOW = new Date('2026-12-31T10:00:00Z')

describe('extension storage adapter', () => {
  it('saves, loads and removes the resume', async () => {
    const area = memoryArea()
    expect(await loadResume(area)).toBeNull()
    const saved = await saveResume(area, 'Priya_CV.pdf', 'PRIYA\nEngineer', NOW)
    expect(saved).toEqual({ name: 'Priya_CV.pdf', text: 'PRIYA\nEngineer', savedAt: '2026-12-31T10:00:00.000Z' })
    expect(await loadResume(area)).toEqual(saved)
    await clearResume(area)
    expect(await loadResume(area)).toBeNull()
    expect(area.data).toEqual({})
  })

  it('ignores a corrupt or empty stored resume', async () => {
    expect(await loadResume(memoryArea({ [KEYS.resume]: 'oops' }))).toBeNull()
    expect(await loadResume(memoryArea({ [KEYS.resume]: { name: 'x', text: '   ' } }))).toBeNull()
    expect(await loadResume(memoryArea({ [KEYS.resume]: { text: 'body' } }))).toMatchObject({ name: 'Resume', text: 'body' })
  })

  it('round-trips the job draft and fills missing fields', async () => {
    const area = memoryArea()
    expect(await loadJob(area)).toEqual({ text: '', title: '', company: '', url: '', referrer: '' })
    const job = { text: 'JD', title: 'Data Engineer', company: 'Fernleaf', url: 'https://example.org/j/1', referrer: 'Dana' }
    await saveJob(area, job)
    expect(await loadJob(area)).toEqual(job)
    expect(await loadJob(memoryArea({ [KEYS.job]: { text: 'only text', title: 5 } }))).toEqual({ text: 'only text', title: '', company: '', url: '', referrer: '' })
  })

  it('normalises API server addresses to an https origin', () => {
    expect(normalizeApiBase(' https://nova.tail3f778a.ts.net/ ')).toBe(DEFAULT_API)
    expect(normalizeApiBase('https://api.example.org/some/path?q=1')).toBe('https://api.example.org')
    expect(normalizeApiBase('http://api.example.org')).toBeNull()
    expect(normalizeApiBase('http://localhost:8000')).toBeNull()
    expect(normalizeApiBase('https://user:pw@api.example.org')).toBeNull()
    expect(normalizeApiBase('not a url')).toBeNull()
    expect(originPattern('https://api.example.org')).toBe('https://api.example.org/*')
  })

  it('stores only a non-default API server', async () => {
    const area = memoryArea()
    expect(await loadApiBase(area)).toBe(DEFAULT_API)
    expect(await saveApiBase(area, 'https://api.example.org/')).toBe('https://api.example.org')
    expect(await loadApiBase(area)).toBe('https://api.example.org')
    await saveApiBase(area, DEFAULT_API)
    expect(area.data[KEYS.apiBase]).toBeUndefined()
    await expect(saveApiBase(area, 'ftp://x')).rejects.toThrow(/https/)
    expect(await loadApiBase(memoryArea({ [KEYS.apiBase]: 'javascript:alert(1)' }))).toBe(DEFAULT_API)
  })

  it('takes the context-menu job once, and drops stale ones', async () => {
    const now = NOW.getTime()
    const area = memoryArea({ [KEYS.pendingJob]: { text: 'Selected JD', title: 'Tab', url: 'https://example.org', at: now - 1000 } })
    expect(await takePendingJob(area, now)).toEqual({ text: 'Selected JD', title: 'Tab', url: 'https://example.org', at: now - 1000 })
    expect(await takePendingJob(area, now)).toBeNull()
    const stale = memoryArea({ [KEYS.pendingJob]: { text: 'old', at: now - 60 * 60_000 } })
    expect(await takePendingJob(stale, now)).toBeNull()
    expect(stale.data[KEYS.pendingJob]).toBeUndefined()
  })
})
