import type { JD } from '../ai/schemas'
import type { ScoreReport } from '../score/scorer'

/**
 * Chance of being shortlisted and of getting an online assessment (OA) for one role.
 *
 * This is a rule of thumb built from the score report, NOT a prediction from any employer or a model trained on
 * hiring outcomes. It exists to help decide where to spend effort (and whether to ask for a referral), so it shows a
 * range, a band and the reasons behind it rather than one precise number.
 */

export type Band = 'Low' | 'Moderate' | 'Good' | 'Strong'
export interface Range { low: number; high: number; mid: number; band: Band }

export interface ChanceEstimate {
  shortlist: Range
  oa: Range
  withReferral: { shortlist: Range; oa: Range }
  /** 0-1 composite the ranges are built from. */
  fitIndex: number
  helps: string[]
  hurts: string[]
  nextSteps: string[]
  label: string
}

export const ESTIMATE_LABEL =
  'Estimate only. Built from this ATS report with fixed rules, not from any employer or real hiring data. Treat it as a guide for where to spend effort.'

const clamp = (n: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, n))
const round = (n: number) => Math.round(n)

export function band(mid: number): Band {
  return mid >= 60 ? 'Strong' : mid >= 35 ? 'Good' : mid >= 15 ? 'Moderate' : 'Low'
}

function range(mid: number): Range {
  const m = clamp(round(mid), 1, 90)
  const spread = Math.max(4, round(m * 0.2))
  return { low: clamp(m - spread, 1, 95), high: clamp(m + spread, 1, 95), mid: m, band: band(m) }
}

/** Share of must-haves met (partial counts half); 1 when the JD lists none. */
export function requirementRatio(report: ScoreReport): number {
  const items = report.requirements
  if (!items.length) return 1
  return items.reduce((a, i) => a + (i.status === 'met' ? 1 : i.status === 'partial' ? 0.5 : 0), 0) / items.length
}

/** 1 when the resume shows the years asked for; falls off with the gap, hard when 2+ years short. */
export function yearsFactor(report: ScoreReport): number {
  const { shown, required } = report.years
  if (!required || required <= 0) return 1
  if (shown >= required) return 1
  const gap = required - shown
  const f = shown / required
  return gap >= 2 ? f * 0.5 : f
}

export function estimateChances(report: ScoreReport, jd: JD): ChanceEstimate {
  const ats = clamp(report.total / 100, 0, 1)
  const req = requirementRatio(report)
  const years = yearsFactor(report)
  const parse = clamp(report.breakdown.parse.score / report.breakdown.parse.max, 0, 1)
  const fitIndex = clamp(0.45 * ats + 0.3 * req + 0.15 * years + 0.1 * parse, 0, 1)

  // Cold applications: shortlist rates are low even for good fits, so the curve is convex. A referral raises the
  // odds by about 1.6x at the same fit (a common rule of thumb, capped). Many companies send an OA to most shortlisted
  // candidates and to some screened-in applicants, so the OA chance sits a little above the shortlist chance.
  const shortMid = 5 + 45 * fitIndex ** 2
  const oaMid = Math.min(85, shortMid * 1.2 + 5)
  const refShort = Math.min(75, shortMid * 1.6)
  const refOa = Math.min(88, refShort * 1.15 + 5)

  const helps: string[] = []
  const hurts: string[] = []
  if (report.total >= 80) helps.push(`ATS score ${report.total}/100 is at or above the usual 80 target.`)
  else hurts.push(`ATS score ${report.total}/100 is below the usual 80 target.`)
  const n = report.requirements.length
  if (n) {
    const met = report.requirements.filter((i) => i.status === 'met').length
    ;(req >= 0.75 ? helps : hurts).push(`${met} of ${n} must-have requirements are clearly shown.`)
  }
  const { shown, required } = report.years
  if (required) {
    if (shown >= required) helps.push(`Your resume shows ${shown} years; the role asks for ${required}+.`)
    else hurts.push(`The role asks for ${required}+ years and your resume shows ${shown}. Some screens filter on this.`)
  }
  if (parse >= 0.8) helps.push('The resume parses cleanly, so an ATS can read it.')
  else hurts.push(`Format issues may stop an ATS reading it: ${report.parseIssues[0] ?? 'see the parse health card'}.`)
  const topMissing = report.missingKeywords.slice(0, 3).map((m) => m.term)
  if (topMissing.length) hurts.push(`Highest-value keywords still missing: ${topMissing.join(', ')}.`)
  if (jd.seniority && /senior|lead|principal|staff/i.test(jd.seniority)) hurts.push(`The role is marked ${jd.seniority}; check it matches your level.`)

  const nextSteps: string[] = []
  if (topMissing.length) nextSteps.push('Add the missing keywords only where they are true, then re-score.')
  nextSteps.push('Ask for a referral: it usually matters more than a few ATS points.')
  if (required && shown < required) nextSteps.push('Lead with your strongest projects to offset the years gap, or pick roles closer to your level.')
  nextSteps.push('Prepare for the OA: practise timed DSA problems and any tools the JD names.')

  return {
    shortlist: range(shortMid),
    oa: range(oaMid),
    withReferral: { shortlist: range(refShort), oa: range(refOa) },
    fitIndex: Math.round(fitIndex * 100) / 100,
    helps,
    hurts,
    nextSteps,
    label: ESTIMATE_LABEL,
  }
}
