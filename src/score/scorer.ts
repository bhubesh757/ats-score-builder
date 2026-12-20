import type { FitResult, JD, Resume } from '../ai/schemas'
import { resumeToText } from '../lib/resumeText'
import { parseHealth } from '../parse/parseHealth'
import { containsSequence, hasPartialEvidence, matchKeyword, stemTokens, tokenize } from './keywords'
import { stem } from './stem'
import { type Category, MAX, MUST_HAVE_MULTIPLIER } from './weights'

export interface CategoryScore { score: number; max: number; notes: string[] }
export interface MissingKeyword { term: string; weight: number; evidenceInResume: boolean; points: number }
export interface ScoreReport {
  total: number
  breakdown: Record<Category, CategoryScore>
  matchedKeywords: string[]
  missingKeywords: MissingKeyword[]
  parseIssues: string[]
  topFixes: string[]
  years: { shown: number; required?: number }
  requirements: FitResult['items']
}
export interface ScoreInput {
  resume: Resume
  jd: JD
  fit: FitResult
  /** Original extracted text, used for parse health. Falls back to a rendering of `resume`. */
  rawText?: string
  /** Reference date for "Present" end dates; pass a fixed date for reproducible results. */
  now?: Date
}

const r1 = (n: number) => Math.round(n * 10) / 10
const clamp = (n: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, n))

/* ---------- keyword match (40) ---------- */

interface Kw { term: string; synonyms: string[]; weight: number }

export function jdKeywords(jd: JD): Kw[] {
  const base = jd.keywordsWithSynonyms.filter((k) => k.term.trim())
  if (base.length) return base.map((k) => ({ term: k.term.trim(), synonyms: k.synonyms, weight: k.weight }))
  return [...jd.mustHave.map((t) => ({ term: t, synonyms: [], weight: 3 })), ...jd.niceToHave.map((t) => ({ term: t, synonyms: [], weight: 1 }))]
}

function isMustHave(jd: JD, kw: Kw): boolean {
  const t = stemTokens(kw.term)
  return jd.mustHave.some((m) => containsSequence(stemTokens(m), t)) || kw.weight === 3
}

export function scoreKeywords(resumeText: string, jd: JD, fit?: FitResult) {
  const kws = jdKeywords(jd)
  const max = MAX.keywords
  const items = kws.map((k) => ({ k, w: k.weight * (isMustHave(jd, k) ? MUST_HAVE_MULTIPLIER : 1) }))
  const totalW = items.reduce((a, i) => a + i.w, 0)
  const matched: string[] = []
  const missing: MissingKeyword[] = []
  let got = 0
  for (const { k, w } of items) {
    if (matchKeyword(resumeText, k.term, k.synonyms).matched) { matched.push(k.term); got += w; continue }
    const partialReq = (fit?.items ?? []).some((i) => i.status === 'partial' && containsSequence(stemTokens(i.requirement), stemTokens(k.term)))
    missing.push({
      term: k.term, weight: k.weight,
      evidenceInResume: partialReq || hasPartialEvidence(resumeText, k.term, k.synonyms),
      points: totalW ? r1((max * w) / totalW) : 0,
    })
  }
  missing.sort((a, b) => b.points - a.points)
  const score = totalW ? r1((max * got) / totalW) : 0
  const notes = totalW ? [`${matched.length} of ${kws.length} job keywords found (must-haves count double).`] : ['No keywords could be extracted from the job description.']
  return { score, max, notes, matched, missing }
}

/* ---------- impact (10) and readability (5) ---------- */

const ACTION_VERBS = new Set(`led lead built build designed design developed develop implemented implement created create launched launch delivered deliver improved improve reduced reduce increased increase managed manage owned own drove drive shipped ship architected architect automated automate optimized optimize migrated migrate streamlined streamline established establish spearheaded coordinated coordinate analyzed analyze mentored mentor partnered partner collaborated collaborate integrated integrate scaled scale resolved resolve generated generate negotiated negotiate trained train conducted conduct ran run defined define introduced introduce redesigned redesign refactored refactor deployed deploy maintained maintain secured secure won grew grow cut saved save produced produce planned plan evaluated evaluate researched research tested test wrote write presented present`.split(/\s+/))

const OUTCOME = /\b(improv|reduc|increas|sav|grew|grow|boost|doubl|tripl|cut|accelerat|decreas|eliminat|generat|won|achiev|lift)\w*/i

export function allBullets(resume: Resume): string[] {
  return [...resume.experience.flatMap((e) => e.bullets), ...resume.projects.flatMap((p) => p.bullets)].map((b) => b.trim()).filter(Boolean)
}

export function scoreImpact(resume: Resume): CategoryScore {
  const bullets = allBullets(resume)
  const max = MAX.impact
  if (!bullets.length) return { score: 0, max, notes: ['No experience bullets were found.'] }
  const withMetric = bullets.filter((b) => /\d/.test(b) || OUTCOME.test(b)).length
  const withVerb = bullets.filter((b) => ACTION_VERBS.has(tokenize(b)[0] ?? '')).length
  const mShare = withMetric / bullets.length
  const vShare = withVerb / bullets.length
  const notes = [`${withMetric} of ${bullets.length} bullets show a number or outcome.`, `${withVerb} of ${bullets.length} bullets start with an action verb.`]
  return { score: r1(max * (0.6 * mShare + 0.4 * vShare)), max, notes }
}

export function scoreReadability(resume: Resume): CategoryScore {
  const max = MAX.readability
  const bullets = allBullets(resume)
  const notes: string[] = []
  if (!bullets.length) return { score: 0, max, notes: ['No bullets to assess.'] }
  const okLen = bullets.filter((b) => { const w = b.split(/\s+/).length; return w >= 5 && w <= 32 }).length
  let score = max * (okLen / bullets.length)
  if (okLen < bullets.length) notes.push(`${bullets.length - okLen} bullets are too short or longer than about two lines.`)
  const words = tokenize(resumeToText(resume)).filter((w) => w.length > 3)
  const freq = new Map<string, number>()
  for (const w of words) freq.set(stem(w), (freq.get(stem(w)) ?? 0) + 1)
  const top = [...freq.entries()].sort((a, b) => b[1] - a[1])[0]
  if (top && words.length > 60 && top[1] / words.length > 0.06) { score -= 1.5; notes.push(`"${top[0]}" is repeated very often; this can look like keyword stuffing.`) }
  const starts = new Map<string, number>()
  for (const b of bullets) { const k = tokenize(b).slice(0, 2).join(' '); starts.set(k, (starts.get(k) ?? 0) + 1) }
  const rep = [...starts.entries()].filter(([, c]) => c >= 4)
  if (rep.length) { score -= 1; notes.push(`Several bullets start with the same words ("${rep[0][0]}").`) }
  return { score: r1(clamp(score, 0, max)), max, notes }
}

/* ---------- requirements fit (20) and experience relevance (15) ---------- */

export function scoreRequirementsFit(fit: FitResult): CategoryScore {
  const max = MAX.requirements
  const n = fit.items.length
  if (!n) return { score: max, max, notes: ['The job description lists no explicit must-have requirements.'] }
  const pts = fit.items.reduce((a, i) => a + (i.status === 'met' ? 1 : i.status === 'partial' ? 0.5 : 0), 0)
  const c = (s: string) => fit.items.filter((i) => i.status === s).length
  return { score: r1((max * pts) / n), max, notes: [`${c('met')} met, ${c('partial')} partly met, ${c('not_met')} not met of ${n} requirements.`] }
}

const MONTHS = ['jan', 'feb', 'mar', 'apr', 'may', 'jun', 'jul', 'aug', 'sep', 'oct', 'nov', 'dec']

/** Returns months since year 0, or null when unparseable. */
export function parseMonthIndex(s: string, now: Date, isEnd: boolean): number | null {
  const t = s.toLowerCase().trim()
  if (/present|current|now|ongoing|today/.test(t)) return now.getFullYear() * 12 + now.getMonth()
  const year = t.match(/\b(19|20)\d{2}\b/)
  if (!year) return null
  const y = Number(year[0])
  const mon = MONTHS.findIndex((m) => t.includes(m))
  if (mon >= 0) return y * 12 + mon
  const num = t.match(/\b(0?[1-9]|1[0-2])\s*[/-]\s*(19|20)\d{2}\b/)
  if (num) return y * 12 + Number(num[1]) - 1
  void isEnd
  return y * 12
}

/** Total years of (non-overlapping) experience from dates. */
export function computeYears(experience: Resume['experience'], now: Date = new Date()): number {
  const spans: [number, number][] = []
  for (const e of experience) {
    const s = parseMonthIndex(e.start, now, false)
    const en = parseMonthIndex(e.end, now, true)
    if (s !== null && en !== null && en >= s) spans.push([s, en])
  }
  spans.sort((a, b) => a[0] - b[0])
  let months = 0
  let cur: [number, number] | null = null
  for (const sp of spans) {
    if (!cur) cur = [...sp]
    else if (sp[0] <= cur[1]) cur[1] = Math.max(cur[1], sp[1])
    else { months += cur[1] - cur[0] + 1; cur = [...sp] }
  }
  if (cur) months += cur[1] - cur[0] + 1
  return r1(months / 12)
}

export function scoreExperience(resume: Resume, jd: JD, fit: FitResult, now?: Date) {
  const max = MAX.experience
  const shown = computeYears(resume.experience, now)
  const req = jd.yearsRequired
  const yf = req && req > 0 ? Math.min(1, shown / req) : 1
  const rel = clamp(fit.titleDomainRelevance, 0, 1)
  const notes = [`Title and domain similarity: ${Math.round(rel * 100)}%.`]
  notes.push(req ? `Experience shown: ${shown} years; the job asks for ${req}+.` : `Experience shown: ${shown} years.`)
  return { cat: { score: r1(max * (0.6 * rel + 0.4 * yf)), max, notes } as CategoryScore, shown, required: req }
}

/* ---------- full report ---------- */

const fmtPts = (p: number) => `+${Number(p.toFixed(1))}`

export function scoreResume(input: ScoreInput): ScoreReport {
  const { resume, jd, fit, now } = input
  const text = resumeToText(resume)
  const kw = scoreKeywords(text, jd, fit)
  const health = parseHealth(input.rawText ?? text)
  const exp = scoreExperience(resume, jd, fit, now)
  const breakdown: Record<Category, CategoryScore> = {
    keywords: { score: kw.score, max: kw.max, notes: kw.notes },
    requirements: scoreRequirementsFit(fit),
    experience: exp.cat,
    parse: { score: health.score, max: 10, notes: health.issues.length ? health.issues : ['Parses cleanly.'] },
    impact: scoreImpact(resume),
    readability: scoreReadability(resume),
  }
  const total = Math.round(Object.values(breakdown).reduce((a, c) => a + c.score, 0))

  const fixes: { pts: number; text: string }[] = []
  for (const m of kw.missing) {
    fixes.push({
      pts: m.points,
      text: m.evidenceInResume
        ? `Work "${m.term}" into your wording (${fmtPts(m.points)}); your resume already supports it.`
        : `Add "${m.term}" (${fmtPts(m.points)}) only if you have used it.`,
    })
  }
  const impactGap = breakdown.impact.max - breakdown.impact.score
  if (impactGap >= 1) fixes.push({ pts: impactGap * 0.6, text: `Add numbers or outcomes to more bullets (up to ${fmtPts(impactGap)}), only with real figures.` })
  for (const i of fit.items.filter((x) => x.status !== 'met')) {
    const p = fit.items.length ? (MAX.requirements / fit.items.length) * (i.status === 'partial' ? 0.5 : 1) : 0
    fixes.push({ pts: p, text: `Show evidence for "${i.requirement}" (${fmtPts(p)}) if you have it.` })
  }
  if (health.issues.length) fixes.push({ pts: 10 - health.score, text: `Fix format issues (${fmtPts(10 - health.score)}): ${health.issues[0]}` })
  fixes.sort((a, b) => b.pts - a.pts)

  return {
    total,
    breakdown,
    matchedKeywords: kw.matched,
    missingKeywords: kw.missing,
    parseIssues: health.issues,
    topFixes: fixes.slice(0, 5).map((f) => f.text),
    years: { shown: exp.shown, required: exp.required },
    requirements: fit.items,
  }
}
