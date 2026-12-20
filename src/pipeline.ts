import { apiAnalyze, apiFit, apiRewrite, ApiError, DEFAULT_MODEL, type ApiOptions } from './api/client'
import type { FitResult, JD, Resume } from './ai/schemas'
import { runFixLoop, type FixResult } from './fix/fixer'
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

const api = (settings: Settings, deps: PipelineDeps): ApiOptions =>
  ({ fetch: deps.fetch, baseUrl: deps.baseUrl, model: settings.model || DEFAULT_MODEL })

/** Resume text + JD text -> structured data (server, Gemini) and a full score report (local, deterministic). */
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
