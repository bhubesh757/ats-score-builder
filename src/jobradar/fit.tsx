import { ExternalLink, FileSearch, TriangleAlert, WandSparkles } from 'lucide-react'
import { useEffect, useState } from 'react'
import type { AnalysisState } from '../pipeline'
import { scoreResume } from '../score/scorer'
import { JobRadarError, type FitLlm, type JobRadarClient } from './api'
import { applyLinks } from './ApplyLinks'
import type { FitCheck as FitResponse, JobLink } from './types'

/** The resume open in the Resume match view. */
export interface FitResume { text: string; name: string; isSample: boolean; target: number; llm?: FitLlm }

/** Scored the same way as the Resume match view (pipeline.analyze), so the numbers agree. */
export function toAnalysis(resumeText: string, r: FitResponse, now?: Date): AnalysisState {
  const { resume, jd, fit, jdText } = r
  return { resumeText, jdText, resume, jd, fit, report: scoreResume({ resume, jd, fit, rawText: resumeText, now }) }
}

/** Same cut-offs as the Resume match view: the target score, then 60. */
export function fitVerdict(total: number, target: number): { label: string; tone: 'good' | 'warn' | 'bad' } {
  if (total >= target) return { label: 'Strong fit', tone: 'good' }
  return total >= 60 ? { label: 'Possible fit', tone: 'warn' } : { label: 'Weak fit', tone: 'bad' }
}

export interface FitProblem { message: string; needsKey: boolean }
export interface FitEntry { analysis?: AnalysisState; problem?: FitProblem }

export function fitProblem(e: unknown): FitProblem {
  if (e instanceof JobRadarError) {
    if (e.kind === 'not_configured') return { message: 'Add an API key in Preferences to check your fit.', needsKey: true }
    return { message: e.message, needsKey: false }
  }
  return { message: 'Something went wrong. Please try again.', needsKey: false }
}

/* Results are kept for the session, so reopening a job shows the last one. A running check is shared. */
const results = new Map<string, FitEntry>()
const running = new Map<string, Promise<FitEntry>>()

export const lastFit = (jobId: string): FitEntry | undefined => results.get(jobId)

export function runFit(client: Pick<JobRadarClient, 'checkFit'>, jobId: string, resumeText: string, llm?: FitLlm): Promise<FitEntry> {
  let p = running.get(jobId)
  if (!p) {
    p = client.checkFit(jobId, resumeText, llm)
      .then((r): FitEntry => ({ analysis: toAnalysis(resumeText, r) }))
      .catch((e): FitEntry => ({ analysis: results.get(jobId)?.analysis, problem: fitProblem(e) }))
      .then((entry) => { results.set(jobId, entry); running.delete(jobId); return entry })
    running.set(jobId, p)
  }
  return p
}

export interface FitActions {
  onTailor: () => void
  onOpenReport: (analysis: AnalysisState) => void
  onUpload: () => void
  onOpenPreferences: () => void
}

export function FitResultView({ analysis, resume, links, jdText, onTailor, onOpenReport }: {
  analysis: AnalysisState; resume: FitResume; links: readonly JobLink[]; jdText?: string
} & Pick<FitActions, 'onTailor' | 'onOpenReport'>) {
  const { report } = analysis
  const verdict = fitVerdict(report.total, resume.target)
  const met = report.requirements.filter((r) => r.status === 'met').slice(0, 4)
  const missing = [...report.requirements.filter((r) => r.status === 'not_met'), ...report.requirements.filter((r) => r.status === 'partial')].slice(0, 4)
  const keywords = report.missingKeywords.slice(0, 6)
  const apply = applyLinks(links)[0]
  const jdChanged = jdText !== undefined && analysis.jdText !== jdText
  const stale = analysis.resumeText !== resume.text || jdChanged
  return (
    <>
      <div className="jr-fit-score">
        <span className={`jr-score big ${verdict.tone}`}>{report.total}</span>
        <div><b className={`jr-${verdict.tone}-text`}>{verdict.label}</b><span className="jr-dim">ATS score out of 100, an estimate. Your target is {resume.target}.</span></div>
      </div>
      {stale && <p className="jr-banner warn">{jdChanged ? 'The job description has changed' : 'Your resume has changed'} since this check. Check again for an up-to-date score.</p>}
      <div className="jr-two">
        <div><h5>You meet</h5>{met.length ? <ul className="jr-reqs">{met.map((r) => <li key={r.requirement}>{r.requirement}</li>)}</ul> : <p className="jr-dim">No requirement is clearly met.</p>}</div>
        <div><h5>Missing</h5>{missing.length ? <ul className="jr-reqs">{missing.map((r) => <li key={r.requirement}>{r.requirement}{r.status === 'partial' && <span className="jr-dim"> (partly met)</span>}</li>)}</ul> : <p className="jr-dim">No stated requirement is missing.</p>}</div>
      </div>
      {keywords.length > 0 && <><h5>Keywords not in your resume</h5><div className="jr-tags warn">{keywords.map((k) => <span key={k.term}>{k.term}</span>)}</div></>}
      <div className="jr-form-actions">
        {apply && <a className="jr-btn primary" href={apply.url} target="_blank" rel="noopener noreferrer">Apply on {apply.label} <ExternalLink size={12} aria-hidden="true" /></a>}
        <button type="button" className="jr-btn" disabled={stale} onClick={() => onOpenReport(analysis)}><FileSearch size={12} aria-hidden="true" /> Open full ATS report</button>
        <button type="button" className="jr-btn" onClick={onTailor}><WandSparkles size={12} aria-hidden="true" /> Tailor resume</button>
      </div>
    </>
  )
}

export function FitCheck({ jobId, hasJd, jdText, links, resume, client, autoStart, onTailor, onOpenReport, onUpload, onOpenPreferences }: {
  jobId: string; hasJd: boolean; jdText?: string; links: readonly JobLink[]; resume: FitResume; client: Pick<JobRadarClient, 'checkFit'>; autoStart?: boolean
} & FitActions) {
  const [entry, setEntry] = useState(() => lastFit(jobId))
  const [loading, setLoading] = useState(() => running.has(jobId))
  const ready = !resume.isSample && !!resume.text.trim()

  function check() {
    setLoading(true)
    return runFit(client, jobId, resume.text, resume.llm).then((e) => { setEntry(e); setLoading(false) })
  }

  useEffect(() => {
    if (ready && hasJd && (running.has(jobId) || (autoStart && !results.get(jobId)?.analysis))) void check()
  }, [jobId, autoStart]) // once per job opened

  return (
    <section className="jr-fit" aria-label="Resume fit" aria-busy={loading}>
      <div className="jr-section-head">
        <h4>Does your resume fit?</h4>
        {ready && <button type="button" className="jr-btn primary" disabled={loading || !hasJd} onClick={() => void check()}>
          {loading ? 'Checking…' : entry?.analysis ? 'Check again' : 'Check fit'}
        </button>}
      </div>
      {!ready ? (
        <div className="jr-banner warn"><TriangleAlert size={14} aria-hidden="true" /><span>Upload your resume in Resume match first.</span>
          <button type="button" className="jr-btn small" onClick={onUpload}>Go to Resume match</button></div>
      ) : !hasJd ? <p className="jr-dim">This job has no description to check against.</p>
        : <p className="jr-dim">Compares {resume.name} with this job description. It is sent to our server and AI provider for this check.</p>}
      {loading && <p className="jr-dim" role="status">Reading the job and your resume. This takes about 10 to 20 seconds.</p>}
      {!loading && entry?.problem && <div className="jr-banner bad" role="alert"><TriangleAlert size={14} aria-hidden="true" /><span>{entry.problem.message}</span>
        {entry.problem.needsKey && <button type="button" className="jr-btn small" onClick={onOpenPreferences}>Open Preferences</button>}</div>}
      {ready && entry?.analysis ? <FitResultView analysis={entry.analysis} resume={resume} links={links} jdText={jdText} onTailor={onTailor} onOpenReport={onOpenReport} />
        : <div className="jr-form-actions"><button type="button" className="jr-btn" onClick={onTailor}><WandSparkles size={12} aria-hidden="true" /> Tailor resume</button></div>}
    </section>
  )
}
