/** Pure helpers for the side panel (kept out of the React file so they can be unit-tested). */
import { ApiError } from '../../src/api/client'
import { ParseError } from '../../src/parse/errors'
import type { JobSource } from './extract'

export interface PanelError { message: string; hint?: string; openPrefs?: boolean }

/** Turns anything thrown by the API, the parser or Chrome into an inline message with a next step. */
export function toPanelError(e: unknown, apiBase: string): PanelError {
  if (e instanceof ApiError) {
    const kind: string = e.kind
    if (kind === 'network') return { message: `Could not reach the server at ${apiBase}.`, hint: 'Check that this computer is on your Tailscale network and the server is running, or change the server below.' }
    if (kind === 'no_key' || kind === 'auth') return { message: e.message, hint: 'Add or check your API key in Preferences.', openPrefs: true }
    if (kind === 'quota') return { message: e.message, hint: 'Try again later, or pick another provider or model in Preferences.', openPrefs: true }
    if (kind === 'timeout') return { message: e.message || 'The AI provider took too long to answer.', hint: 'Try again, or pick a faster model in Preferences.' }
    return { message: e.message }
  }
  if (e instanceof ParseError) return { message: e.message }
  if (e instanceof Error && e.message) return { message: e.message }
  return { message: 'Something went wrong. Please try again.' }
}

/** Chrome's executeScript errors, in words the user can act on. */
export function grabErrorMessage(e: unknown): PanelError {
  const msg = e instanceof Error ? e.message : String(e ?? '')
  if (/chrome:\/\/|chrome-extension:\/\/|webstore|extensions gallery|edge:\/\//i.test(msg)) {
    return { message: 'Chrome does not let extensions read this page.', hint: 'Open the job posting in a normal tab, or paste the description below.' }
  }
  if (/cannot access|permission|activeTab|host/i.test(msg)) {
    return {
      message: 'Chrome has not given Kindred access to this tab yet.',
      hint: 'Click the Kindred icon in the toolbar while the job page is open, then press Grab again. Or select the text, right-click and choose "Use selected text as job description".',
    }
  }
  if (/no tab|no active tab/i.test(msg)) return { message: 'No open tab was found.', hint: 'Click on the job page first, then press Grab again.' }
  return { message: 'Could not read this page.', hint: 'Select the job description, right-click and choose "Use selected text as job description", or paste it below.' }
}

export const SOURCE_LABEL: Record<JobSource, string> = {
  selection: 'your selection', linkedin: 'LinkedIn', indeed: 'Indeed', naukri: 'Naukri', greenhouse: 'Greenhouse',
  lever: 'Lever', workday: 'Workday', wellfound: 'Wellfound', generic: 'the main text of the page', body: 'the whole page (check it)',
}

export const wordCount = (s: string) => s.trim().split(/\s+/).filter(Boolean).length

/** How long a single API call may take before the panel gives up (the fix loop makes several calls). */
export const REQUEST_TIMEOUT_MS = 120_000

/**
 * A fetch that can be cancelled by the user and times out per request. `reason()` says why it stopped, so the panel
 * can tell "Cancelled" apart from a real network error.
 */
export function abortableFetch(base: typeof fetch = fetch, timeoutMs = REQUEST_TIMEOUT_MS) {
  const ctrl = new AbortController()
  let why: '' | 'cancelled' | 'timeout' = ''
  const f: typeof fetch = (input, init) => {
    const timer = setTimeout(() => { why = 'timeout'; ctrl.abort() }, timeoutMs)
    return base(input, { ...init, signal: ctrl.signal }).finally(() => clearTimeout(timer))
  }
  return {
    fetch: f,
    cancel() { why = 'cancelled'; ctrl.abort() },
    reason: () => why,
  }
}
