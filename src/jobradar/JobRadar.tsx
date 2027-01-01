import { useCallback, useEffect, useMemo, useRef, useState, type Dispatch, type KeyboardEvent, type ReactNode, type SetStateAction } from 'react'
import {
  Bookmark, Bot, CheckCircle2, ChevronLeft, ChevronRight, Clock, Copy, Download, Eye, FileSearch, Globe, KeyRound, Link2, Mail, Pause, Play,
  RefreshCw, Plus, Save, Send, ShieldAlert, Sparkles, Terminal, TriangleAlert, WandSparkles, X, XCircle,
} from 'lucide-react'
import { createJobRadarClient, JobRadarError, loadToken, saveToken, type JobRadarClient } from './api'
import {
  allowedNextStatuses, breakdownRows, canSendToApplyForge, decisionTone, DECISION_LABEL, DEFAULT_HOURS,
  filterLogs, formatClock, formatDateTime, formatDuration, formatHours, formatList, isRunActive, isSampleJob, jobStatusTone,
  JOB_STATUS_LABEL, logLevelTone, nextPollMs, parseList, primaryUrl, relativeTime, runJustFinished,
  runStatusTone, RUN_STATUS_LABEL, runSummary, safeUrl, sameList, sourceStatusTone,
  statusErrorMessage, toggleHour, validateFilters, type Tone,
} from './format'
import {
  DECISIONS, JOB_STATUSES, LOG_LEVELS,
  type AiAudit, type AiBrief, type AiPitch, type ApplyForgeResult, type Decision, type Digest, type ExpandedRoles,
  type JobBucket, type JobDetail, type JobFacets, type JobSort, type JobStatus, type JobSummary, type JobValidity,
  type LogLevel, type ParsedQuery, type PreviewResult, type Run, type RunDetail, type SavedView, type Settings,
  type SkillGaps, type SourceCoverage, type SourceHealth, type Status, type WorkMode,
} from './types'
import { FlowTab } from './flow/FlowTab'
import { ApplyBlock, ApplyChips } from './ApplyLinks'
import { FitCheck, lastFit, type FitResume } from './fit'
import type { AnalysisState } from '../pipeline'
import { PeoplePanel } from './PeoplePanel'
import { PortalsTab, portalDefaults, type PortalSearch } from './PortalsTab'
import { sourceLabel } from './portals'
import { ScanWebsiteModal } from './ScanWebsiteModal'
import { AnalyticsPanel } from './AnalyticsPanel'
import { SdkSetupModal } from './SdkSetupModal'
import './jobradar.css'

export interface TailorJob { title: string; company: string; url: string; jdText: string }
export interface JobRadarProps {
  onTailor: (job: TailorJob) => void
  notify: (msg: string, isError?: boolean) => void
  /** The resume from the Resume match view, for "Check fit". */
  resume: FitResume
  /** Shows an analysis in the Resume match view without running it again. */
  onOpenAnalysis: (job: TailorJob, analysis: AnalysisState) => void
  onUpload: () => void
  onOpenPreferences: () => void
}

type Tab = 'jobs' | 'portals' | 'flow' | 'runs' | 'filters' | 'schedule' | 'insights'
const TABS: { id: Tab; label: string }[] = [
  { id: 'jobs', label: 'Jobs' }, { id: 'portals', label: 'Portals' }, { id: 'flow', label: 'Flow' }, { id: 'runs', label: 'Runs' }, { id: 'filters', label: 'Filters' },
  { id: 'schedule', label: 'Schedule & sources' }, { id: 'insights', label: 'Insights' },
]
const PAGE_SIZE = 50
const RUNS_PAGE_SIZE = 20

function errText(e: unknown): string {
  return e instanceof JobRadarError ? e.message : 'Something went wrong. Please try again.'
}

function Pill({ tone, children }: { tone: Tone; children: ReactNode }) {
  return <span className={`jr-pill ${tone}`}>{children}</span>
}

/* ---------- small form fields ---------- */

/** A comma/newline list in a text area. Keeps the typed text while it parses to the same list. */
function ListField({ label, value, onChange, placeholder, rows = 2 }: {
  label: string; value: string[]; onChange: (v: string[]) => void; placeholder?: string; rows?: number
}) {
  const [text, setText] = useState(() => formatList(value))
  useEffect(() => {
    setText((t) => (sameList(parseList(t), value) ? t : formatList(value)))
  }, [value])
  return (
    <label className="jr-field">
      <span>{label} <small>{value.length ? `${value.length}` : ''}</small></span>
      <textarea rows={rows} value={text} placeholder={placeholder} onChange={(e) => { setText(e.target.value); onChange(parseList(e.target.value)) }} />
    </label>
  )
}

function NumberField({ label, value, onChange, min = 0, max, step = 1, hint }: {
  label: string; value: number; onChange: (n: number) => void; min?: number; max?: number; step?: number; hint?: string
}) {
  return (
    <label className="jr-field">
      <span>{label}{hint && <small>{hint}</small>}</span>
      <input type="number" min={min} max={max} step={step} value={Number.isFinite(value) ? value : ''}
        onChange={(e) => onChange(e.target.value === '' ? Number.NaN : Number(e.target.value))} />
    </label>
  )
}

function TextField({ label, value, onChange, placeholder }: { label: string; value: string; onChange: (v: string) => void; placeholder?: string }) {
  return (
    <label className="jr-field">
      <span>{label}</span>
      <input value={value} placeholder={placeholder} onChange={(e) => onChange(e.target.value)} />
    </label>
  )
}

function Check({ label, checked, onChange }: { label: string; checked: boolean; onChange: (v: boolean) => void }) {
  return <label className="jr-check"><input type="checkbox" checked={checked} onChange={(e) => onChange(e.target.checked)} /> {label}</label>
}

/* ---------- page ---------- */

export function JobRadar({ onTailor, notify: notifyProp, resume, onOpenAnalysis, onUpload, onOpenPreferences }: JobRadarProps) {
  // The parent may pass a new notify function on every render; keep a stable one so effects don't re-run.
  const notifyRef = useRef(notifyProp)
  useEffect(() => { notifyRef.current = notifyProp }, [notifyProp])
  const notify = useCallback((msg: string, isError?: boolean) => notifyRef.current(msg, isError), [])
  const [token, setToken] = useState(loadToken)
  const client = useMemo(() => createJobRadarClient({ token }), [token])
  const [status, setStatus] = useState<Status | null>(null)
  const [statusError, setStatusError] = useState<JobRadarError | null>(null)
  const [tab, setTab] = useState<Tab>('jobs')
  const [jobsVersion, setJobsVersion] = useState(0)
  const [runsVersion, setRunsVersion] = useState(0)
  const [pollNonce, setPollNonce] = useState(0)
  const [busy, setBusy] = useState<'' | 'run' | 'pause' | 'save'>('')
  const [saved, setSaved] = useState<Settings | null>(null)
  const [draft, setDraft] = useState<Settings | null>(null)
  const prevStatus = useRef<Status | null>(null)
  const [settingsError, setSettingsError] = useState('')
  const [settingsTry, setSettingsTry] = useState(0)
  const [portals, setPortals] = useState<PortalSearch | null>(null)
  const [flowOpened, setFlowOpened] = useState(false)
  const [flowDirty, setFlowDirty] = useState(false)
  const [scanOpen, setScanOpen] = useState(false)
  const [scanInitialTitle, setScanInitialTitle] = useState('')
  const [sdkOpen, setSdkOpen] = useState(false)

  const refreshAll = useCallback(() => { setJobsVersion((v) => v + 1); setRunsVersion((v) => v + 1) }, [])

  // Poll /status: every 5 s while a run is active, else every 60 s.
  useEffect(() => {
    let cancelled = false
    let timer: ReturnType<typeof setTimeout> | undefined
    const tick = async () => {
      let next: Status | null = null
      try {
        next = await client.getStatus()
        if (cancelled) return
        if (runJustFinished(prevStatus.current, next)) {
          refreshAll()
          const last = next.lastRun
          if (last) notify(`Job Radar run finished: ${RUN_STATUS_LABEL[last.status].toLowerCase()}, ${last.newJobs} new, ${last.matched} matched.`, last.status === 'failed')
        }
        prevStatus.current = next
        setStatus(next)
        setStatusError(null)
      } catch (e) {
        if (cancelled) return
        setStatusError(e instanceof JobRadarError ? e : new JobRadarError('server', errText(e), 0))
      }
      if (!cancelled) timer = setTimeout(() => void tick(), nextPollMs(next))
    }
    void tick()
    return () => { cancelled = true; clearTimeout(timer) }
  }, [client, pollNonce, refreshAll, notify])

  // Settings are loaded when a tab that needs them is first opened.
  useEffect(() => {
    if ((tab !== 'filters' && tab !== 'schedule' && tab !== 'portals') || saved) return
    let cancelled = false
    setSettingsError('')
    client.getSettings().then((s) => { if (!cancelled) { setSaved(s); setDraft(s) } }).catch((e) => { if (!cancelled) setSettingsError(errText(e)) })
    return () => { cancelled = true }
  }, [tab, saved, client, settingsTry])

  useEffect(() => { if (saved && !portals) setPortals(portalDefaults(saved.filters)) }, [saved, portals])

  async function runNow() {
    setBusy('run')
    try {
      const r = await client.startRun()
      notify(`Run #${r.runId} started.`)
      setRunsVersion((v) => v + 1)
      setPollNonce((n) => n + 1)
    } catch (e) {
      if (e instanceof JobRadarError && e.status === 409) notify('A run is already in progress. Wait for it to finish.', true)
      else notify(errText(e), true)
    } finally { setBusy('') }
  }

  async function togglePause() {
    if (!status) return
    setBusy('pause')
    try {
      const s = await client.setPaused(!status.paused)
      prevStatus.current = s
      setStatus(s)
      notify(s.paused ? 'Scheduled runs are paused.' : 'Scheduled runs are back on.')
    } catch (e) { notify(errText(e), true) } finally { setBusy('') }
  }

  async function saveSettings() {
    if (!draft) return
    const problems = validateFilters(draft.filters)
    if (problems.length) { notify(problems[0], true); return }
    setBusy('save')
    try {
      const s = await client.saveSettings(draft)
      setSaved(s)
      setDraft(s)
      notify('Job Radar settings saved.')
      setJobsVersion((v) => v + 1)
      setPollNonce((n) => n + 1)
    } catch (e) { notify(errText(e), true) } finally { setBusy('') }
  }

  function applyToken(t: string) {
    saveToken(t)
    setToken(t.trim())
    setSaved(null)
    setDraft(null)
    setPortals(null)
    notify(t.trim() ? 'API token saved in this browser.' : 'API token removed from this browser.')
  }

  const flowRunStarted = useCallback(() => { setRunsVersion((v) => v + 1); setPollNonce((n) => n + 1) }, [])
  const defaultFlowSaved = useCallback(() => {
    setSaved(null)
    setDraft(null)
    setJobsVersion((v) => v + 1)
    setPollNonce((n) => n + 1)
  }, [])

  const dirty = !!draft && !!saved && JSON.stringify(draft) !== JSON.stringify(saved)
  const summary = runSummary(status?.totals)
  const active = status?.activeRunId !== null && status?.activeRunId !== undefined

  const openTab = (id: Tab) => { setTab(id); if (id === 'flow') setFlowOpened(true) }
  // Left and right arrows move between tabs, as screen reader users expect of a tab list.
  function onTabKey(e: KeyboardEvent<HTMLElement>) {
    if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return
    e.preventDefault()
    const i = (TABS.findIndex((t) => t.id === tab) + (e.key === 'ArrowRight' ? 1 : -1) + TABS.length) % TABS.length
    openTab(TABS[i].id)
    ;(e.currentTarget.children[i] as HTMLElement).focus()
  }
  const settingsPending = settingsError
    ? <div className="jr-banner bad" role="alert"><TriangleAlert size={14} /> {settingsError} <button className="jr-link" onClick={() => setSettingsTry((n) => n + 1)}>Retry</button></div>
    : <p className="jr-empty" role="status">Loading settings…</p>

  if (statusError?.kind === 'not_found') {
    return (
      <div className="jr">
        <PageTitle />
        <div className="jr-banner bad"><TriangleAlert size={14} /> {statusErrorMessage(statusError)}</div>
      </div>
    )
  }
  if (statusError?.kind === 'auth') {
    return (
      <div className="jr">
        <PageTitle />
        <div className="jr-banner warn"><KeyRound size={14} /> {statusErrorMessage(statusError)}</div>
        <div className="jr-panel jr-narrow"><TokenField token={token} onSave={applyToken} /></div>
      </div>
    )
  }

  return (
    <div className="jr">
      <div className="jr-head">
        <PageTitle />
        <div className="jr-actions">
          <button className="jr-btn" onClick={() => setSdkOpen(true)} title="Python SDK, CLI setup, and API key readiness">
            <Terminal size={13} /> SDK Setup
          </button>
          <button className="jr-btn" onClick={() => { setScanInitialTitle(''); setScanOpen(true) }} title="Scan a company careers website or search LinkedIn, Naukri, Indeed & free platforms">
            <Globe size={13} /> Scan &amp; Search All
          </button>
          <button className="jr-btn primary" onClick={() => void runNow()} disabled={!status || active || busy === 'run'} title="Search all your sources for jobs now">
            <Play size={13} /> {active ? 'Running…' : busy === 'run' ? 'Starting…' : 'Run now'}
          </button>
          <button className="jr-btn" onClick={() => void togglePause()} disabled={!status || busy === 'pause'}>
            {status?.paused ? <><Play size={13} /> Resume schedule</> : <><Pause size={13} /> Pause schedule</>}
          </button>
        </div>
      </div>

      {statusError && <div className="jr-banner bad"><TriangleAlert size={14} /> {statusErrorMessage(statusError)} <button className="jr-link" onClick={() => setPollNonce((n) => n + 1)}>Retry</button></div>}

      {!status && !statusError && <p className="jr-empty" role="status">Loading Job Radar…</p>}
      {status && <>
        <dl className="jr-stats">
          <div className="jr-stat"><dt>Last run</dt><dd title={relativeTime(status.lastRun?.startedAt)}>{formatClock(status.lastRun?.startedAt)}
            {status.lastRun && <Pill tone={runStatusTone(status.lastRun.status)}>{RUN_STATUS_LABEL[status.lastRun.status]}</Pill>}</dd></div>
          <div className="jr-stat"><dt>Next run</dt><dd title={relativeTime(status.nextRunAt)}>{status.paused ? 'Paused' : formatClock(status.nextRunAt)}
            {active && <Pill tone="info">Run #{status.activeRunId} in progress</Pill>}
            {!status.schedulerRunning && !status.paused && <Pill tone="warn">Scheduler not running</Pill>}</dd></div>
          <div className="jr-stat"><dt>Runs so far</dt><dd>{summary.runs}<small>{summary.label}</small></dd></div>
          <div className="jr-stat"><dt>Results</dt><dd><small className="jr-good-text">{summary.ok} OK</small><small className="jr-warn-text">{summary.partial} partial</small><small className="jr-bad-text">{summary.failed} failed</small></dd></div>
        </dl>
        <div className="jr-meta">
          <span>Schedule: {formatHours(status.schedule.hours)} ({status.schedule.timezone})</span>
          {status.llm.provider && <span>AI model: {status.llm.provider}{status.llm.model ? ` · ${status.llm.model}` : ''}</span>}
        </div>
        {status.alerts.length > 0 && <div className="jr-banner warn"><TriangleAlert size={14} /><div>{status.alerts.map((a, i) => <p key={i}>{a.message}{a.source ? <small> ({sourceLabel(a.source)})</small> : null}</p>)}</div></div>}
      </>}

      <nav className="jr-tabs" role="tablist" aria-label="Job Radar sections" onKeyDown={onTabKey}>
        {TABS.map((t) => <button key={t.id} role="tab" aria-selected={tab === t.id} tabIndex={tab === t.id ? 0 : -1} className={tab === t.id ? 'selected' : ''} onClick={(e) => { openTab(t.id); e.currentTarget.scrollIntoView({ block: 'nearest', inline: 'nearest' }) }}>
          {t.label}{(t.id === 'filters' || t.id === 'schedule') && dirty ? <i className="jr-dot" title="Unsaved changes" /> : null}{t.id === 'flow' && flowDirty ? <i className="jr-dot" title="Unsaved changes" /> : null}
        </button>)}
      </nav>

      {tab === 'jobs' && <JobsTab client={client} notify={notify} onTailor={onTailor} version={jobsVersion} onChanged={() => setJobsVersion((v) => v + 1)} thresholds={saved?.filters.thresholds} onOpenPortals={() => openTab('portals')}
        onOpenPortalsWithRoles={(roles) => { setPortals((p) => ({ ...(p ?? portalDefaults(saved?.filters ?? null)), roles: roles.join(', ') })); openTab('portals') }}
        onOpenFlow={() => openTab('flow')}
        onOpenScan={(initial = '') => { setScanInitialTitle(initial); setScanOpen(true) }}
        fit={{ resume, onOpenAnalysis, onUpload, onOpenPreferences }} />}
      {tab === 'portals' && (portals ? <PortalsTab value={portals} onChange={setPortals} onOpenFlow={() => openTab('flow')} client={client} /> : settingsPending)}
      {flowOpened && <div hidden={tab !== 'flow'}>
        <FlowTab token={token} notify={notify} active={tab === 'flow'} activeRunId={status?.activeRunId ?? null}
          onDirtyChange={setFlowDirty} onRunStarted={flowRunStarted} onDefaultSaved={defaultFlowSaved} />
      </div>}
      {tab === 'runs' && <RunsTab client={client} notify={notify} version={runsVersion} activeRunId={status?.activeRunId ?? null} />}
      {tab === 'filters' && (draft ? <FiltersTab client={client} notify={notify} draft={draft} setDraft={setDraft} onSave={() => void saveSettings()} saving={busy === 'save'} dirty={dirty} /> : settingsPending)}
      {tab === 'schedule' && (draft ? <ScheduleTab draft={draft} setDraft={setDraft} onSave={() => void saveSettings()} saving={busy === 'save'} dirty={dirty} token={token} onToken={applyToken} /> : settingsPending)}
      {tab === 'insights' && <InsightsTab client={client} notify={notify} version={jobsVersion} />}
      {scanOpen && (
        <ScanWebsiteModal
          client={client}
          notify={notify}
          initialTitle={scanInitialTitle}
          onClose={() => setScanOpen(false)}
          onIngested={() => { setJobsVersion((v) => v + 1); openTab('jobs') }}
        />
      )}
      {sdkOpen && <SdkSetupModal client={client} notify={notify} onClose={() => setSdkOpen(false)} />}
    </div>
  )
}

function PageTitle() {
  return <div><div className="eyebrow"><span className="eyebrow-line" /> JOB RADAR</div><h1 className="jr-title">Job Radar</h1></div>
}

function TokenField({ token, onSave }: { token: string; onSave: (t: string) => void }) {
  const [value, setValue] = useState(token)
  return (
    <div className="jr-token">
      <label className="jr-field">
        <span>API token <small>only for servers that set JOBRADAR_TOKEN; stored in this browser</small></span>
        <input type="password" autoComplete="off" value={value} onChange={(e) => setValue(e.target.value)} placeholder="Paste the token" />
      </label>
      <button className="jr-btn" disabled={value.trim() === token} onClick={() => onSave(value)}><KeyRound size={13} /> Save token</button>
      {token && <button className="jr-link" onClick={() => { setValue(''); onSave('') }}>Remove</button>}
    </div>
  )
}

/* ---------- Jobs ---------- */

interface JobFilters {
  decision: Decision | ''
  status: JobStatus | ''
  minScore: string
  source: string
  q: string
  sort: JobSort
  maxAgeDays: string
  remoteOnly: boolean
  hideClosed: boolean
  hideRejected: boolean
  bucket: JobBucket | ''
  validity: JobValidity | ''
  workMode: WorkMode | ''
  directOnly: boolean
}

type FitProps = Pick<JobRadarProps, 'resume' | 'onOpenAnalysis' | 'onUpload' | 'onOpenPreferences'>
type QuickView = 'all' | 'match' | 'review' | 'shortlisted' | 'applied' | 'rejected'
type ViewMode = 'date' | 'score' | 'bucket'

const NO_FILTERS: JobFilters = {
  decision: '', status: '', minScore: '', source: '', q: '',
  sort: 'newest', maxAgeDays: '', remoteOnly: false, hideClosed: false, hideRejected: false,
  bucket: '', validity: '', workMode: '', directOnly: false,
}

const BUCKET_META: { id: JobBucket; label: string; hint: string; tone: string }[] = [
  { id: 'today', label: "Today's new", hint: 'Posted or discovered today', tone: 'info' },
  { id: 'strong', label: 'Strong 75%+', hint: 'High preference match & valid JD', tone: 'good' },
  { id: 'good', label: 'Good 50–74%', hint: 'Solid match with minor gaps', tone: 'info' },
  { id: 'stretch', label: 'Stretch 30–49%', hint: 'Partial match — review before skipping', tone: 'warn' },
  { id: 'low', label: 'Low 0–29%', hint: 'Kept visible for transparency', tone: 'muted' },
  { id: 'needs_jd', label: 'Needs JD', hint: 'Missing or too-short description', tone: 'warn' },
  { id: 'invalid', label: 'Invalid / Ghost', hint: 'Expired, scam-flagged, or closed', tone: 'bad' },
]

const BUCKET_LABEL: Record<string, string> = {
  today: "Today's New", strong: 'Strong Match (75%+)', good: 'Good Match (50–74%)',
  stretch: 'Worth a Look (30–49%)', low: 'Low Match (0–29%)', needs_jd: 'Needs JD', invalid: 'Invalid / Ghost',
}

const VALIDITY_META: Record<JobValidity, { label: string; tone: Tone }> = {
  valid: { label: 'Valid JD', tone: 'good' },
  caution: { label: 'Caution', tone: 'warn' },
  needs_jd: { label: 'Needs JD', tone: 'warn' },
  invalid: { label: 'Invalid', tone: 'bad' },
}

const WORK_MODE_LABEL: Record<WorkMode, string> = {
  remote: 'Remote', hybrid: 'Hybrid', onsite: 'On-site', unknown: '',
}

function formatShortDate(iso?: string | null): string {
  if (!iso) return ''
  const d = new Date(iso.length === 10 ? `${iso}T00:00:00` : iso)
  if (Number.isNaN(d.getTime())) return iso
  return d.toLocaleDateString(undefined, { weekday: 'short', day: 'numeric', month: 'short' })
}

function formatDateGroupLabel(group: string, todayIso?: string): string {
  if (!group || group === 'undated' || group === 'unknown') return 'Date not listed'
  const d = new Date(`${group}T00:00:00`)
  const pretty = Number.isNaN(d.getTime())
    ? group
    : d.toLocaleDateString(undefined, { weekday: 'short', day: 'numeric', month: 'short', year: 'numeric' })
  const today = todayIso || new Date().toISOString().slice(0, 10)
  if (group === today) return `Today · ${pretty}`
  const tDate = new Date(`${today}T00:00:00`)
  if (!Number.isNaN(tDate.getTime())) {
    tDate.setDate(tDate.getDate() - 1)
    if (group === tDate.toISOString().slice(0, 10)) return `Yesterday · ${pretty}`
  }
  return pretty
}

function scoreRingColor(score: number, bucket?: string): string {
  if (bucket === 'invalid') return 'var(--jr-bad)'
  if (score >= 75) return 'var(--jr-good)'
  if (score >= 50) return 'var(--jr-info)'
  if (score >= 30) return 'var(--jr-warn)'
  return 'var(--jr-muted)'
}

function ScoreRing({ score, bucket, big = false }: { score: number; bucket?: string; big?: boolean }) {
  const pct = Math.max(0, Math.min(100, Math.round(score)))
  const color = scoreRingColor(pct, bucket)
  return (
    <span
      className={`jr-ring${big ? ' big' : ''}`}
      style={{ background: `conic-gradient(${color} ${pct * 3.6}deg, var(--jr-line) 0deg)` }}
      title={`${pct}% match score`}
      aria-label={`${pct}% match`}
    >
      <span className="jr-ring-inner">{pct}%</span>
    </span>
  )
}

function isFresh24h(iso?: string | null): boolean {
  if (!iso) return false
  const t = Date.parse(iso)
  return !Number.isNaN(t) && Date.now() - t <= 86_400_000
}

function csvCell(v: unknown): string {
  const s = String(v ?? '')
  return /[",\n\r]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s
}

function exportJobsCsv(jobs: readonly JobSummary[]) {
  const header = [
    'Match %', 'Bucket', 'Validity', 'Title', 'Company', 'Location', 'Work Mode', 'Direct Apply',
    'Decision', 'Status', 'Posted', 'Salary', 'Salary (LPA)', 'Min Exp', 'Ghost Risk %', 'Scam Flags',
    'Sources', 'Matched Skills', 'Missing Skills', 'Primary URL',
  ]
  const lines = [
    header.join(','),
    ...jobs.map((j) => [
      Math.round(j.score), j.bucket ?? '', j.validity ?? '', j.title, j.company, j.location,
      j.workMode ?? '', j.directApply ? 'yes' : 'no', DECISION_LABEL[j.decision],
      JOB_STATUS_LABEL[j.status], j.postedAt ?? '', j.salary, j.salaryLpa ?? '',
      j.minExperience ?? '', j.ghostScore ?? '', (j.scamFlags ?? []).join(' | '),
      j.sources.join(' | '), j.matchedSkills.join(' | '), j.missingSkills.join(' | '), primaryUrl(j),
    ].map(csvCell).join(',')),
  ]
  const blob = new Blob([lines.join('\n')], { type: 'text/csv;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = `jobradar-jobs-${new Date().toISOString().slice(0, 10)}.csv`
  a.click()
  URL.revokeObjectURL(url)
}

function JobsTab({ client, notify, onTailor, version, onChanged, thresholds, onOpenPortals, onOpenPortalsWithRoles, onOpenFlow, onOpenScan, fit }: {
  client: JobRadarClient; notify: JobRadarProps['notify']; onTailor: JobRadarProps['onTailor']
  version: number; onChanged: () => void; thresholds?: { match: number; review: number }
  onOpenPortals: () => void; onOpenPortalsWithRoles: (roles: string[]) => void; onOpenFlow: () => void
  onOpenScan: (initialTitle?: string) => void; fit: FitProps
}) {
  const [filters, setFilters] = useState<JobFilters>(NO_FILTERS)
  const [viewMode, setViewMode] = useState<ViewMode>('date')
  const [page, setPage] = useState(1)
  const [items, setItems] = useState<JobSummary[]>([])
  const [total, setTotal] = useState(0)
  const [facets, setFacets] = useState<JobFacets | null>(null)
  const [coverage, setCoverage] = useState<SourceCoverage | null>(null)
  const [views, setViews] = useState<SavedView[]>([])
  const [savingView, setSavingView] = useState(false)
  const [newViewName, setNewViewName] = useState('')
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState('')
  const [retry, setRetry] = useState(0)
  const [adding, setAdding] = useState(false)
  const [autoFit, setAutoFit] = useState(false)
  const open = (id: string, check = false) => { setAutoFit(check); setSelected(id) }
  const [knownSources, setKnownSources] = useState<string[]>([])
  const [selected, setSelected] = useState<string | null>(null)
  const [checkedIds, setCheckedIds] = useState<string[]>([])
  const [pasteUrl, setPasteUrl] = useState('')
  const [pasteText, setPasteText] = useState('')
  const [busy, setBusy] = useState('')
  const [hideSamples, setHideSamples] = useState(false)

  // AI Title Discovery, NL Smart Filter & Daily Copilot Brief
  const [titleQuery, setTitleQuery] = useState('')
  const [expanded, setExpanded] = useState<ExpandedRoles | null>(null)
  const [expanding, setExpanding] = useState(false)
  const [parsedInfo, setParsedInfo] = useState<ParsedQuery | null>(null)
  const [parsing, setParsing] = useState(false)
  const [brief, setBrief] = useState<AiBrief | null>(null)
  const [briefLoading, setBriefLoading] = useState(false)

  const closeDrawer = useCallback(() => setSelected(null), [])

  // Load source coverage & saved views
  useEffect(() => {
    let cancelled = false
    client.sourceCoverage().then((c) => { if (!cancelled) setCoverage(c) }).catch(() => { /* older server */ })
    client.listViews().then((v) => { if (!cancelled) setViews(v.items) }).catch(() => { /* older server */ })
    return () => { cancelled = true }
  }, [client, version, retry])

  useEffect(() => {
    let cancelled = false
    const t = setTimeout(() => {
      setLoading(true)
      const min = filters.minScore.trim() === '' ? null : Number(filters.minScore)
      const age = filters.maxAgeDays.trim() === '' ? null : Number(filters.maxAgeDays)
      client.listJobs({
        decision: filters.decision, status: filters.status,
        minScore: Number.isFinite(min) ? min : null,
        source: filters.source, q: filters.q, sort: filters.sort,
        maxAgeDays: age && Number.isFinite(age) ? age : null,
        remoteOnly: filters.remoteOnly, hideClosed: filters.hideClosed, hideRejected: filters.hideRejected,
        bucket: filters.bucket, validity: filters.validity, workMode: filters.workMode, directOnly: filters.directOnly,
        page, pageSize: PAGE_SIZE,
        excludeSource: hideSamples ? 'sample' : undefined,
      }).then((r) => {
        if (cancelled) return
        setLoadError('')
        setItems(r.items)
        setTotal(r.total)
        if (r.facets) {
          setFacets(r.facets)
          setKnownSources(Object.keys(r.facets.sources).sort())
        } else {
          setKnownSources((prev) => [...new Set([...prev, ...r.items.flatMap((j) => j.sources)])].sort())
        }
        setCheckedIds([])
      }).catch((e) => { if (!cancelled) setLoadError(errText(e)) })
        .finally(() => { if (!cancelled) setLoading(false) })
    }, 200)
    return () => { cancelled = true; clearTimeout(t) }
  }, [client, filters, page, version, hideSamples, retry])

  function setFilter<K extends keyof JobFilters>(k: K, v: JobFilters[K]) { setFilters((f) => ({ ...f, [k]: v })); setPage(1) }

  function switchViewMode(mode: ViewMode) {
    setViewMode(mode)
    if (mode === 'date') setFilter('sort', 'newest')
    else setFilter('sort', 'score')
  }

  function applyQuickView(view: QuickView) {
    setPage(1)
    setFilters((f) => {
      const base = { ...f, decision: '' as Decision | '', status: '' as JobStatus | '', bucket: '' as JobBucket | '', hideRejected: false }
      if (view === 'match') return { ...base, decision: 'match' }
      if (view === 'review') return { ...base, decision: 'review' }
      if (view === 'rejected') return { ...base, decision: 'rejected' }
      if (view === 'shortlisted') return { ...base, status: 'shortlisted' }
      if (view === 'applied') return { ...base, status: 'applied' }
      return base
    })
  }

  async function saveCurrentView() {
    const name = newViewName.trim()
    if (!name) return
    try {
      const v = await client.createView(name, { ...filters, viewMode })
      setViews((prev) => [...prev, v])
      setNewViewName('')
      setSavingView(false)
      notify(`Saved smart view "${v.name}".`)
    } catch (e) { notify(errText(e), true) }
  }

  function applySavedView(v: SavedView) {
    const q = v.query as Partial<JobFilters & { viewMode?: ViewMode }>
    setFilters({
      ...NO_FILTERS,
      decision: q.decision ?? '',
      status: q.status ?? '',
      minScore: typeof q.minScore === 'string' ? q.minScore : '',
      source: typeof q.source === 'string' ? q.source : '',
      q: typeof q.q === 'string' ? q.q : '',
      sort: q.sort ?? 'newest',
      maxAgeDays: typeof q.maxAgeDays === 'string' ? q.maxAgeDays : '',
      remoteOnly: !!q.remoteOnly,
      hideClosed: !!q.hideClosed,
      hideRejected: !!q.hideRejected,
      bucket: q.bucket ?? '',
      validity: q.validity ?? '',
      workMode: q.workMode ?? '',
      directOnly: !!q.directOnly,
    })
    if (q.viewMode === 'date' || q.viewMode === 'score' || q.viewMode === 'bucket') setViewMode(q.viewMode)
    setPage(1)
    notify(`Applied view "${v.name}".`)
  }

  async function removeSavedView(id: number) {
    try {
      await client.deleteView(id)
      setViews((prev) => prev.filter((x) => x.id !== id))
    } catch (e) { notify(errText(e), true) }
  }

  const activeView: QuickView =
    filters.decision === 'match' ? 'match'
      : filters.decision === 'review' ? 'review'
        : filters.decision === 'rejected' ? 'rejected'
          : filters.status === 'shortlisted' ? 'shortlisted'
            : filters.status === 'applied' ? 'applied' : 'all'

  async function tailor(id: string) {
    try {
      const job = await client.getJob(id)
      if (!job.jdText.trim()) { notify('This job has no description text yet. Paste the link with the JD text first.', true); return }
      onTailor({ title: job.title, company: job.company, url: primaryUrl(job), jdText: job.jdText })
    } catch (e) { notify(errText(e), true) }
  }

  async function moveRow(id: string, to: JobStatus, label: string) {
    setBusy(`${to}:${id}`)
    try {
      await client.setJobStatus(id, to)
      notify(label)
      onChanged()
    } catch (e) { notify(errText(e), true) } finally { setBusy('') }
  }

  async function bulkMove(to: JobStatus) {
    if (!checkedIds.length) return
    setBusy(`bulk:${to}`)
    try {
      const r = await client.bulkSetStatus(checkedIds, to)
      notify(`Updated ${r.updated} job${r.updated === 1 ? '' : 's'}${r.skipped ? ` (${r.skipped} skipped)` : ''}.`)
      setCheckedIds([])
      onChanged()
    } catch (e) { notify(errText(e), true) } finally { setBusy('') }
  }

  async function send(id: string) {
    setBusy(`send:${id}`)
    try {
      const r = await client.sendToApplyForge(id)
      notify(r.alreadySent ? `Already in ApplyForge (job ${r.applyforgeJobId}).` : `Sent to ApplyForge (job ${r.applyforgeJobId}).`)
      onChanged()
    } catch (e) { notify(applyForgeError(e), true) } finally { setBusy('') }
  }

  async function paste() {
    const url = pasteUrl.trim()
    if (!safeUrl(url)) { notify('Paste a full job link that starts with https://', true); return }
    setBusy('paste')
    try {
      const job = await client.pasteJob(url, pasteText)
      setPasteUrl('')
      setPasteText('')
      setAdding(false)
      notify(`Added ${job.title || 'the job'}${job.company ? ` at ${job.company}` : ''} (score ${Math.round(job.score)}).`)
      onChanged()
      open(job.id)
    } catch (e) { notify(errText(e), true) } finally { setBusy('') }
  }

  async function checkLinks() {
    setBusy('check')
    try {
      const r = await client.checkLinks()
      notify(`Checked ${r.checked} link${r.checked === 1 ? '' : 's'}; ${r.closed} closed.`)
      onChanged()
    } catch (e) { notify(errText(e), true) } finally { setBusy('') }
  }

  async function enableFree() {
    setBusy('enable-free')
    try {
      const r = await client.enableFreeSources()
      const total = r.added.length + r.enabled.length
      notify(total ? `Enabled ${total} free job source${total === 1 ? '' : 's'} (Remotive, Arbeitnow, Remote OK, Himalayas). Press Run now to fetch jobs!` : 'All free job sources are already enabled.')
      onChanged()
    } catch (e) { notify(errText(e), true) } finally { setBusy('') }
  }

  async function runExpand() {
    const q = titleQuery.trim()
    if (!q) { notify('Enter a job title first (e.g. AI Engineer).', true); return }
    setExpanding(true)
    try {
      const r = await client.expandRoles(q)
      setExpanded(r)
      notify(`Found ${r.roles.length} related titles${r.fromAi ? ' via AI' : ' via synonyms'}.`)
    } catch (e) { notify(errText(e), true) } finally { setExpanding(false) }
  }

  async function runAiFilter() {
    const q = titleQuery.trim()
    if (!q) { notify('Type a natural-language search (e.g. "remote AI engineer today").', true); return }
    setParsing(true)
    try {
      const p = await client.parseQuery(q)
      setParsedInfo(p)
      setFilters({
        ...NO_FILTERS,
        q: p.q,
        bucket: p.bucket,
        validity: p.validity,
        workMode: p.workMode,
        maxAgeDays: p.maxAgeDays ? String(p.maxAgeDays) : '',
        minScore: p.minScore !== null && p.minScore !== undefined ? String(p.minScore) : '',
        directOnly: p.directOnly,
        hideClosed: p.hideClosed,
        sort: p.sort,
      })
      setPage(1)
      notify(p.fromAi ? 'AI applied structured filters.' : 'Applied rule-based filters (add LLM key for full AI).')
    } catch (e) { notify(errText(e), true) } finally { setParsing(false) }
  }

  async function runDailyBrief() {
    setBriefLoading(true)
    try {
      const b = await client.dailyBrief()
      setBrief(b)
      notify(b.fromAi ? 'AI Daily Copilot brief ready.' : 'Generated summary brief (rules fallback).')
    } catch (e) { notify(errText(e), true) } finally { setBriefLoading(false) }
  }

  const pages = Math.max(1, Math.ceil(total / PAGE_SIZE))
  const shown = hideSamples ? items.filter((j) => !isSampleJob(j.sources)) : items
  const hidden = items.length - shown.length
  const filtered = hideSamples || filters.decision !== '' || filters.status !== '' || filters.minScore !== ''
    || filters.source !== '' || filters.q !== '' || filters.maxAgeDays !== '' || filters.remoteOnly
    || filters.hideClosed || filters.hideRejected || filters.bucket !== '' || filters.validity !== ''
    || filters.workMode !== '' || filters.directOnly

  const allChecked = shown.length > 0 && shown.every((j) => checkedIds.includes(j.id))
  const toggleAll = () => setCheckedIds(allChecked ? [] : shown.map((j) => j.id))
  const toggleOne = (id: string) => setCheckedIds((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]))

  const portalsMissingKey = coverage && !coverage.hasJsearchKey && !coverage.hasGmailKey
  const distBuckets = facets?.buckets
  const distTotal = Math.max(1, facets?.totalAll ?? 0)

  const groupedRows = useMemo(() => {
    if (viewMode === 'score' || !shown.length) return [{ key: '__flat', label: '', count: shown.length, rows: shown }]
    const map = new Map<string, { key: string; label: string; rows: JobSummary[] }>()
    for (const j of shown) {
      if (viewMode === 'date') {
        const g = j.dateGroup || (j.postedAt ?? j.firstSeenAt ?? '').slice(0, 10) || 'undated'
        const label = formatDateGroupLabel(g, facets?.todayIso)
        if (!map.has(g)) map.set(g, { key: g, label, rows: [] })
        map.get(g)!.rows.push(j)
      } else {
        const g = j.bucket || 'low'
        const label = BUCKET_LABEL[g] ?? g
        if (!map.has(g)) map.set(g, { key: g, label, rows: [] })
        map.get(g)!.rows.push(j)
      }
    }
    const order = ['strong', 'good', 'stretch', 'low', 'needs_jd', 'invalid']
    const entries = [...map.values()]
    if (viewMode === 'bucket') {
      entries.sort((a, b) => order.indexOf(a.key) - order.indexOf(b.key))
    }
    return entries.map((e) => ({ ...e, count: e.rows.length }))
  }, [shown, viewMode, facets?.todayIso])

  return (
    <div className="jr-stack">
      {/* AI Title Search, NL Smart Filter & Daily Copilot */}
      <section className="jr-hero" aria-label="AI title discovery">
        <div className="jr-hero-main">
          <div className="jr-hero-title">
            <Sparkles size={15} aria-hidden="true" />
            <b>AI Job Search Engine</b>
          </div>
          <form className="jr-hero-form" onSubmit={(e) => { e.preventDefault(); void runAiFilter() }}>
            <input value={titleQuery} onChange={(e) => setTitleQuery(e.target.value)}
              placeholder='Ask AI: e.g. "remote AI engineer today with low ghost risk"' aria-label="AI job search query" />
            <button type="submit" className="jr-btn primary" disabled={parsing || !titleQuery.trim()}>
              <Sparkles size={13} aria-hidden="true" /> {parsing ? 'Thinking…' : 'AI Filter'}
            </button>
            <button type="button" className="jr-btn" disabled={expanding || !titleQuery.trim()} onClick={() => void runExpand()}>
              {expanding ? 'Expanding…' : 'AI Expand'}
            </button>
            <button type="button" className="jr-btn" onClick={() => onOpenScan(titleQuery.trim())}>
              <Globe size={13} aria-hidden="true" /> Search all platforms
            </button>
            <button type="button" className="jr-btn" disabled={briefLoading} onClick={() => void runDailyBrief()}>
              <Bot size={13} aria-hidden="true" /> {briefLoading ? 'Briefing…' : 'AI Brief'}
            </button>
          </form>
        </div>

        {parsedInfo && (
          <div className="jr-ai-note">
            <Pill tone={parsedInfo.fromAi ? 'good' : 'warn'}>{parsedInfo.fromAi ? 'AI parsed' : 'Rules fallback'}</Pill>
            <span>{parsedInfo.explanation}</span>
            <button type="button" className="jr-link" onClick={() => setParsedInfo(null)}>Dismiss</button>
          </div>
        )}

        {expanded && (
          <div className="jr-expanded">
            <div className="jr-expanded-row">
              <span className="jr-dim"><b>Titles</b> ({expanded.fromAi ? 'AI' : 'synonyms'}):</span>
              <div className="jr-chips">
                {expanded.roles.map((r) => (
                  <button key={r} type="button" className="jr-portal" onClick={() => { setFilter('q', r); notify(`Filtered by "${r}"`) }}>{r}</button>
                ))}
              </div>
            </div>
            {expanded.keywords.length > 0 && (
              <div className="jr-expanded-row">
                <span className="jr-dim"><b>Keywords:</b></span>
                <div className="jr-tags good">{expanded.keywords.slice(0, 10).map((k) => <span key={k}>{k}</span>)}</div>
              </div>
            )}
            <div className="jr-form-actions">
              <button type="button" className="jr-btn primary small" onClick={() => onOpenPortalsWithRoles(expanded.roles)}>
                <Globe size={12} aria-hidden="true" /> Open all {expanded.roles.length} titles on LinkedIn, Naukri, Indeed &amp; more
              </button>
              <button type="button" className="jr-link" onClick={() => setExpanded(null)}>Dismiss</button>
            </div>
          </div>
        )}
      </section>

      {/* AI Daily Copilot Brief */}
      {brief && (
        <section className="jr-panel jr-brief" aria-label="AI Daily Copilot brief">
          <div className="jr-brief-head">
            <b><Bot size={14} aria-hidden="true" /> Daily Copilot Brief <Pill tone={brief.fromAi ? 'good' : 'warn'}>{brief.fromAi ? 'AI' : 'Rules fallback'}</Pill></b>
            <button type="button" className="jr-link" onClick={() => setBrief(null)}>Close</button>
          </div>
          <p className="jr-reason">{brief.headline}</p>
          <div className="jr-brief-grid">
            <div>
              <h4>Top picks to apply first</h4>
              <div className="jr-brief-picks">
                {brief.topPicks.map((p) => (
                  <button key={p.id} type="button" className="jr-brief-pick" onClick={() => open(p.id)}>
                    <span><b>{p.title}</b> · {p.company}<br /><small className="jr-dim">{p.reason}</small></span>
                    <Pill tone={p.score >= 75 ? 'good' : p.score >= 50 ? 'info' : 'warn'}>{p.score}%</Pill>
                  </button>
                ))}
              </div>
            </div>
            <div className="jr-stack">
              {brief.topSkillGap && (
                <div>
                  <h4>#1 Skill gap</h4>
                  <p className="jr-dim">{brief.topSkillGap}</p>
                </div>
              )}
              {brief.skipOrCaution.length > 0 && (
                <div>
                  <h4>Skip / Caution</h4>
                  <ul className="jr-reqs">{brief.skipOrCaution.map((s, i) => <li key={i} className="jr-dim">{s}</li>)}</ul>
                </div>
              )}
              {brief.actionPlan.length > 0 && (
                <div>
                  <h4>Action plan</h4>
                  <ul className="jr-reqs">{brief.actionPlan.map((s, i) => <li key={i}>{s}</li>)}</ul>
                </div>
              )}
            </div>
          </div>
        </section>
      )}

      {/* Platform Coverage + Match % Distribution */}
      {(coverage || distBuckets) && (
        <div className={coverage && distBuckets ? 'jr-cov-grid' : 'jr-stack'}>
          {coverage && (
            <section className="jr-panel jr-coverage" aria-label="Platform coverage">
              <div className="jr-coverage-head">
                <span className="jr-dim"><b>Platforms</b> · click any source to filter</span>
                <div className="jr-coverage-actions">
                  {coverage.missingFree.length > 0 && (
                    <button type="button" className="jr-btn small primary" disabled={busy === 'enable-free'} onClick={() => void enableFree()}>
                      <Plus size={12} aria-hidden="true" /> {busy === 'enable-free' ? 'Enabling…' : `Enable ${coverage.missingFree.length} free feeds`}
                    </button>
                  )}
                  {portalsMissingKey && (
                    <button type="button" className="jr-btn small" onClick={onOpenFlow}>
                      <KeyRound size={12} aria-hidden="true" /> Connect LinkedIn / Naukri / Indeed
                    </button>
                  )}
                </div>
              </div>
              <div className="jr-source-strip">
                {coverage.items.map((s) => {
                  const active = filters.source === s.id
                  const tone = s.jobs > 0 ? 'good' : s.configured ? 'info' : 'muted'
                  return (
                    <button key={s.id} type="button" className={`jr-source-pill ${tone}${active ? ' selected' : ''}`}
                      title={`${s.label}: ${s.note}${s.needsKey && !s.hasKey ? ' (needs key)' : s.enabled ? ' (on)' : ' (off)'}`}
                      onClick={() => setFilter('source', active ? '' : s.id)}>
                      <i className={`jr-health-dot ${s.jobs > 0 ? 'good' : s.configured ? 'info' : 'off'}`} />
                      <span>{s.label}</span>
                      <b>{s.jobs}</b>
                    </button>
                  )
                })}
              </div>
              {portalsMissingKey && (
                <p className="jr-coverage-note">
                  <TriangleAlert size={13} aria-hidden="true" />
                  <span>LinkedIn, Naukri, and Indeed need either the free <b>JSearch (Google Jobs)</b> key in <b>Flow</b> or <b>Gmail job alerts</b> connected. You can also search them directly in the <button type="button" className="jr-link" onClick={onOpenPortals}>Portals tab</button>.</span>
                </p>
              )}
            </section>
          )}

          {distBuckets && (
            <section className="jr-panel jr-dist" aria-label="Match percentage distribution">
              <div className="jr-coverage-head">
                <span className="jr-dim"><b>Match % distribution</b></span>
                <small className="jr-dim">{facets?.totalAll ?? 0} total · all visible</small>
              </div>
              <div className="jr-dist-bars">
                {([
                  ['strong', '75%+ Strong', distBuckets.strong, 'good'],
                  ['good', '50–74% Good', distBuckets.good, 'info'],
                  ['stretch', '30–49% Stretch', distBuckets.stretch, 'warn'],
                  ['low', '0–29% Low', distBuckets.low, 'muted'],
                  ['needs_jd', 'Needs JD', distBuckets.needs_jd, 'warn'],
                  ['invalid', 'Invalid / Ghost', distBuckets.invalid, 'bad'],
                ] as [JobBucket, string, number, string][]).map(([id, label, count, tone]) => (
                  <button key={id} type="button" className={`jr-dist-row${filters.bucket === id ? ' selected' : ''}`}
                    onClick={() => setFilter('bucket', filters.bucket === id ? '' : id)}>
                    <span>{label}</span>
                    <div className="jr-dist-track"><i className={tone} style={{ width: `${Math.round((count / distTotal) * 100)}%` }} /></div>
                    <b>{count}</b>
                  </button>
                ))}
              </div>
            </section>
          )}
        </div>
      )}

      {/* Smart Bucket Strip (never hides non-perfect matches) */}
      {facets && (facets.buckets ? (
        <div className="jr-buckets" aria-label="Smart job buckets">
          <button type="button" className={`jr-bucket${filters.bucket === '' && activeView === 'all' && !filters.remoteOnly && !filters.maxAgeDays ? ' selected' : ''}`}
            onClick={() => { setFilters(NO_FILTERS); setPage(1) }}>
            <span>All jobs</span>
            <b>{facets.totalAll}</b>
            <small>Nothing hidden</small>
          </button>
          {BUCKET_META.map((b) => {
            const count = facets.buckets![b.id]
            const active = filters.bucket === b.id
            const sub = b.id === 'today' && facets.todayIso ? formatShortDate(facets.todayIso) : b.hint
            return (
              <button key={b.id} type="button" className={`jr-bucket ${b.tone}${active ? ' selected' : ''}`}
                title={b.hint}
                onClick={() => {
                  setFilters((f) => ({ ...f, decision: '', status: '', bucket: active ? '' : b.id }))
                  if (b.id === 'today' && !active) setViewMode('date')
                  setPage(1)
                }}>
                <span>{b.label}</span>
                <b>{count}</b>
                <small>{sub}</small>
              </button>
            )
          })}
        </div>
      ) : (
        <div className="jr-kpis" aria-label="Job counts">
          <button type="button" className={`jr-kpi${activeView === 'all' && !filters.remoteOnly && !filters.maxAgeDays ? ' selected' : ''}`}
            onClick={() => { setFilters(NO_FILTERS); setPage(1) }}>
            <span>All jobs</span><b>{facets.totalAll}</b>
          </button>
          <button type="button" className={`jr-kpi good${activeView === 'match' ? ' selected' : ''}`} onClick={() => applyQuickView('match')}>
            <span>Matches</span><b>{facets.decisions.match}</b>
          </button>
          <button type="button" className={`jr-kpi warn${activeView === 'review' ? ' selected' : ''}`} onClick={() => applyQuickView('review')}>
            <span>Needs review</span><b>{facets.decisions.review}</b>
          </button>
          <button type="button" className={`jr-kpi info${filters.maxAgeDays === '1' ? ' selected' : ''}`}
            onClick={() => { setFilter('maxAgeDays', filters.maxAgeDays === '1' ? '' : '1'); setFilter('sort', 'newest') }}>
            <span>Fresh (24h)</span><b>{facets.fresh24h}</b>
          </button>
          <button type="button" className={`jr-kpi${filters.remoteOnly ? ' selected' : ''}`}
            onClick={() => setFilter('remoteOnly', !filters.remoteOnly)}>
            <span>Remote</span><b>{facets.remote}</b>
          </button>
          <button type="button" className={`jr-kpi good${activeView === 'shortlisted' ? ' selected' : ''}`} onClick={() => applyQuickView('shortlisted')}>
            <span>Shortlisted</span><b>{facets.statuses.shortlisted ?? 0}</b>
          </button>
        </div>
      ))}

      {adding && <form className="jr-panel jr-paste" aria-label="Add a job by link" onSubmit={(e) => { e.preventDefault(); void paste() }}>
        <h3><Link2 size={13} aria-hidden="true" /> Add a job by link</h3>
        <label className="jr-field"><span>Job link</span><input autoFocus type="url" value={pasteUrl} onChange={(e) => setPasteUrl(e.target.value)} placeholder="https://…" /></label>
        <label className="jr-field"><span>Job description <small>optional; helps when the page cannot be read</small></span><textarea rows={3} value={pasteText} onChange={(e) => setPasteText(e.target.value)} /></label>
        <div className="jr-form-actions">
          <button type="submit" className="jr-btn primary" disabled={busy === 'paste' || !pasteUrl.trim()}>{busy === 'paste' ? 'Adding…' : 'Add and score'}</button>
          <button type="button" className="jr-btn" onClick={() => setAdding(false)}>Cancel</button>
        </div>
      </form>}

      <div className="jr-panel">
        {/* Saved Smart Views */}
        <div className="jr-views-bar" aria-label="Saved smart views">
          <span className="jr-dim"><Bookmark size={12} className="jr-inline-ico" aria-hidden="true" /> Views:</span>
          {views.map((v) => (
            <span key={v.id} className="jr-view-chip">
              <button type="button" className="jr-view-btn" onClick={() => applySavedView(v)}>{v.name}</button>
              <button type="button" className="jr-view-del" aria-label={`Delete view ${v.name}`} onClick={() => void removeSavedView(v.id)}>×</button>
            </span>
          ))}
          {savingView ? (
            <form className="jr-view-form" onSubmit={(e) => { e.preventDefault(); void saveCurrentView() }}>
              <input autoFocus value={newViewName} onChange={(e) => setNewViewName(e.target.value)} placeholder="View name (e.g. Remote 70%+)" aria-label="New view name" />
              <button type="submit" className="jr-btn small primary" disabled={!newViewName.trim()}>Save</button>
              <button type="button" className="jr-link" onClick={() => { setSavingView(false); setNewViewName('') }}>Cancel</button>
            </form>
          ) : (
            <button type="button" className="jr-link jr-view-save" onClick={() => setSavingView(true)}>
              + Save current filters
            </button>
          )}
        </div>

        {/* Quick view tabs + grouping switcher */}
        <div className="jr-quicktabs-row">
          <div className="jr-quicktabs" role="tablist" aria-label="Job view filters">
            {([
              ['all', 'All', facets?.totalAll],
              ['match', 'Matches', facets?.decisions.match],
              ['review', 'Review', facets?.decisions.review],
              ['shortlisted', 'Shortlisted', facets?.statuses.shortlisted ?? 0],
              ['applied', 'Applied', facets?.statuses.applied ?? 0],
              ['rejected', 'Rejected', facets?.decisions.rejected],
            ] as [QuickView, string, number | undefined][]).map(([id, label, count]) => (
              <button key={id} type="button" role="tab" aria-selected={activeView === id && !filters.bucket}
                className={`jr-qtab${activeView === id && !filters.bucket ? ' selected' : ''}`} onClick={() => applyQuickView(id)}>
                {label}{count !== undefined && <span className="jr-qcount">{count}</span>}
              </button>
            ))}
          </div>
          <div className="jr-viewmodes" role="group" aria-label="Display mode">
            <button type="button" className={`jr-qtab${viewMode === 'date' ? ' selected' : ''}`} onClick={() => switchViewMode('date')}>Group by Date</button>
            <button type="button" className={`jr-qtab${viewMode === 'score' ? ' selected' : ''}`} onClick={() => switchViewMode('score')}>Sort by % Match</button>
            <button type="button" className={`jr-qtab${viewMode === 'bucket' ? ' selected' : ''}`} onClick={() => switchViewMode('bucket')}>Group by Bucket</button>
          </div>
        </div>

        {/* Rich filter toolbar */}
        <div className="jr-filterbar">
          <input aria-label="Search" type="search" className="jr-search" placeholder="Search title, company, location, or JD skills" value={filters.q} onChange={(e) => setFilter('q', e.target.value)} />
          <select aria-label="Sort by" value={filters.sort} onChange={(e) => setFilter('sort', e.target.value as JobSort)}>
            <option value="newest">Sort: Newest posted</option>
            <option value="score">Sort: Best % match</option>
            <option value="ghost">Sort: Lowest ghost risk</option>
            <option value="seen">Sort: Recently found</option>
            <option value="company">Sort: Company A–Z</option>
          </select>
          <select aria-label="Work mode" value={filters.workMode} onChange={(e) => setFilter('workMode', e.target.value as WorkMode | '')}>
            <option value="">All modes</option>
            <option value="remote">Remote{facets?.workModes ? ` (${facets.workModes.remote})` : ''}</option>
            <option value="hybrid">Hybrid{facets?.workModes ? ` (${facets.workModes.hybrid})` : ''}</option>
            <option value="onsite">On-site{facets?.workModes ? ` (${facets.workModes.onsite})` : ''}</option>
          </select>
          <select aria-label="JD validity" value={filters.validity} onChange={(e) => setFilter('validity', e.target.value as JobValidity | '')}>
            <option value="">All validity</option>
            <option value="valid">Valid JD</option>
            <option value="caution">Caution</option>
            <option value="needs_jd">Needs JD</option>
            <option value="invalid">Invalid / Ghost</option>
          </select>
          <select aria-label="Posted within" value={filters.maxAgeDays} onChange={(e) => setFilter('maxAgeDays', e.target.value)}>
            <option value="">Any time</option>
            <option value="1">Last 24 hours</option>
            <option value="3">Last 3 days</option>
            <option value="7">Last 7 days</option>
            <option value="14">Last 14 days</option>
            <option value="30">Last 30 days</option>
          </select>
          <select aria-label="Decision" value={filters.decision} onChange={(e) => setFilter('decision', e.target.value as Decision | '')}>
            <option value="">All decisions</option>{DECISIONS.map((d) => <option key={d} value={d}>{DECISION_LABEL[d]}</option>)}
          </select>
          <select aria-label="Status" value={filters.status} onChange={(e) => setFilter('status', e.target.value as JobStatus | '')}>
            <option value="">All statuses</option>{JOB_STATUSES.map((s) => <option key={s} value={s}>{JOB_STATUS_LABEL[s]}</option>)}
          </select>
          <input aria-label="Minimum score" type="number" min={0} max={100} placeholder="Min %" value={filters.minScore} onChange={(e) => setFilter('minScore', e.target.value)} />
          <select aria-label="Source" value={filters.source} onChange={(e) => setFilter('source', e.target.value)}>
            <option value="">All sources</option>
            {knownSources.map((s) => (
              <option key={s} value={s}>{sourceLabel(s)}{facets?.sources[s] ? ` (${facets.sources[s]})` : ''}</option>
            ))}
          </select>
        </div>

        <div className="jr-filterbar-row2">
          <div className="jr-toggles">
            <label className="jr-check"><input type="checkbox" checked={filters.directOnly} onChange={(e) => setFilter('directOnly', e.target.checked)} /> Direct apply{facets?.directApply !== undefined ? ` (${facets.directApply})` : ''}</label>
            <label className="jr-check"><input type="checkbox" checked={filters.remoteOnly} onChange={(e) => setFilter('remoteOnly', e.target.checked)} /> Remote only</label>
            <label className="jr-check"><input type="checkbox" checked={filters.hideClosed} onChange={(e) => setFilter('hideClosed', e.target.checked)} /> Hide closed</label>
            <label className="jr-check"><input type="checkbox" checked={filters.hideRejected} onChange={(e) => setFilter('hideRejected', e.target.checked)} /> Hide rejected</label>
            <label className="jr-check"><input type="checkbox" checked={hideSamples} onChange={(e) => { setHideSamples(e.target.checked); setPage(1) }} /> Hide sample jobs</label>
            {filtered && <button className="jr-link" onClick={() => { setFilters(NO_FILTERS); setHideSamples(false); setPage(1) }}>Clear filters</button>}
          </div>
          <div className="jr-filterbar-end">
            <button className="jr-btn small" onClick={() => exportJobsCsv(shown)} disabled={!shown.length} title="Download visible jobs as CSV">
              <Download size={12} /> CSV
            </button>
            <button className="jr-btn small" onClick={() => void checkLinks()} disabled={busy === 'check'} title="Open each job link and mark the ones that have closed">
              <RefreshCw size={12} /> {busy === 'check' ? 'Checking…' : 'Check closed'}
            </button>
            <button className="jr-btn small primary" aria-expanded={adding} onClick={() => setAdding((a) => !a)}>
              <Plus size={12} /> Add job by link
            </button>
          </div>
        </div>

        {/* Bulk action bar */}
        {checkedIds.length > 0 && (
          <div className="jr-bulkbar" role="status">
            <span><b>{checkedIds.length}</b> selected</span>
            <button type="button" className="jr-btn small primary" disabled={busy === 'bulk:shortlisted'} onClick={() => void bulkMove('shortlisted')}>
              Shortlist selected
            </button>
            <button type="button" className="jr-btn small" disabled={busy === 'bulk:dismissed'} onClick={() => void bulkMove('dismissed')}>
              Dismiss selected
            </button>
            <button type="button" className="jr-link" onClick={() => setCheckedIds([])}>Clear selection</button>
          </div>
        )}

        {loadError && <div className="jr-banner bad" role="alert"><TriangleAlert size={14} /> {loadError} <button className="jr-link" onClick={() => setRetry((n) => n + 1)}>Retry</button></div>}

        <table className="jr-table jobs">
          <thead>
            <tr>
              <th className="jr-col-check"><input type="checkbox" aria-label="Select all jobs on this page" checked={allChecked} onChange={toggleAll} /></th>
              <th className="jr-col-score">Match</th>
              <th>Job</th>
              <th className="jr-col-apply">Apply on</th>
              <th className="jr-col-status">Status</th>
              <th className="jr-col-actions"><span className="sr-only">Actions</span></th>
            </tr>
          </thead>
          <tbody>
            {shown.length > 0 && groupedRows.map((group) => [
              group.label ? (
                <tr key={`grp-${group.key}`} className="jr-group-row">
                  <td colSpan={6}>
                    <b>{group.label}</b>
                    <span className="jr-qcount">{group.count}</span>
                  </td>
                </tr>
              ) : null,
              ...group.rows.map((j) => {
                const fresh = isFresh24h(j.postedAt ?? j.firstSeenAt)
                const vMeta = j.validity ? VALIDITY_META[j.validity] : null
                const modeLabel = j.workMode ? WORK_MODE_LABEL[j.workMode] : ''
                const highGhost = (j.ghostScore ?? 0) >= 40
                const hasScam = (j.scamFlags?.length ?? 0) > 0
                return (
                  <tr key={j.id} onClick={() => open(j.id)} className={`clickable ${selected === j.id ? 'selected' : ''} ${j.closed ? 'closed' : ''} ${j.bucket === 'invalid' ? 'jr-row-invalid' : ''}`}>
                    <td className="jr-cell-check" onClick={(e) => e.stopPropagation()}>
                      <input type="checkbox" aria-label={`Select ${j.title}`} checked={checkedIds.includes(j.id)} onChange={() => toggleOne(j.id)} />
                    </td>
                    <td><ScoreRing score={j.score} bucket={j.bucket} /></td>
                    <td className="jr-cell-main">
                      <div className="jr-title-line">
                        <button type="button" className="jr-title-btn" onClick={(e) => { e.stopPropagation(); open(j.id) }}>{j.title}</button>
                        {fresh && !j.closed && <Pill tone="info">New</Pill>}
                        {vMeta && <Pill tone={vMeta.tone}>{vMeta.label}</Pill>}
                        {modeLabel && <Pill tone={j.workMode === 'remote' ? 'good' : 'muted'}>{modeLabel}</Pill>}
                        {j.directApply && <Pill tone="info">Direct</Pill>}
                        {j.isAgency && <Pill tone="warn">Agency</Pill>}
                        {hasScam && <Pill tone="bad">Scam flag</Pill>}
                        {!hasScam && highGhost && <Pill tone="warn">Ghost {j.ghostScore}%</Pill>}
                        {isSampleJob(j.sources) && <Pill tone="warn">Sample</Pill>}
                        {j.closed && <Pill tone="muted">Closed</Pill>}
                      </div>
                      <small className="jr-sub">
                        {[
                          j.company, j.location, j.minExperience !== null ? `${j.minExperience}+ yrs` : '',
                          j.salaryLpa || j.salary, DECISION_LABEL[j.decision],
                        ].filter(Boolean).join(' · ')}
                        {(j.postedAt || j.firstSeenAt) && <> · <Clock size={10} className="jr-inline-ico" aria-hidden="true" /> {relativeTime(j.postedAt ?? j.firstSeenAt)}</>}
                      </small>
                      {j.validityReason && j.validity !== 'valid' && (
                        <small className="jr-val-note">{j.validityReason}</small>
                      )}
                      {(j.matchedSkills.length > 0 || j.missingSkills.length > 0) && (
                        <div className="jr-row-skills">
                          {j.matchedSkills.slice(0, 3).map((s) => <span key={s} className="jr-mini-tag good">{s}</span>)}
                          {j.missingSkills.slice(0, 2).map((s) => <span key={s} className="jr-mini-tag warn">− {s}</span>)}
                        </div>
                      )}
                    </td>
                    <td className="jr-cell-apply"><ApplyChips links={j.links} title={j.title} /></td>
                    <td className="jr-cell-status"><Pill tone={jobStatusTone(j.status)}>{JOB_STATUS_LABEL[j.status]}</Pill></td>
                    <td className="jr-row-actions" onClick={(e) => e.stopPropagation()}>
                      {j.status === 'new' && <>
                        <button className="jr-btn small primary" disabled={busy === `shortlisted:${j.id}`} onClick={() => void moveRow(j.id, 'shortlisted', 'Shortlisted. Ready for tailoring or ApplyForge.')}>Shortlist</button>
                        <button className="jr-icon" title="Dismiss job" aria-label={`Dismiss ${j.title}`} disabled={busy === `dismissed:${j.id}`} onClick={() => void moveRow(j.id, 'dismissed', 'Dismissed.')}><XCircle size={14} /></button>
                      </>}
                      {canSendToApplyForge(j.status) && <button className="jr-btn small" disabled={busy === `send:${j.id}`} title="Send to ApplyForge" onClick={() => void send(j.id)}><Send size={11} /> {busy === `send:${j.id}` ? 'Sending…' : 'Send'}</button>}
                      <button className="jr-btn small" title="Check whether your resume fits this job" onClick={() => open(j.id, true)}><FileSearch size={11} /> {lastFit(j.id)?.analysis ? `Fit ${lastFit(j.id)!.analysis!.report.total}` : 'Fit'}</button>
                      <button className="jr-btn small" title="Tailor your resume to this job" onClick={() => void tailor(j.id)}><WandSparkles size={11} /> Tailor</button>
                    </td>
                  </tr>
                )
              }),
            ])}
            {!shown.length && <tr><td colSpan={6} className="jr-empty">
              {loading ? 'Loading jobs…' : loadError ? 'Jobs could not be loaded.' : hidden ? 'Only sample jobs on this page, and they are hidden.' : filtered ? 'No jobs match these filters.' : <>
                No jobs yet. Enable the free feeds above, press Scan &amp; Search All, or search LinkedIn, Naukri, and Indeed in Portals.
                <div className="jr-form-actions">
                  <button className="jr-btn primary" onClick={() => onOpenScan('')}>Scan &amp; Search All</button>
                  {coverage?.missingFree.length ? <button className="jr-btn" onClick={() => void enableFree()}>Enable free feeds</button> : null}
                  <button className="jr-btn" onClick={onOpenPortals}>Search job portals</button>
                </div>
              </>}
            </td></tr>}
          </tbody>
        </table>
        <div className="jr-pager">
          <span className="jr-dim" role="status">{total} job{total === 1 ? '' : 's'}{hidden ? ` · ${hidden} sample job${hidden === 1 ? '' : 's'} hidden on this page` : ''}{loading ? ' · loading…' : ''}</span>
          {pages > 1 && <>
            <button className="jr-icon" aria-label="Previous page" disabled={page <= 1} onClick={() => setPage((p) => p - 1)}><ChevronLeft size={14} /></button>
            <span>Page {page} of {pages}</span>
            <button className="jr-icon" aria-label="Next page" disabled={page >= pages} onClick={() => setPage((p) => p + 1)}><ChevronRight size={14} /></button>
          </>}
        </div>
      </div>

      {selected && <JobDrawer key={selected} id={selected} client={client} notify={notify} onTailor={onTailor} onClose={closeDrawer} onChanged={onChanged} thresholds={thresholds} fit={fit} autoFit={autoFit} />}
    </div>
  )
}

function applyForgeError(e: unknown): string {
  if (e instanceof JobRadarError && (e.status === 502 || e.kind === 'network')) return 'ApplyForge could not be reached. The job stays shortlisted; try again later.'
  return errText(e)
}

function JobDrawer({ id, client, notify, onTailor, onClose, onChanged, thresholds, fit, autoFit }: {
  id: string; client: JobRadarClient; notify: JobRadarProps['notify']; onTailor: JobRadarProps['onTailor']
  onClose: () => void; onChanged: () => void; thresholds?: { match: number; review: number }; fit: FitProps; autoFit: boolean
}) {
  const [job, setJob] = useState<JobDetail | null>(null)
  const [busy, setBusy] = useState('')
  const [sent, setSent] = useState<ApplyForgeResult | null>(null)
  const [audit, setAudit] = useState<AiAudit | null>(null)
  const [pitch, setPitch] = useState<AiPitch | null>(null)

  useEffect(() => {
    let cancelled = false
    client.getJob(id).then((j) => { if (!cancelled) setJob(j) }).catch((e) => { if (!cancelled) { notify(errText(e), true); onClose() } })
    return () => { cancelled = true }
  }, [id, client, notify, onClose])

  // A modal dialog: focus moves in, Tab stays inside, Escape closes, and focus returns where it was.
  const panel = useRef<HTMLElement>(null)
  useEffect(() => {
    const before = document.activeElement as HTMLElement | null
    panel.current?.querySelector<HTMLElement>('button')?.focus()
    const onKey = (e: globalThis.KeyboardEvent) => {
      // Job Radar stays mounted (hidden) while Resume match is open: keys there are not for this dialog.
      if (!panel.current || panel.current.closest('[hidden]')) return
      if (e.key === 'Escape') { onClose(); return }
      if (e.key !== 'Tab' || !panel.current) return
      const items = [...panel.current.querySelectorAll<HTMLElement>('a[href],button:not(:disabled),input,select:not(:disabled),textarea')]
      const first = items[0], last = items[items.length - 1]
      if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last?.focus() }
      else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first?.focus() }
    }
    document.addEventListener('keydown', onKey)
    return () => { document.removeEventListener('keydown', onKey); before?.focus() }
  }, [onClose])

  async function move(to: JobStatus) {
    if (!job) return
    setBusy('status')
    try {
      const j = await client.setJobStatus(job.id, to)
      setJob(j)
      notify(`Moved to ${JOB_STATUS_LABEL[j.status]}.`)
      onChanged()
    } catch (e) {
      notify(e instanceof JobRadarError && e.status === 409 ? `That move is not allowed: ${e.message}` : errText(e), true)
    } finally { setBusy('') }
  }

  async function send() {
    if (!job) return
    setBusy('send')
    try {
      const r = await client.sendToApplyForge(job.id)
      setSent(r)
      setJob(await client.getJob(job.id))
      onChanged()
    } catch (e) { notify(applyForgeError(e), true) } finally { setBusy('') }
  }

  async function runAudit() {
    if (!job) return
    setBusy('audit')
    try {
      const r = await client.aiAudit(job.id)
      setAudit(r)
      notify(r.fromAi ? 'AI Deep Audit complete.' : 'Audit complete (rules fallback).')
    } catch (e) { notify(errText(e), true) } finally { setBusy('') }
  }

  async function runPitch() {
    if (!job) return
    setBusy('pitch')
    try {
      const r = await client.aiPitch(job.id)
      setPitch(r)
      notify(r.fromAi ? 'AI pitch ready.' : 'Draft pitch ready (rules fallback).')
    } catch (e) { notify(errText(e), true) } finally { setBusy('') }
  }

  async function copy(text: string, label: string) {
    try { await navigator.clipboard.writeText(text); notify(`Copied ${label}.`) }
    catch { notify(`Could not copy ${label}.`, true) }
  }

  function tailor() {
    if (!job) return
    if (!job.jdText.trim()) { notify('This job has no description text yet.', true); return }
    onTailor({ title: job.title, company: job.company, url: primaryUrl(job), jdText: job.jdText })
  }

  const next = job ? allowedNextStatuses(job.status) : []
  void thresholds

  return (
    <div className="jr-drawer-backdrop" onClick={(e) => e.target === e.currentTarget && onClose()}>
      <aside ref={panel} className="jr-drawer" role="dialog" aria-modal="true" aria-label="Job details">
        <div className="jr-drawer-head">
          <div>
            <h2>{job?.title ?? 'Loading…'}</h2>
            {job && <p>{[job.company, job.location, job.salaryLpa || job.salary].filter(Boolean).join(' · ')}</p>}
          </div>
          <button className="jr-icon" aria-label="Close" onClick={onClose}><X size={16} /></button>
        </div>
        {!job && <p className="jr-empty" role="status">Loading job…</p>}
        {job && <div className="jr-drawer-body">
          <div className="jr-drawer-top">
            <ScoreRing score={job.score} bucket={job.bucket} big />
            <div>
              <Pill tone={decisionTone(job.decision)}>{DECISION_LABEL[job.decision]}</Pill>{' '}
              <Pill tone={jobStatusTone(job.status)}>{JOB_STATUS_LABEL[job.status]}</Pill>{' '}
              {job.validity && <Pill tone={VALIDITY_META[job.validity].tone}>{VALIDITY_META[job.validity].label}</Pill>}{' '}
              {job.workMode && WORK_MODE_LABEL[job.workMode] && <Pill tone={job.workMode === 'remote' ? 'good' : 'muted'}>{WORK_MODE_LABEL[job.workMode]}</Pill>}{' '}
              {job.directApply && <Pill tone="info">Direct apply</Pill>}{' '}
              {job.isAgency && <Pill tone="warn">Agency</Pill>}{' '}
              {job.closed && <Pill tone="muted">closed</Pill>}{' '}
              {isSampleJob(job.sources) && <Pill tone="warn">Sample</Pill>}
              <p className="jr-reason">{job.decision === 'rejected' && job.rejectReason ? job.rejectReason : job.reason}</p>
              <small className="jr-dim">Posted {relativeTime(job.postedAt)} · first seen {relativeTime(job.firstSeenAt)} · last seen {relativeTime(job.lastSeenAt)}{job.minExperience !== null ? ` · ${job.minExperience}+ years asked` : ''}</small>
            </div>
          </div>

          <ApplyBlock links={job.links} closed={job.closed} />

          {/* JD Validity & Scam Audit + AI Deep Audit & AI Pitch */}
          {(job.checks?.length || job.ghostScore !== undefined) && (
            <section className="jr-audit" aria-label="JD validity and scam audit">
              <div className="jr-audit-head">
                <h4><ShieldAlert size={13} className="jr-inline-ico" aria-hidden="true" /> JD Validity &amp; Scam Audit</h4>
                {job.ghostScore !== undefined && (
                  <div className="jr-ghost-meter" title="Estimated ghost-job risk based on age, missing details, vague JD, and scam flags">
                    <span>Ghost risk</span>
                    <div className="jr-ghost-track">
                      <i className={job.ghostScore >= 60 ? 'bad' : job.ghostScore >= 35 ? 'warn' : 'good'} style={{ width: `${Math.min(100, Math.max(4, job.ghostScore))}%` }} />
                    </div>
                    <b className={job.ghostScore >= 60 ? 'jr-bad-text' : job.ghostScore >= 35 ? 'jr-warn-text' : 'jr-good-text'}>{job.ghostScore}%</b>
                  </div>
                )}
              </div>
              {job.validityReason && <p className="jr-dim jr-mt-4">{job.validityReason}</p>}
              {job.checks && job.checks.length > 0 && (
                <ul className="jr-checklist">
                  {job.checks.map((c, i) => (
                    <li key={`${c.code}-${i}`} className={`jr-check-item ${c.status}`}>
                      {c.status === 'ok' ? <CheckCircle2 size={13} aria-hidden="true" /> : <TriangleAlert size={13} aria-hidden="true" />}
                      <span>{c.label}</span>
                    </li>
                  ))}
                </ul>
              )}
              <div className="jr-form-actions">
                <button type="button" className="jr-btn small primary" disabled={busy === 'audit'} onClick={() => void runAudit()}>
                  <Sparkles size={11} /> {busy === 'audit' ? 'Auditing…' : 'AI Deep Audit'}
                </button>
                <button type="button" className="jr-btn small" disabled={busy === 'pitch'} onClick={() => void runPitch()}>
                  <Bot size={11} /> {busy === 'pitch' ? 'Drafting…' : 'AI Pitch & Prep'}
                </button>
              </div>
              {audit && (
                <div className="jr-ai-box">
                  <div className="jr-audit-head">
                    <b>AI Deep Verdict <Pill tone={audit.fromAi ? 'good' : 'warn'}>{audit.fromAi ? 'AI' : 'Rules fallback'}</Pill></b>
                    <small className="jr-dim">Confidence {audit.confidence}% · Ghost {audit.ghostRisk}%</small>
                  </div>
                  <p>{audit.summary}</p>
                  {audit.greenFlags.length > 0 && <ul className="jr-checklist">{audit.greenFlags.map((g, i) => <li key={i} className="jr-check-item ok"><CheckCircle2 size={12} aria-hidden="true" /><span>{g}</span></li>)}</ul>}
                  {audit.redFlags.length > 0 && <ul className="jr-checklist">{audit.redFlags.map((r, i) => <li key={i} className="jr-check-item error"><TriangleAlert size={12} aria-hidden="true" /><span>{r}</span></li>)}</ul>}
                  {audit.tailorTips.length > 0 && <><b>AI tailoring tips:</b><ul className="jr-reqs">{audit.tailorTips.map((t, i) => <li key={i}>{t}</li>)}</ul></>}
                </div>
              )}
              {pitch && (
                <div className="jr-ai-box">
                  <div className="jr-audit-head">
                    <b>AI Pitch &amp; Interview Prep <Pill tone={pitch.fromAi ? 'good' : 'warn'}>{pitch.fromAi ? 'AI' : 'Rules fallback'}</Pill></b>
                    <button type="button" className="jr-link" onClick={() => void copy(pitch.recruiterNote, 'recruiter note')}>
                      <Copy size={11} className="jr-inline-ico" aria-hidden="true" /> Copy DM note
                    </button>
                  </div>
                  <small className="jr-dim"><b>Subject:</b> {pitch.subject}</small>
                  <pre>{pitch.recruiterNote}</pre>
                  <pre>{pitch.coverBlurb}</pre>
                  {pitch.interviewFocus.length > 0 && <><b>Likely interview focus:</b><ul className="jr-reqs">{pitch.interviewFocus.map((t, i) => <li key={i}>{t}</li>)}</ul></>}
                </div>
              )}
              {job.whyNotHigher && job.whyNotHigher.length > 0 && (
                <div className="jr-why-box">
                  <div className="jr-audit-head">
                    <b>Why not higher?</b>
                    {job.jdText.trim() && (
                      <button type="button" className="jr-link" onClick={tailor}>
                        <WandSparkles size={11} className="jr-inline-ico" aria-hidden="true" /> Tailor resume
                      </button>
                    )}
                  </div>
                  <ul>{job.whyNotHigher.map((tip, i) => <li key={i}>{tip}</li>)}</ul>
                </div>
              )}
            </section>
          )}

          <FitCheck jobId={job.id} hasJd={!!job.jdText.trim()} jdText={job.jdText} links={job.links} resume={fit.resume} client={client} autoStart={autoFit}
            onTailor={tailor} onUpload={fit.onUpload} onOpenPreferences={() => { onClose(); fit.onOpenPreferences() }}
            onOpenReport={(analysis) => fit.onOpenAnalysis({ title: job.title, company: job.company, url: primaryUrl(job), jdText: analysis.jdText }, analysis)} />

          <div className="jr-drawer-actions">
            {next.includes('shortlisted') && (
              <button type="button" className="jr-btn primary" disabled={busy === 'status'} onClick={() => void move('shortlisted')}>
                Shortlist
              </button>
            )}
            {next.includes('applied') && (
              <button type="button" className="jr-btn primary" disabled={busy === 'status'} onClick={() => void move('applied')}>
                Mark applied
              </button>
            )}
            {next.includes('dismissed') && (
              <button type="button" className="jr-btn" disabled={busy === 'status'} onClick={() => void move('dismissed')}>
                Dismiss
              </button>
            )}
            <label className="jr-field inline"><span>Status</span>
              <select value="" disabled={!next.length || busy === 'status'} onChange={(e) => e.target.value && void move(e.target.value as JobStatus)}>
                <option value="">{next.length ? `Move from ${JOB_STATUS_LABEL[job.status]}…` : 'No further moves'}</option>
                {next.map((s) => <option key={s} value={s}>{JOB_STATUS_LABEL[s]}</option>)}
              </select>
            </label>
            {canSendToApplyForge(job.status) && <button className="jr-btn primary" disabled={busy === 'send'} onClick={() => void send()}><Send size={12} /> {busy === 'send' ? 'Sending…' : 'Send to ApplyForge'}</button>}
          </div>
          {sent && <p className="jr-banner good">{sent.alreadySent ? 'This job was already in ApplyForge' : 'Sent to ApplyForge'} (job {sent.applyforgeJobId}). Nothing was submitted to the employer.</p>}

          <PeoplePanel jobId={job.id} company={job.company} client={client} onError={(e) => notify(errText(e), true)} />

          <h4>Score breakdown</h4>
          <div className="jr-bars">{breakdownRows(job.breakdown).map((r) => (
            <div key={r.key} className="jr-bar"><span>{r.label}</span><div><i style={{ width: `${r.pct}%` }} /></div><b>{Math.round(r.value)}<small> / {r.max}</small></b></div>
          ))}</div>

          <div className="jr-two">
            <div><h4>Matched ({job.requirements.matched.length})</h4><div className="jr-tags good">{job.requirements.matched.map((s) => <span key={s}>{s}</span>)}</div></div>
            <div><h4>Gaps ({job.requirements.gaps.length})</h4><div className="jr-tags warn">{job.requirements.gaps.map((s) => <span key={s}>{s}</span>)}</div></div>
          </div>
          {job.requirements.mustHave.length > 0 && <><h4>Must have</h4><p className="jr-dim">{job.requirements.mustHave.join(' · ')}</p></>}
          {job.requirements.niceToHave.length > 0 && <><h4>Nice to have</h4><p className="jr-dim">{job.requirements.niceToHave.join(' · ')}</p></>}

          {job.events.length > 0 && <><h4>Status history</h4><ul className="jr-history">{job.events.map((ev, i) => (
            <li key={i}><span className="jr-dim">{formatDateTime(ev.at)}</span> {ev.from || '—'} → <b>{ev.to}</b></li>
          ))}</ul></>}

          <h4>Job description</h4>
          <pre className="jr-jd">{job.jdText || 'No description text was captured for this job.'}</pre>
        </div>}
      </aside>
    </div>
  )
}

/* ---------- Runs ---------- */

function RunsTab({ client, notify, version, activeRunId }: {
  client: JobRadarClient; notify: JobRadarProps['notify']; version: number; activeRunId: number | null
}) {
  const [page, setPage] = useState(1)
  const [runs, setRuns] = useState<Run[]>([])
  const [total, setTotal] = useState(0)
  const [selected, setSelected] = useState<number | null>(null)
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState('')
  const [retry, setRetry] = useState(0)

  useEffect(() => {
    let cancelled = false
    client.listRuns(page, RUNS_PAGE_SIZE).then((r) => { if (!cancelled) { setRuns(r.items); setTotal(r.total); setLoadError('') } })
      .catch((e) => { if (!cancelled) setLoadError(errText(e)) })
      .finally(() => { if (!cancelled) setLoading(false) })
    return () => { cancelled = true }
  }, [client, page, version, retry])

  const pages = Math.max(1, Math.ceil(total / RUNS_PAGE_SIZE))

  return (
    <div className="jr-stack">
      <div className="jr-panel">
        {loadError && <div className="jr-banner bad" role="alert"><TriangleAlert size={14} /> {loadError} <button className="jr-link" onClick={() => setRetry((n) => n + 1)}>Retry</button></div>}
        <div className="jr-scroll"><table className="jr-table">
          <thead><tr><th>Run</th><th>Trigger</th><th>Status</th><th>Started</th><th>Duration</th><th>Fetched</th><th>New</th><th>Matched</th></tr></thead>
          <tbody>
            {runs.map((r) => (
              <tr key={r.id} onClick={() => setSelected(r.id)} className={`clickable${selected === r.id ? ' selected' : ''}`}>
                <td><button type="button" className="jr-title-btn" aria-label={`Show run ${r.id}`} onClick={(e) => { e.stopPropagation(); setSelected(r.id) }}>#{r.id}</button></td>
                <td className="jr-dim">{r.trigger}</td>
                <td><Pill tone={runStatusTone(r.status)}>{RUN_STATUS_LABEL[r.status]}</Pill></td>
                <td title={r.startedAt}>{formatDateTime(r.startedAt)}</td>
                <td>{isRunActive(r.status) ? '…' : formatDuration(r.durationMs)}</td>
                <td>{r.fetched}</td><td>{r.newJobs}</td><td>{r.matched}</td>
              </tr>
            ))}
            {!runs.length && <tr><td colSpan={8} className="jr-empty">{loading ? 'Loading runs…' : loadError ? 'Runs could not be loaded.' : 'No runs yet. Press Run now to start one.'}</td></tr>}
          </tbody>
        </table></div>
        <div className="jr-pager">
          <span className="jr-dim">{total} run{total === 1 ? '' : 's'}</span>
          <button className="jr-icon" aria-label="Previous page" disabled={page <= 1} onClick={() => setPage((p) => p - 1)}><ChevronLeft size={14} /></button>
          <span>{page} / {pages}</span>
          <button className="jr-icon" aria-label="Next page" disabled={page >= pages} onClick={() => setPage((p) => p + 1)}><ChevronRight size={14} /></button>
        </div>
      </div>
      {selected !== null && <RunDetailView key={selected} id={selected} client={client} notify={notify} version={version} live={activeRunId === selected} onClose={() => setSelected(null)} />}
    </div>
  )
}

function RunDetailView({ id, client, notify, version, live, onClose }: {
  id: number; client: JobRadarClient; notify: JobRadarProps['notify']; version: number; live: boolean; onClose: () => void
}) {
  const [run, setRun] = useState<RunDetail | null>(null)
  const [logSource, setLogSource] = useState('')
  const [minLevel, setMinLevel] = useState<LogLevel>('debug')

  useEffect(() => {
    let cancelled = false
    let timer: ReturnType<typeof setTimeout> | undefined
    const load = () => client.getRun(id).then((r) => {
      if (cancelled) return
      setRun(r)
      if (live || isRunActive(r.status)) timer = setTimeout(load, 5_000)
    }).catch((e) => { if (!cancelled) notify(errText(e), true) })
    void load()
    return () => { cancelled = true; clearTimeout(timer) }
  }, [id, client, notify, version, live])

  // The details sit below a long list, so bring them into view.
  const box = useRef<HTMLDivElement>(null)
  useEffect(() => { box.current?.scrollIntoView({ behavior: 'smooth', block: 'nearest' }) }, [run?.id])

  const logs = run ? filterLogs(run.logs, { source: logSource || undefined, minLevel }) : []

  return (
    <div ref={box} className="jr-panel">
      <div className="jr-section-head">
        <h3>Run #{id} {run && <Pill tone={runStatusTone(run.status)}>{RUN_STATUS_LABEL[run.status]}</Pill>}</h3>
        {run && <span className="jr-dim">{run.trigger} · started {formatDateTime(run.startedAt)} · {formatDuration(run.durationMs)} · fetched {run.fetched}, new {run.newJobs}, matched {run.matched}</span>}
        <button className="jr-icon" aria-label="Close run" onClick={onClose}><X size={14} /></button>
      </div>
      {!run ? <p className="jr-empty">Loading run…</p> : <>
        {run.error && <p className="jr-banner bad">{run.error}</p>}

        <h4>Sources</h4>
        <div className="jr-scroll"><table className="jr-table compact">
          <thead><tr><th>Source</th><th>Status</th><th>Jobs</th><th>Time</th><th>Error</th><th aria-label="Log" /></tr></thead>
          <tbody>{run.sources.map((s) => (
            <tr key={s.source}>
              <td><b>{sourceLabel(s.source)}</b></td>
              <td><Pill tone={sourceStatusTone(s.status)}>{s.status}</Pill></td>
              <td>{s.fetched}</td>
              <td>{formatDuration(s.durationMs)}</td>
              <td className="jr-err">{s.errorCode ? <code>{s.errorCode}</code> : null} {s.errorText}</td>
              <td><button className="jr-link" onClick={() => setLogSource(s.source)}><Eye size={11} /> View log</button></td>
            </tr>
          ))}
          {!run.sources.length && <tr><td colSpan={6} className="jr-empty">No sources ran.</td></tr>}</tbody>
        </table></div>

        <h4>Processing steps</h4>
        <div className="jr-chain">{run.agents.map((a, i) => (
          <div className="jr-chain-item" key={`${a.agent}-${i}`}>
            {i > 0 && <span className="jr-arrow" aria-hidden="true">→</span>}
            <div className={`jr-agent ${a.status}`} title={a.note}>
              <div className="jr-agent-head"><Bot size={12} /> <b>{a.agent}</b> <Pill tone={sourceStatusTone(a.status)}>{a.status}</Pill></div>
              <small>{a.model || 'no model'}</small>
              <div className="jr-agent-stats"><span>{a.itemsIn} → {a.itemsOut}</span><span>{a.llmCalls} LLM call{a.llmCalls === 1 ? '' : 's'}</span><span>{formatDuration(a.durationMs)}</span></div>
              {a.note && <small className="jr-note">{a.note}</small>}
            </div>
          </div>
        ))}{!run.agents.length && <p className="jr-empty">No agent steps recorded.</p>}</div>

        <div className="jr-section-head">
          <h4>Log</h4>
          {logSource && <span className="jr-chip">{logSource} <button aria-label="Show all sources" onClick={() => setLogSource('')}><X size={10} /></button></span>}
          <select aria-label="Minimum log level" value={minLevel} onChange={(e) => setMinLevel(e.target.value as LogLevel)}>
            {LOG_LEVELS.map((l) => <option key={l} value={l}>{l} and up</option>)}
          </select>
        </div>
        <div className="jr-logs">{logs.map((l, i) => (
          <div key={i} className={`jr-log ${logLevelTone(l.level)}`}>
            <span className="jr-dim">{formatClock(l.at)}</span><b>{l.level}</b><span className="jr-dim">{[l.stage, l.source].filter(Boolean).join(' · ')}</span><span>{l.message}</span>
          </div>
        ))}{!logs.length && <p className="jr-empty">No log lines.</p>}</div>
      </>}
    </div>
  )
}

/* ---------- Filters ---------- */

function FiltersTab({ client, notify, draft, setDraft, onSave, saving, dirty }: {
  client: JobRadarClient; notify: JobRadarProps['notify']; draft: Settings
  setDraft: Dispatch<SetStateAction<Settings | null>>; onSave: () => void; saving: boolean; dirty: boolean
}) {
  const [preview, setPreview] = useState<PreviewResult | null>(null)
  const [previewing, setPreviewing] = useState(false)
  const [resumeText, setResumeText] = useState('')
  const [filling, setFilling] = useState(false)
  const [suggestion, setSuggestion] = useState('')
  const f = draft.filters
  const problems = validateFilters(f)

  const set = useCallback(<K extends keyof Settings['filters']>(k: K, v: Settings['filters'][K]) => {
    setDraft((d) => (d ? { ...d, filters: { ...d.filters, [k]: v } } : d))
  }, [setDraft])

  async function runPreview() {
    setPreviewing(true)
    try { setPreview(await client.previewFilters(f)) } catch (e) { notify(errText(e), true) } finally { setPreviewing(false) }
  }

  async function fill() {
    if (!resumeText.trim()) { notify('Paste your resume text first.', true); return }
    setFilling(true)
    try {
      const r = await client.profileFromResume(resumeText)
      set('skills', r.skills)
      setSuggestion(`Filled ${r.skills.length} skill${r.skills.length === 1 ? '' : 's'}${r.years !== null ? `; your resume shows about ${r.years} year${r.years === 1 ? '' : 's'} of experience` : ''}. Review them, then Save.`)
    } catch (e) { notify(errText(e), true) } finally { setFilling(false) }
  }

  return (
    <div className="jr-settings">
      <div className="jr-panel">
        <div className="jr-grid">
          <ListField label="Roles" value={f.roles} onChange={(v) => set('roles', v)} placeholder="SRE, Software Engineer, AI Engineer" />
          <ListField label="Locations" value={f.locations} onChange={(v) => set('locations', v)} placeholder="Bengaluru, Chennai, Remote" />
          <ListField label="Skills" value={f.skills} onChange={(v) => set('skills', v)} rows={3} placeholder="Python, PowerShell, MCP" />
          <ListField label="Block words" value={f.blockWords} onChange={(v) => set('blockWords', v)} rows={3} placeholder="campus only, 5+ years" />
          <ListField label="Companies to allow (empty = any)" value={f.companiesAllow} onChange={(v) => set('companiesAllow', v)} />
          <ListField label="Companies to block" value={f.companiesBlock} onChange={(v) => set('companiesBlock', v)} />
        </div>
        <div className="jr-grid five">
          <NumberField label="Max years asked" value={f.maxMinExperience} onChange={(n) => set('maxMinExperience', n)} />
          <NumberField label="Stretch years" value={f.stretchExperience} onChange={(n) => set('stretchExperience', n)} hint="review band" />
          <NumberField label="Max age (days)" value={f.maxAgeDays} onChange={(n) => set('maxAgeDays', n)} />
          <NumberField label="Match at score" value={f.thresholds.match} max={100} onChange={(n) => set('thresholds', { ...f.thresholds, match: n })} />
          <NumberField label="Review at score" value={f.thresholds.review} max={100} onChange={(n) => set('thresholds', { ...f.thresholds, review: n })} />
        </div>
        {problems.length > 0 && <p className="jr-banner warn">{problems.join(' ')}</p>}
        <div className="jr-form-actions">
          <button className="jr-btn" onClick={() => void runPreview()} disabled={previewing || problems.length > 0}><Eye size={12} /> {previewing ? 'Previewing…' : 'Preview changes'}</button>
          <button className="jr-btn primary" onClick={onSave} disabled={saving || !dirty || problems.length > 0}><Save size={12} /> {saving ? 'Saving…' : 'Save'}</button>
          {dirty && <span className="jr-dim">Unsaved changes</span>}
        </div>
        {preview && <div className="jr-preview">
          <div className="jr-totals"><span>Total <b>{preview.total}</b></span><span>Match <b className="good">{preview.match}</b></span><span>Review <b className="warn">{preview.review}</b></span><span>Rejected <b className="bad">{preview.rejected}</b></span></div>
          {preview.changed.length ? <div className="jr-scroll"><table className="jr-table compact"><thead><tr><th>Job</th><th>Company</th><th>Now</th><th>With these filters</th></tr></thead>
            <tbody>{preview.changed.map((c) => <tr key={c.id}><td>{c.title}</td><td>{c.company}</td><td><Pill tone={decisionTone(c.from)}>{DECISION_LABEL[c.from]}</Pill></td><td><Pill tone={decisionTone(c.to)}>{DECISION_LABEL[c.to]}</Pill></td></tr>)}</tbody></table></div>
            : <p className="jr-empty">No job would change its decision.</p>}
        </div>}
      </div>
      <div className="jr-panel">
        <h3><WandSparkles size={13} /> Fill skills from my resume</h3>
        <textarea rows={5} value={resumeText} onChange={(e) => setResumeText(e.target.value)} placeholder="Paste your resume text" aria-label="Resume text" />
        <button className="jr-btn" onClick={() => void fill()} disabled={filling || !resumeText.trim()}>{filling ? 'Reading…' : 'Fill skills'}</button>
        {suggestion && <p className="jr-dim">{suggestion}</p>}
        <p className="jr-dim">The skills replace the Skills field above. Nothing is saved until you press Save.</p>
      </div>
    </div>
  )
}

/* ---------- Schedule & sources ---------- */

function timeZones(): string[] {
  const i = Intl as unknown as { supportedValuesOf?: (k: string) => string[] }
  try { return i.supportedValuesOf?.('timeZone') ?? [] } catch { return [] }
}

function ScheduleTab({ draft, setDraft, onSave, saving, dirty, token, onToken }: {
  draft: Settings; setDraft: Dispatch<SetStateAction<Settings | null>>; onSave: () => void
  saving: boolean; dirty: boolean; token: string; onToken: (t: string) => void
}) {
  const zones = useMemo(timeZones, [])
  const src = draft.sources
  const upd = (fn: (d: Settings) => Settings) => setDraft((d) => (d ? fn(d) : d))
  const setSrc = <K extends keyof Settings['sources']>(k: K, v: Settings['sources'][K]) => upd((d) => ({ ...d, sources: { ...d.sources, [k]: v } }))
  const hours = draft.schedule.hours

  return (
    <div className="jr-settings">
      <p className="jr-note-box jr-wide"><Mail size={13} aria-hidden="true" /><span>These are the settings of the main flow. To add the LinkedIn, Naukri, Indeed (Google Jobs) source, use the Flow tab.</span></p>
      <div className="jr-panel">
        <h3>Schedule</h3>
        <div className="jr-hours" role="group" aria-label="Run hours">
          {Array.from({ length: 24 }, (_, h) => (
            <label key={h} className={hours.includes(h) ? 'on' : ''}>
              <input type="checkbox" checked={hours.includes(h)} onChange={() => upd((d) => ({ ...d, schedule: { ...d.schedule, hours: toggleHour(d.schedule.hours, h) } }))} />
              {String(h).padStart(2, '0')}
            </label>
          ))}
        </div>
        <div className="jr-form-actions">
          <span className="jr-dim">{formatHours(hours)}</span>
          <button className="jr-link" onClick={() => upd((d) => ({ ...d, schedule: { ...d.schedule, hours: [...DEFAULT_HOURS] } }))}>Reset to 00, 06, 12, 18</button>
        </div>
        <label className="jr-field">
          <span>Time zone</span>
          <input list="jr-zones" value={draft.schedule.timezone} onChange={(e) => upd((d) => ({ ...d, schedule: { ...d.schedule, timezone: e.target.value } }))} placeholder="Asia/Kolkata" />
          <datalist id="jr-zones">{zones.map((z) => <option key={z} value={z} />)}</datalist>
        </label>

        <h4>AI model</h4>
        <div className="jr-grid">
          <NumberField label="Max AI calls per run" value={draft.llm.maxCallsPerRun} onChange={(n) => upd((d) => ({ ...d, llm: { ...d.llm, maxCallsPerRun: n } }))} />
          <Check label="Let AI re-check borderline jobs" checked={draft.llm.triageReview} onChange={(v) => upd((d) => ({ ...d, llm: { ...d.llm, triageReview: v } }))} />
        </div>
      </div>

      <div className="jr-panel">
        <h3>Sources</h3>
        <Check label="Sample feeds (demo and offline use)" checked={src.samples.enabled} onChange={(v) => setSrc('samples', { enabled: v })} />
        <div className="jr-grid">
          <ListField label="Greenhouse board tokens" value={src.greenhouse} onChange={(v) => setSrc('greenhouse', v)} placeholder="stripe, airbnb" />
          <ListField label="Lever company slugs" value={src.lever} onChange={(v) => setSrc('lever', v)} />
          <ListField label="Ashby company slugs" value={src.ashby} onChange={(v) => setSrc('ashby', v)} />
        </div>
        <h4>Adzuna</h4>
        <Check label="Use Adzuna" checked={src.adzuna.enabled} onChange={(v) => setSrc('adzuna', { ...src.adzuna, enabled: v })} />
        <div className="jr-grid five">
          <TextField label="Country" value={src.adzuna.country} onChange={(v) => setSrc('adzuna', { ...src.adzuna, country: v })} placeholder="in" />
          <TextField label="What" value={src.adzuna.what} onChange={(v) => setSrc('adzuna', { ...src.adzuna, what: v })} placeholder="site reliability engineer" />
          <TextField label="Where" value={src.adzuna.where} onChange={(v) => setSrc('adzuna', { ...src.adzuna, where: v })} placeholder="Bengaluru" />
          <NumberField label="Max days old" value={src.adzuna.maxDaysOld} onChange={(n) => setSrc('adzuna', { ...src.adzuna, maxDaysOld: n })} />
          <NumberField label="Pages" value={src.adzuna.pages} min={1} onChange={(n) => setSrc('adzuna', { ...src.adzuna, pages: n })} />
        </div>
        <h4>Gmail job alerts</h4>
        <Check label="Read LinkedIn and Naukri alert emails" checked={src.gmail.enabled} onChange={(v) => setSrc('gmail', { ...src.gmail, enabled: v })} />
        <TextField label="Gmail search query" value={src.gmail.query} onChange={(v) => setSrc('gmail', { ...src.gmail, query: v })} placeholder="from:(jobalerts-noreply@linkedin.com) newer_than:2d" />
        <p className="jr-note-box"><Mail size={12} /> Job Radar never logs in to LinkedIn or Naukri, never scrapes them and never submits applications.</p>
        <div className="jr-form-actions">
          <button className="jr-btn primary" onClick={onSave} disabled={saving || !dirty}><Save size={12} /> {saving ? 'Saving…' : 'Save'}</button>
          {dirty && <span className="jr-dim">Unsaved changes (filters included)</span>}
        </div>
      </div>

      <div className="jr-panel jr-wide"><TokenField token={token} onSave={onToken} /></div>
    </div>
  )
}

/* ---------- Insights ---------- */

function InsightsTab({ client, notify, version }: { client: JobRadarClient; notify: JobRadarProps['notify']; version: number }) {
  const [gaps, setGaps] = useState<SkillGaps | null>(null)
  const [health, setHealth] = useState<SourceHealth | null>(null)
  const [digest, setDigest] = useState<Digest | null>(null)
  const [marking, setMarking] = useState(false)
  const [digestNonce, setDigestNonce] = useState(0)
  const [error, setError] = useState('')
  const [retry, setRetry] = useState(0)

  useEffect(() => {
    let cancelled = false
    setError('')
    const failed = (e: unknown) => { if (!cancelled) setError(errText(e)) }
    client.skillGaps(10).then((g) => { if (!cancelled) setGaps(g) }).catch(failed)
    client.sourceHealth().then((h) => { if (!cancelled) setHealth(h) }).catch(failed)
    return () => { cancelled = true }
  }, [client, version, retry])

  useEffect(() => {
    let cancelled = false
    client.getDigest().then((d) => { if (!cancelled) setDigest(d) }).catch((e) => { if (!cancelled) setError(errText(e)) })
    return () => { cancelled = true }
  }, [client, version, digestNonce, retry])

  async function markSent() {
    setMarking(true)
    try {
      const r = await client.markDigestSent()
      notify(`Digest marked as sent at ${formatClock(r.sentAt)}.`)
      setDigestNonce((n) => n + 1)
    } catch (e) { notify(errText(e), true) } finally { setMarking(false) }
  }

  const maxGap = Math.max(1, ...(gaps?.items.map((g) => g.count) ?? []))

  return (
    <div className="jr-stack">
    {error && <div className="jr-banner bad" role="alert"><TriangleAlert size={14} /> {error} <button className="jr-link" onClick={() => setRetry((n) => n + 1)}>Retry</button></div>}
    <div className="jr-insights">
      <AnalyticsPanel client={client} version={version} />
      <div className="jr-panel">
        <h3>Skill gaps</h3>
        <p className="jr-dim">{gaps ? `Skills most often missing, across ${gaps.basedOn} matched job${gaps.basedOn === 1 ? '' : 's'}.` : error ? 'Not loaded.' : 'Loading…'}</p>
        <div className="jr-bars">{gaps?.items.map((g) => (
          <div key={g.skill} className="jr-bar"><span>{g.skill}</span><div><i className="warn" style={{ width: `${(g.count / maxGap) * 100}%` }} /></div><b>{g.count}</b></div>
        ))}</div>
        {gaps && !gaps.items.length && <p className="jr-empty">No gaps yet.</p>}
      </div>
      <div className="jr-panel">
        <h3>Source health</h3>
        <ul className="jr-health">{health?.items.map((s) => (
          <li key={s.source}>
            <i className={`jr-health-dot ${s.healthy ? 'good' : 'bad'}`} />
            <b>{sourceLabel(s.source)}</b>
            <span className="jr-dim">{s.lastStatus || '—'}{s.consecutiveFailures ? ` · ${s.consecutiveFailures} failure${s.consecutiveFailures === 1 ? '' : 's'} in a row` : ''}{s.consecutiveZero ? ` · ${s.consecutiveZero} empty run${s.consecutiveZero === 1 ? '' : 's'}` : ''}</span>
            {s.message && s.message !== s.lastStatus && <small>{s.message}</small>}
          </li>
        ))}</ul>
        {health && !health.items.length && <p className="jr-empty">No sources have run yet.</p>}
      </div>
      <div className="jr-panel jr-digest">
        <h3><Mail size={13} /> Email digest preview</h3>
        {!digest ? <p className="jr-empty">{error ? 'Not loaded.' : 'Loading…'}</p> : <>
          <p className="jr-dim">{digest.count} new job{digest.count === 1 ? '' : 's'} {digest.since ? `since ${formatDateTime(digest.since)}` : 'so far'}.</p>
          <p className="jr-subject"><b>Subject:</b> {digest.subject}</p>
          <pre className="jr-jd">{digest.text}</pre>
          <div className="jr-form-actions">
            <button className="jr-btn" onClick={() => void markSent()} disabled={marking || digest.count === 0}>{marking ? 'Marking…' : 'Mark as sent'}</button>
            <span className="jr-dim">The app does not send email. Copy the digest into your own mail if you want it, then mark it as sent.</span>
          </div>
        </>}
      </div>
    </div>
    </div>
  )
}

export default JobRadar
