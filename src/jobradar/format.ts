import type {
  Decision, Filters, JobStatus, JobSummary, LogLevel, RunLog, RunStatus, ScoreBreakdown, Status, Totals,
} from './types'

export type Tone = 'good' | 'warn' | 'bad' | 'info' | 'muted'

/* ---------- time ---------- */

/** "just now", "5 min ago", "3 h ago", "2 d ago"; future times read "in 3 h". '—' for null or bad input. */
export function relativeTime(iso: string | null | undefined, now: number = Date.now()): string {
  if (!iso) return '—'
  const t = Date.parse(iso)
  if (Number.isNaN(t)) return '—'
  const diff = now - t
  const abs = Math.abs(diff)
  const future = diff < 0
  if (abs < 45_000) return future ? 'in a moment' : 'just now'
  let text: string
  if (abs < 3_600_000) text = `${Math.max(1, Math.round(abs / 60_000))} min`
  else if (abs < 86_400_000) text = `${Math.round(abs / 3_600_000)} h`
  else text = `${Math.round(abs / 86_400_000)} d`
  return future ? `in ${text}` : `${text} ago`
}

/** 850 → "850 ms", 3200 → "3.2 s", 125000 → "2 min 5 s", 3780000 → "1 h 3 min". '—' for null. */
export function formatDuration(ms: number | null | undefined): string {
  if (ms === null || ms === undefined || !Number.isFinite(ms) || ms < 0) return '—'
  if (ms < 1000) return `${Math.round(ms)} ms`
  if (ms < 60_000) {
    const s = ms / 1000
    return `${s < 10 ? s.toFixed(1).replace(/\.0$/, '') : Math.round(s)} s`
  }
  if (ms < 3_600_000) {
    const m = Math.floor(ms / 60_000)
    const s = Math.round((ms % 60_000) / 1000)
    return s ? `${m} min ${s} s` : `${m} min`
  }
  const h = Math.floor(ms / 3_600_000)
  const m = Math.round((ms % 3_600_000) / 60_000)
  return m ? `${h} h ${m} min` : `${h} h`
}

/** 24-hour clock time ("18:00") in the given IANA time zone (the browser's when omitted). */
export function formatClock(iso: string | null | undefined, timeZone?: string): string {
  if (!iso) return '—'
  const t = Date.parse(iso)
  if (Number.isNaN(t)) return '—'
  try {
    return new Intl.DateTimeFormat('en-GB', { hour: '2-digit', minute: '2-digit', hourCycle: 'h23', timeZone }).format(t)
  } catch {
    return new Intl.DateTimeFormat('en-GB', { hour: '2-digit', minute: '2-digit', hourCycle: 'h23' }).format(t)
  }
}

/** "31 Dec, 18:00" in the given time zone. */
export function formatDateTime(iso: string | null | undefined, timeZone?: string): string {
  if (!iso) return '—'
  const t = Date.parse(iso)
  if (Number.isNaN(t)) return '—'
  const o: Intl.DateTimeFormatOptions = { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit', hourCycle: 'h23' }
  try { return new Intl.DateTimeFormat('en-GB', { ...o, timeZone }).format(t) } catch { return new Intl.DateTimeFormat('en-GB', o).format(t) }
}

/* ---------- labels and tones ---------- */

export const RUN_STATUS_LABEL: Record<RunStatus, string> = {
  queued: 'Queued', running: 'Running', success: 'Success', partial: 'Partial',
  failed: 'Failed', interrupted: 'Interrupted', skipped: 'Skipped',
}
const RUN_STATUS_TONE: Record<RunStatus, Tone> = {
  queued: 'info', running: 'info', success: 'good', partial: 'warn', failed: 'bad', interrupted: 'bad', skipped: 'muted',
}
export function runStatusTone(s: RunStatus): Tone { return RUN_STATUS_TONE[s] ?? 'muted' }
export function isRunActive(s: RunStatus): boolean { return s === 'queued' || s === 'running' }

export const JOB_STATUS_LABEL: Record<JobStatus, string> = {
  new: 'New', shortlisted: 'Shortlisted', dismissed: 'Dismissed', sent_to_applyforge: 'Sent to ApplyForge',
  applied: 'Applied', assessment: 'Assessment', interview: 'Interview', offer: 'Offer', rejected: 'Rejected',
}
const JOB_STATUS_TONE: Record<JobStatus, Tone> = {
  new: 'info', shortlisted: 'good', dismissed: 'muted', sent_to_applyforge: 'good', applied: 'good',
  assessment: 'warn', interview: 'warn', offer: 'good', rejected: 'bad',
}
export function jobStatusTone(s: JobStatus): Tone { return JOB_STATUS_TONE[s] ?? 'muted' }

export const DECISION_LABEL: Record<Decision, string> = { match: 'Match', review: 'Review', rejected: 'Rejected' }
export function decisionTone(d: Decision): Tone { return d === 'match' ? 'good' : d === 'review' ? 'warn' : 'muted' }

export function logLevelTone(level: LogLevel): Tone {
  return level === 'error' ? 'bad' : level === 'warning' ? 'warn' : level === 'info' ? 'info' : 'muted'
}

export function sourceStatusTone(s: 'ok' | 'failed' | 'skipped'): Tone { return s === 'ok' ? 'good' : s === 'failed' ? 'bad' : 'muted' }

/** Tone of a 0-100 score against the match/review thresholds (defaults 70/50 when unknown). */
export function scoreTone(score: number, thresholds: { match: number; review: number } = { match: 70, review: 50 }): Tone {
  if (score >= thresholds.match) return 'good'
  if (score >= thresholds.review) return 'warn'
  return 'bad'
}

/* ---------- job status moves (mirror of the PATCH table in API.md) ---------- */

export const JOB_TRANSITIONS: Readonly<Record<JobStatus, readonly JobStatus[]>> = {
  new: ['shortlisted', 'dismissed'],
  dismissed: ['new'],
  shortlisted: ['new', 'dismissed', 'sent_to_applyforge'],
  sent_to_applyforge: ['applied', 'shortlisted'],
  applied: ['assessment', 'interview', 'rejected'],
  assessment: ['interview', 'rejected'],
  interview: ['offer', 'rejected'],
  offer: [],
  rejected: [],
}

export function allowedNextStatuses(status: JobStatus): JobStatus[] { return [...(JOB_TRANSITIONS[status] ?? [])] }
export function canTransition(from: JobStatus, to: JobStatus): boolean { return (JOB_TRANSITIONS[from] ?? []).includes(to) }
/** "Send to ApplyForge" is offered for shortlisted jobs and (idempotently) for ones already sent. */
export function canSendToApplyForge(status: JobStatus): boolean { return status === 'shortlisted' || status === 'sent_to_applyforge' }

/* ---------- lists in text inputs ---------- */

/** "a, b\nc" → ['a','b','c']: trims, drops blanks, removes case-insensitive duplicates (first one kept). */
export function parseList(text: string): string[] {
  const seen = new Set<string>()
  const out: string[] = []
  for (const raw of text.split(/[,\n\r;]+/)) {
    const v = raw.trim()
    if (!v) continue
    const k = v.toLowerCase()
    if (seen.has(k)) continue
    seen.add(k)
    out.push(v)
  }
  return out
}

export function formatList(items: readonly string[]): string { return items.join(', ') }

export function sameList(a: readonly string[], b: readonly string[]): boolean {
  return a.length === b.length && a.every((v, i) => v === b[i])
}

/* ---------- run summary ---------- */

export interface RunSummary { runs: number; ok: number; partial: number; failed: number; successRate: number | null; label: string }

/** Success rate = successful runs / runs that were attempted (skipped runs are not attempts). Interrupted runs count as failed. */
export function runSummary(t: Totals | null | undefined): RunSummary {
  if (!t) return { runs: 0, ok: 0, partial: 0, failed: 0, successRate: null, label: 'No runs yet' }
  const attempted = t.runs - t.skipped
  const successRate = attempted > 0 ? Math.round((t.success / attempted) * 100) : null
  return {
    runs: t.runs,
    ok: t.success,
    partial: t.partial,
    failed: t.failed + t.interrupted,
    successRate,
    label: successRate === null ? 'No runs yet' : `${successRate}% succeeded`,
  }
}

/* ---------- polling ---------- */

export const POLL_ACTIVE_MS = 5_000
export const POLL_IDLE_MS = 60_000

export function nextPollMs(status: Pick<Status, 'activeRunId'> | null | undefined): number {
  return status && status.activeRunId !== null && status.activeRunId !== undefined ? POLL_ACTIVE_MS : POLL_IDLE_MS
}

/** True when the previous status had an active run and the new one does not. */
export function runJustFinished(prev: Pick<Status, 'activeRunId'> | null | undefined, next: Pick<Status, 'activeRunId'>): boolean {
  return !!prev && prev.activeRunId !== null && prev.activeRunId !== undefined && (next.activeRunId === null || next.activeRunId === undefined)
}

/* ---------- score breakdown ---------- */

export const BREAKDOWN_MAX: Record<keyof ScoreBreakdown, number> = { skills: 40, experience: 20, title: 15, domain: 15, company: 10 }
const BREAKDOWN_LABEL: Record<keyof ScoreBreakdown, string> = {
  skills: 'Skills', experience: 'Experience', title: 'Title', domain: 'Domain', company: 'Company',
}

export interface BreakdownRow { key: keyof ScoreBreakdown; label: string; value: number; max: number; pct: number }

export function breakdownRows(b: ScoreBreakdown): BreakdownRow[] {
  return (Object.keys(BREAKDOWN_MAX) as (keyof ScoreBreakdown)[]).map((key) => {
    const max = BREAKDOWN_MAX[key]
    const value = Math.max(0, Math.min(max, b[key] ?? 0))
    return { key, label: BREAKDOWN_LABEL[key], value, max, pct: Math.round((value / max) * 100) }
  })
}

/* ---------- jobs and logs ---------- */

export type JobSortKey = 'score' | 'title' | 'company' | 'lastSeenAt' | 'status'

/** Stable sort; score and lastSeenAt default to descending, text columns to ascending. */
export function sortJobs<T extends JobSummary>(jobs: readonly T[], key: JobSortKey, dir: 'asc' | 'desc' = key === 'score' || key === 'lastSeenAt' ? 'desc' : 'asc'): T[] {
  const sign = dir === 'asc' ? 1 : -1
  return jobs
    .map((j, i) => ({ j, i }))
    .sort((a, b) => {
      let c: number
      if (key === 'score') c = a.j.score - b.j.score
      else if (key === 'lastSeenAt') c = (Date.parse(a.j.lastSeenAt) || 0) - (Date.parse(b.j.lastSeenAt) || 0)
      else c = String(a.j[key]).localeCompare(String(b.j[key]), undefined, { sensitivity: 'base' })
      return c * sign || a.i - b.i
    })
    .map((x) => x.j)
}

/** The URL when it is http(s), else '' (so a stored link can never run script when clicked). */
export function safeUrl(url: string | null | undefined): string {
  if (!url) return ''
  try {
    const u = new URL(url)
    return u.protocol === 'http:' || u.protocol === 'https:' ? u.href : ''
  } catch { return '' }
}

/** First usable http(s) link of a job, or ''. */
export function primaryUrl(job: Pick<JobSummary, 'links'>): string {
  for (const l of job.links) { const u = safeUrl(l.url); if (u) return u }
  return ''
}

export function filterLogs(logs: readonly RunLog[], f: { source?: string; minLevel?: LogLevel } = {}): RunLog[] {
  const order: LogLevel[] = ['debug', 'info', 'warning', 'error']
  const min = f.minLevel ? order.indexOf(f.minLevel) : 0
  return logs.filter((l) => (!f.source || l.source === f.source) && order.indexOf(l.level) >= min)
}

/** Unique sources across jobs, sorted. */
export function jobSources(jobs: readonly Pick<JobSummary, 'sources'>[]): string[] {
  return [...new Set(jobs.flatMap((j) => j.sources))].sort()
}

/* ---------- schedule ---------- */

export const DEFAULT_HOURS = [0, 6, 12, 18]

export function toggleHour(hours: readonly number[], h: number): number[] {
  const set = new Set(hours)
  if (set.has(h)) set.delete(h)
  else if (Number.isInteger(h) && h >= 0 && h <= 23) set.add(h)
  return [...set].sort((a, b) => a - b)
}

export function formatHours(hours: readonly number[]): string {
  return hours.length ? [...hours].sort((a, b) => a - b).map((h) => `${String(h).padStart(2, '0')}:00`).join(', ') : 'No runs scheduled'
}

/* ---------- settings validation ---------- */

/** Problems that would make a filter save pointless; [] when fine. */
export function validateFilters(f: Filters): string[] {
  const errs: string[] = []
  const { match, review } = f.thresholds
  if (![match, review].every((n) => Number.isFinite(n) && n >= 0 && n <= 100)) errs.push('Thresholds must be between 0 and 100.')
  else if (review > match) errs.push('The review threshold must not be above the match threshold.')
  for (const [k, label] of [['maxMinExperience', 'Max years asked'], ['stretchExperience', 'Stretch years'], ['maxAgeDays', 'Max age (days)']] as const) {
    if (!Number.isFinite(f[k]) || f[k] < 0) errs.push(`${label} must be zero or more.`)
  }
  return errs
}

/** Message shown when /status cannot be loaded. */
export function statusErrorMessage(e: { kind: string; status?: number }): string {
  if (e.kind === 'not_found') return 'Job Radar is turned off on this server (set JOBRADAR_ENABLED=true).'
  if (e.kind === 'auth') return 'This server needs a Job Radar API token. Add it below; it is kept only in this browser.'
  if (e.kind === 'network') return 'Could not reach the Job Radar server.'
  return 'Job Radar could not load its status.'
}

/** True when every source of a job is the made-up sample feed ('sample:greenhouse', ...). A real link makes it real. */
export function isSampleJob(sources: readonly string[]): boolean {
  return sources.length > 0 && sources.every((s) => s === 'samples' || s.startsWith('sample:'))
}
