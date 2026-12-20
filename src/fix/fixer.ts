import type { Change, FitResult, JD, Resume, RewriteResult } from '../ai/schemas'
import { scoreResume, type ScoreReport } from '../score/scorer'
import { MAX_ITERATIONS, MIN_GAIN } from '../score/weights'

export interface FixerDeps {
  /**
   * Ask the server to rewrite `resume`. The server runs the fabrication guard against `original` (the user's
   * untouched resume) and sends violations back to the model once; `guard.ok === false` means it still failed
   * and `resume` is the unchanged input.
   */
  rewrite(args: { resume: Resume; original: Resume; jd: JD; report: ScoreReport; tickedSkills: string[] }): Promise<RewriteResult>
  /** Requirements-fit judgement (P3) for a candidate resume. */
  assess(resume: Resume, jd: JD): Promise<FitResult>
  now?: Date
}

export type StopReason = 'already_at_target' | 'target_reached' | 'min_gain' | 'max_iterations' | 'guard_failed' | 'no_improvement'

export interface IterationLog { n: number; scoreBefore: number; scoreAfter: number; accepted: boolean; guardViolations: string[] }
export interface Gap { kind: 'keyword' | 'years' | 'requirement'; term: string; reason: string; points?: number; canTick: boolean }

export interface FixResult {
  before: number
  after: number
  resume: Resume
  report: ScoreReport
  changes: Change[]
  iterations: IterationLog[]
  gaps: Gap[]
  stopReason: StopReason
  error?: string
}

export interface FixParams {
  original: Resume
  originalReport: ScoreReport
  jd: JD
  tickedSkills: string[]
  target: number
  maxIterations?: number
  minGain?: number
}

/** Honest list of what is still missing, with reasons. */
export function computeGaps(report: ScoreReport, jd: JD, tickedSkills: string[] = []): Gap[] {
  const gaps: Gap[] = []
  const ticked = new Set(tickedSkills.map((s) => s.toLowerCase()))
  if (jd.yearsRequired && report.years.shown < jd.yearsRequired) {
    gaps.push({
      kind: 'years', term: `${jd.yearsRequired}+ years`, canTick: false,
      reason: `The role asks for ${jd.yearsRequired}+ years; your resume shows ${report.years.shown}. This cannot be changed honestly.`,
    })
  }
  for (const r of report.requirements.filter((x) => x.status !== 'met')) {
    gaps.push({
      kind: 'requirement', term: r.requirement, canTick: false,
      reason: r.status === 'partial' ? 'Only partly shown in your resume.' : 'No supporting evidence found in your resume.',
    })
  }
  for (const m of report.missingKeywords) {
    if (ticked.has(m.term.toLowerCase())) continue
    gaps.push({
      kind: 'keyword', term: m.term, points: m.points, canTick: !m.evidenceInResume,
      reason: m.evidenceInResume
        ? 'Related experience is in your resume, but this exact term is not stated.'
        : 'No evidence found in your resume. Add it only if you really have it.',
    })
  }
  return gaps
}

/** fix -> guard -> re-score, at most `maxIterations` times; stops at target or when the gain is under `minGain`. */
export async function runFixLoop(
  p: FixParams,
  deps: FixerDeps,
  onProgress?: (msg: string) => void,
): Promise<FixResult> {
  const maxIter = p.maxIterations ?? MAX_ITERATIONS
  const minGain = p.minGain ?? MIN_GAIN
  let current = p.original
  let report = p.originalReport
  const changes: Change[] = []
  const iterations: IterationLog[] = []
  let stopReason: StopReason = report.total >= p.target ? 'already_at_target' : 'max_iterations'
  let error: string | undefined

  for (let n = 1; n <= maxIter && report.total < p.target; n++) {
    onProgress?.(`Rewrite ${n} of ${maxIter}: asking Gemini for a tailored version...`)
    const out = await deps.rewrite({ resume: current, original: p.original, jd: p.jd, report, tickedSkills: p.tickedSkills })
    if (!out.guard.ok) {
      onProgress?.(`Rewrite ${n}: blocked by the fabrication check.`)
      iterations.push({ n, scoreBefore: report.total, scoreAfter: report.total, accepted: false, guardViolations: out.guard.violations })
      error = `The rewrite was blocked because it added facts that are not in your resume (${out.guard.violations[0] ?? 'unverified content'}). Your original is kept.`
      stopReason = 'guard_failed'
      break
    }
    onProgress?.(`Rewrite ${n}: re-scoring...`)
    const fit = await deps.assess(out.resume, p.jd)
    const next = scoreResume({ resume: out.resume, jd: p.jd, fit, now: deps.now })
    const gain = next.total - report.total
    const accepted = next.total > report.total
    iterations.push({ n, scoreBefore: report.total, scoreAfter: next.total, accepted, guardViolations: [] })
    if (accepted) { current = out.resume; report = next; changes.push(...out.changes) }
    if (report.total >= p.target) { stopReason = 'target_reached'; break }
    if (!accepted) { stopReason = 'no_improvement'; break }
    if (gain < minGain) { stopReason = 'min_gain'; break }
    stopReason = 'max_iterations'
  }

  return {
    before: p.originalReport.total,
    after: report.total,
    resume: current,
    report,
    changes,
    iterations,
    gaps: computeGaps(report, p.jd, p.tickedSkills),
    stopReason,
    error,
  }
}
