import { apiAnalyze, apiFit, apiOutreach, apiRewrite, ApiError, DEFAULT_MODEL, type ApiOptions, type OutreachInput } from './api/client'
import type { FitResult, JD, Outreach, Resume } from './ai/schemas'
import { computeGaps, runFixLoop, type FixResult } from './fix/fixer'
import { buildRolePack, type RolePack } from './export/rolePack'
import type { Settings } from './lib/storage'
import { scoreResume, type ScoreReport } from './score/scorer'

export type { Settings }
export { DEFAULT_MODEL, ApiError }

export interface AnalysisState {
  resumeText: string
  jdText: string
  resume: Resume
  jd: JD
  fit: FitResult
  report: ScoreReport
}

export interface PipelineDeps { fetch?: typeof fetch; baseUrl?: string; now?: Date }

const api = (settings: Settings, deps: PipelineDeps): ApiOptions => ({
  fetch: deps.fetch,
  baseUrl: deps.baseUrl,
  provider: settings.provider || undefined,
  model: settings.model || DEFAULT_MODEL,
  apiKey: settings.apiKey || undefined,
})

/** Resume text + JD text -> structured data (server, the chosen AI provider) and a full score report (local, deterministic). */
export async function analyze(resumeText: string, jdText: string, settings: Settings, deps: PipelineDeps = {}): Promise<AnalysisState> {
  const { resume, jd, fit } = await apiAnalyze(resumeText, jdText, api(settings, deps))
  const report = scoreResume({ resume, jd, fit, rawText: resumeText, now: deps.now })
  return { resumeText, jdText, resume, jd, fit, report }
}

/** Runs the fix loop (iterate, re-score locally) from the original resume with the user's confirmed extra skills. */
export async function fix(
  state: AnalysisState,
  tickedSkills: string[],
  settings: Settings,
  onProgress?: (msg: string) => void,
  deps: PipelineDeps = {},
): Promise<FixResult> {
  const opts = api(settings, deps)
  return runFixLoop(
    { original: state.resume, originalReport: state.report, jd: state.jd, tickedSkills, target: settings.target },
    {
      now: deps.now,
      assess: (resume, jd) => apiFit(resume, jd, opts),
      rewrite: (args) => apiRewrite(args, opts),
    },
    onProgress,
  )
}

/** The resume to use for a role: the accepted rewrite when there is one, else the original. */
export const tailoredResume = (state: AnalysisState, fixed?: FixResult | null): Resume => fixed?.resume ?? state.resume

/** Referral email + LinkedIn drafts for the tailored resume (server: P5 + guard). Drafts only; nothing is sent. */
export async function outreach(
  state: AnalysisState,
  fixed: FixResult | null | undefined,
  input: OutreachInput,
  settings: Settings,
  deps: PipelineDeps = {},
): Promise<Outreach> {
  return apiOutreach({ resume: tailoredResume(state, fixed), jd: state.jd, ...input }, api(settings, deps))
}

/** One zip per role: tailored resume, before/after ATS report, OA estimate and the outreach drafts. */
export function rolePack(
  state: AnalysisState,
  fixed: FixResult | null | undefined,
  drafts: Outreach | null | undefined,
  extra: { company?: string; jobUrl?: string; now?: Date; editedText?: string | null } = {},
): RolePack {
  return buildRolePack({
    original: state.resume,
    tailored: tailoredResume(state, fixed),
    jd: state.jd,
    before: state.report,
    after: fixed?.report ?? state.report,
    changes: fixed?.changes ?? [],
    gaps: fixed?.gaps ?? computeGaps(state.report, state.jd),
    outreach: drafts,
    company: extra.company,
    jobUrl: extra.jobUrl,
    guardViolations: fixed?.iterations.flatMap((i) => i.guardViolations) ?? [],
    generatedAt: extra.now,
    editedText: extra.editedText ?? undefined,
  })
}
