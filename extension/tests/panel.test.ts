import { describe, expect, it } from 'vitest'
import { ApiError } from '../../src/api/client'
import { ParseError } from '../../src/parse/errors'
import { abortableFetch, grabErrorMessage, toPanelError, wordCount } from '../src/panel'

const BASE = 'https://nova.tail3f778a.ts.net'

describe('side panel helpers', () => {
  it('maps API errors to inline messages with a next step', () => {
    expect(toPanelError(new ApiError('network', 'x'), BASE).message).toContain(BASE)
    expect(toPanelError(new ApiError('no_key', 'Add a key for OpenRouter.', 400), BASE)).toMatchObject({ message: 'Add a key for OpenRouter.', openPrefs: true })
    expect(toPanelError(new ApiError('server', 'The server returned an error (500).', 500), BASE)).toEqual({ message: 'The server returned an error (500).' })
    expect(toPanelError(new ApiError('timeout' as never, 'Provider timed out', 504), BASE).hint).toMatch(/faster model/)
    expect(toPanelError(new ParseError('unsupported', 'Please upload a PDF, DOCX or TXT file.'), BASE).message).toMatch(/PDF/)
    expect(toPanelError('weird', BASE).message).toMatch(/Something went wrong/)
  })

  it('explains Chrome injection errors', () => {
    expect(grabErrorMessage(new Error('Cannot access contents of the page. Extension manifest must request permission to access the respective host.')).message).toMatch(/access to this tab/)
    expect(grabErrorMessage(new Error('Cannot access a chrome:// URL')).message).toMatch(/does not let extensions/)
    expect(grabErrorMessage(new Error('No active tab')).message).toMatch(/No open tab/)
  })

  it('counts words', () => {
    expect(wordCount('  one two\nthree ')).toBe(3)
    expect(wordCount('')).toBe(0)
  })

  it('cancels a request and says why', async () => {
    const hang: typeof fetch = (_i, init) => new Promise((_, reject) => init?.signal?.addEventListener('abort', () => reject(new Error('aborted'))))
    const c = abortableFetch(hang, 10_000)
    const p = c.fetch('https://x/api')
    c.cancel()
    await expect(p).rejects.toThrow('aborted')
    expect(c.reason()).toBe('cancelled')
    const t = abortableFetch(hang, 5)
    await expect(t.fetch('https://x/api')).rejects.toThrow('aborted')
    expect(t.reason()).toBe('timeout')
  })
})
