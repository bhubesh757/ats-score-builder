/**
 * Job-description extractors. Pure functions over a minimal DOM interface, so they run on a real `Document` in the
 * content script and on small fake DOMs in tests (no jsdom). Only simple CSS selectors are used: tag, .class, #id,
 * [attr], [attr="v"], [attr*="v"], compounds of those, the descendant combinator and comma lists.
 */

export interface El {
  readonly tagName: string
  readonly textContent: string | null
  /** Present on real HTMLElements; keeps line breaks the way the page shows them. */
  readonly innerText?: string
  getAttribute(name: string): string | null
  querySelector(selector: string): El | null
  querySelectorAll(selector: string): ArrayLike<El>
}

export interface Doc {
  readonly title: string
  readonly body: El | null
  readonly location?: { readonly href: string; readonly hostname: string }
  querySelector(selector: string): El | null
  querySelectorAll(selector: string): ArrayLike<El>
  getSelection?(): { toString(): string } | null
}

export type JobSource =
  | 'selection' | 'linkedin' | 'indeed' | 'naukri' | 'greenhouse' | 'lever' | 'workday' | 'wellfound' | 'generic' | 'body'

export interface JobGrab { text: string; title: string; company: string; url: string; source: JobSource }

/** The longest JD we keep; anything longer is almost certainly the whole page. */
export const MAX_JD_CHARS = 20_000
/** A selection shorter than this is treated as an accidental click, not a job description. */
export const MIN_SELECTION_CHARS = 20
const MIN_JD_CHARS = 200

/** Trims each line, collapses runs of spaces and blank lines. */
export function cleanText(raw: string): string {
  return raw
    .replace(/\r\n?/g, '\n')
    .replace(/[\t\u00a0 ]+/g, ' ')
    .split('\n').map((l) => l.trim()).join('\n')
    .replace(/\n{3,}/g, '\n\n')
    .trim()
}

const textOf = (el: El | null | undefined): string => (el ? cleanText(el.innerText ?? el.textContent ?? '') : '')
const oneLine = (s: string) => s.replace(/\s+/g, ' ').trim()

function first(root: Pick<Doc, 'querySelector'>, selectors: string[]): El | null {
  for (const s of selectors) {
    const el = root.querySelector(s)
    if (el && textOf(el)) return el
  }
  return null
}

const firstText = (doc: Doc, selectors: string[]) => oneLine(textOf(first(doc, selectors)))
const meta = (doc: Doc, prop: string) => oneLine(doc.querySelector(`meta[property="${prop}"]`)?.getAttribute('content') ?? doc.querySelector(`meta[name="${prop}"]`)?.getAttribute('content') ?? '')

interface SiteRule {
  id: Exclude<JobSource, 'selection' | 'generic' | 'body'>
  host: RegExp
  description: string[]
  title: string[]
  company: string[]
  /** Fallback when no company element is found (for example from the host name or page title). */
  companyFrom?: (doc: Doc, host: string) => string
  /** Some sites split the JD over several sections: join every match instead of taking the first. */
  joinAll?: boolean
}

const titleAfterLast = (sep: string) => (doc: Doc) => {
  const i = doc.title.lastIndexOf(sep)
  return i >= 0 ? oneLine(doc.title.slice(i + sep.length)) : ''
}

const titleBefore = (sep: string) => (doc: Doc) => {
  const parts = doc.title.split(sep)
  return parts.length > 1 ? oneLine(parts[0]) : ''
}

export const SITES: SiteRule[] = [
  {
    id: 'linkedin',
    host: /(^|\.)linkedin\.com$/,
    description: ['.jobs-description__content', '.jobs-description-content__text', '#job-details', '.show-more-less-html__markup', '.description__text'],
    title: ['.job-details-jobs-unified-top-card__job-title h1', '.jobs-unified-top-card__job-title', 'h1.top-card-layout__title', '.topcard__title', 'h1'],
    company: ['.job-details-jobs-unified-top-card__company-name a', '.job-details-jobs-unified-top-card__company-name', '.jobs-unified-top-card__company-name', '.topcard__org-name-link'],
  },
  {
    id: 'indeed',
    host: /(^|\.)indeed\.[a-z.]+$/,
    description: ['#jobDescriptionText', '.jobsearch-jobDescriptionText'],
    title: ['[data-testid="jobsearch-JobInfoHeader-title"]', 'h1.jobsearch-JobInfoHeader-title', 'h1'],
    company: ['[data-testid="inlineHeader-companyName"] a', '[data-testid="inlineHeader-companyName"]', '[data-company-name="true"]', '.jobsearch-CompanyInfoContainer a'],
  },
  {
    id: 'naukri',
    host: /(^|\.)naukri\.com$/,
    description: ['[class*="dang-inner-html"]', 'section[class*="job-desc"]', '.job-desc'],
    title: ['h1[class*="jd-header-title"]', '.jd-header-title', 'h1'],
    company: ['[class*="jd-header-comp-name"] a', '.jd-header-comp-name a', '[class*="jd-header-comp-name"]'],
  },
  {
    id: 'greenhouse',
    host: /(^|\.)greenhouse\.io$/,
    description: ['.job__description', '#content', '.job-post-content'],
    title: ['.job__title h1', '.app-title', 'h1.section-header', 'h1'],
    company: ['.company-name'],
    // page titles read "Job Application for <role> at <company>"
    companyFrom: (doc) => meta(doc, 'og:site_name') || titleAfterLast(' at ')(doc),
  },
  {
    id: 'lever',
    host: /(^|\.)lever\.co$/,
    description: ['[data-qa="job-description"]', '.section.page-centered'],
    title: ['.posting-headline h2', 'h2'],
    company: [],
    companyFrom: (doc) => titleBefore(' - ')(doc) || oneLine(doc.querySelector('.main-header-logo img')?.getAttribute('alt') ?? ''),
    joinAll: true,
  },
  {
    id: 'workday',
    host: /(^|\.)(myworkdayjobs|myworkdaysite|workday)\.com$/,
    description: ['[data-automation-id="jobPostingDescription"]'],
    title: ['[data-automation-id="jobPostingHeader"]', 'h2', 'h1'],
    company: ['[data-automation-id="company"]'],
    companyFrom: (doc, host) => meta(doc, 'og:site_name') || capitalize(host.split('.')[0]),
  },
  {
    id: 'wellfound',
    host: /(^|\.)(wellfound|angel)\.co(m)?$/,
    description: ['[data-test="JobDescription"]', '[class*="jobDescription"]', '[class*="description"]'],
    title: ['h1', 'h2'],
    company: ['a[href*="/company/"]'],
  },
]

const capitalize = (s: string) => (s && s !== 'www' ? s.charAt(0).toUpperCase() + s.slice(1) : '')

const JD_CUES = [
  'responsibilit', 'requirement', 'qualification', 'experience', 'you will', "you'll", 'about the role', 'about you',
  'what we', 'skills', 'benefits', 'job description', 'nice to have', 'preferred', 'must have', 'years of',
]

/** How many distinct JD cue phrases a text contains (a cheap "does this look like a job description" signal). */
export function jdCueCount(text: string): number {
  const t = text.toLowerCase()
  return JD_CUES.filter((c) => t.includes(c)).length
}

const clip = (s: string) => (s.length > MAX_JD_CHARS ? s.slice(0, MAX_JD_CHARS).trimEnd() : s)

/**
 * Generic fallback: among main/article/section/description-like blocks, the one that looks most like a JD (cue
 * phrases, then length). Falls back to main or article, then the whole body text.
 */
export function genericJd(doc: Doc): { text: string; source: 'generic' | 'body' } {
  const selectors = ['article', 'main', '[role="main"]', 'section', '[class*="description"]', '[id*="description"]', '[class*="job"]']
  let best = ''
  let bestScore = 0
  for (const sel of selectors) {
    for (const el of Array.from(doc.querySelectorAll(sel))) {
      const text = textOf(el)
      if (text.length < MIN_JD_CHARS) continue
      const cues = jdCueCount(text)
      if (cues < 2) continue
      // prefer more cues; among similar blocks prefer the longer one, but not a whole-page wrapper (capped length)
      const score = cues * 1000 + Math.min(text.length, MAX_JD_CHARS) / 10
      if (score > bestScore) { best = text; bestScore = score }
    }
  }
  if (best) return { text: clip(best), source: 'generic' }
  const container = textOf(doc.querySelector('main')) || textOf(doc.querySelector('article'))
  if (container) return { text: clip(container), source: 'generic' }
  return { text: clip(textOf(doc.body)), source: 'body' }
}

function siteFor(host: string): SiteRule | undefined {
  return SITES.find((s) => s.host.test(host))
}

function pageTitle(doc: Doc): string {
  return firstText(doc, ['h1']) || meta(doc, 'og:title') || oneLine(doc.title)
}

/**
 * The job description on this page, plus its title, company and URL. A selection (at least MIN_SELECTION_CHARS)
 * always wins; otherwise the site's own extractor, then the generic fallback.
 */
export function extractJob(doc: Doc, url = doc.location?.href ?? ''): JobGrab {
  let host = ''
  try { host = new URL(url).hostname.toLowerCase() } catch { host = doc.location?.hostname ?? '' }
  const site = siteFor(host)
  const title = (site && firstText(doc, site.title)) || pageTitle(doc)
  const company = (site && (firstText(doc, site.company) || site.companyFrom?.(doc, host))) || meta(doc, 'og:site_name')
  const meta_ = { title: title.slice(0, 200), company: company.replace(/^at\s+/i, '').slice(0, 120), url }

  const selection = cleanText(doc.getSelection?.()?.toString() ?? '')
  if (selection.length >= MIN_SELECTION_CHARS) return { ...meta_, text: clip(selection), source: 'selection' }

  if (site) {
    let text = ''
    if (site.joinAll) {
      const parts: string[] = []
      for (const sel of site.description) for (const el of Array.from(doc.querySelectorAll(sel))) {
        const t = textOf(el)
        if (t && !parts.includes(t)) parts.push(t)
      }
      text = parts.join('\n\n')
    } else {
      text = textOf(first(doc, site.description))
    }
    if (text.length >= 50) return { ...meta_, text: clip(text), source: site.id }
  }
  return { ...meta_, ...genericJd(doc) }
}
