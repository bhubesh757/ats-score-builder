import React, { useEffect, useMemo, useRef, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { z } from 'zod'
import {
  ArrowDownToLine, ArrowRight, ArrowUpRight, Check, CircleAlert, Copy, FileText, FileUp, Mail, Moon, PackageOpen,
  ScanText, Server, Settings2, Sparkles, Square, Sun, X,
} from 'lucide-react'
import {
  BUILTIN_PROVIDERS, DEFAULT_PROVIDER, apiGetSettings, apiProviders, savedKeys as keysOf, setApiBase,
  type KeyState, type ProviderCatalog,
} from '../../src/api/client'
import type { Outreach } from '../../src/ai/schemas'
import { Preferences, type PrefsValue } from '../../src/components/Preferences'
import { outreachFileName, outreachFiles, tailoredFiles } from '../../src/export/rolePack'
import { tailoredFileName } from '../../src/export/resumeDoc'
import type { FixResult } from '../../src/fix/fixer'
import { MIME, saveBlob } from '../../src/lib/download'
import { modelForProvider } from '../../src/lib/providers'
import { loadLocalKeys, loadSettings, loadTheme, migrateModel, saveTheme, type Theme } from '../../src/lib/storage'
import { parseResumeFile } from '../../src/parse'
import { analyze, fix as runFix, outreach as runOutreach, rolePack, tailoredResume, type AnalysisState } from '../../src/pipeline'
import type { JobGrab } from './extract'
import { abortableFetch, grabErrorMessage, SOURCE_LABEL, toPanelError, wordCount, type PanelError } from './panel'
import {
  DEFAULT_API, EMPTY_JOB, KEYS, clearResume, loadApiBase, loadJob, loadResume, normalizeApiBase, originPattern,
  saveApiBase, saveJob, saveResume, takePendingJob, type JobDraft, type PendingJob, type StorageArea, type StoredResume,
} from './storage'
import '../../src/styles.css'
import './sidepanel.css'

// MV3 pages forbid eval: tell zod not to probe `new Function` (the probe is caught, but Chrome still logs a CSP error)
z.config({ jitless: true })

const area: StorageArea = chrome.storage.local

type Busy = '' | 'parsing' | 'grabbing' | 'scoring' | 'fixing' | 'drafting'
type ServerState = { state: 'checking' | 'ok' | 'nodb' | 'down'; message: string }

function ErrorNote({ error, onPrefs }: { error: PanelError | null; onPrefs?: () => void }) {
  if (!error) return null
  return (
    <div className="sp-error" role="alert">
      <CircleAlert size={15} aria-hidden="true" />
      <div>
        <b>{error.message}</b>
        {error.hint && <span>{error.hint}</span>}
        {error.openPrefs && onPrefs && <button type="button" className="sp-link" onClick={onPrefs}>Open Preferences</button>}
      </div>
    </div>
  )
}

function CopyButton({ text, label }: { text: string; label: string }) {
  const [done, setDone] = useState(false)
  async function copy() {
    try {
      await navigator.clipboard.writeText(text)
      setDone(true)
      window.setTimeout(() => setDone(false), 1500)
    } catch { /* clipboard blocked: the text is still selectable */ }
  }
  return <button type="button" className="sp-chip" onClick={() => void copy()} aria-label={`Copy ${label}`}>{done ? <Check size={13} /> : <Copy size={13} />} {done ? 'Copied' : 'Copy'}</button>
}

function SidePanel() {
  const [ready, setReady] = useState(false)
  const [theme, setTheme] = useState<Theme>(loadTheme)
  const [apiBase, setApiBaseState] = useState(DEFAULT_API)
  const [apiDraft, setApiDraft] = useState(DEFAULT_API)
  const [server, setServer] = useState<ServerState>({ state: 'checking', message: '' })
  const [serverError, setServerError] = useState<PanelError | null>(null)

  const [resume, setResume] = useState<StoredResume | null>(null)
  const [resumeError, setResumeError] = useState<PanelError | null>(null)
  const [dragging, setDragging] = useState(false)
  const fileInput = useRef<HTMLInputElement>(null)

  const [job, setJob] = useState<JobDraft>(EMPTY_JOB)
  const [grabNote, setGrabNote] = useState('')
  const [grabError, setGrabError] = useState<PanelError | null>(null)

  const [initial] = useState(loadSettings)
  const [provider, setProvider] = useState<string | null>(initial.provider ?? null)
  const [model, setModel] = useState(initial.model)
  const [target, setTarget] = useState(initial.target)
  const [localKeys, setLocalKeys] = useState<Record<string, string>>(loadLocalKeys)
  const [catalog, setCatalog] = useState<ProviderCatalog | null>(null)
  const [serverStore, setServerStore] = useState<boolean | null>(null)
  const [savedKeys, setSavedKeys] = useState<Record<string, KeyState>>({})
  const [prefsOpen, setPrefsOpen] = useState(false)

  const [busy, setBusy] = useState<Busy>('')
  const [progress, setProgress] = useState('')
  const [analysis, setAnalysis] = useState<AnalysisState | null>(null)
  const [fixResult, setFixResult] = useState<FixResult | null>(null)
  const [drafts, setDrafts] = useState<Outreach | null>(null)
  const [scoreError, setScoreError] = useState<PanelError | null>(null)
  const [fixError, setFixError] = useState<PanelError | null>(null)
  const [outreachError, setOutreachError] = useState<PanelError | null>(null)
  const [downloadError, setDownloadError] = useState<PanelError | null>(null)
  const [status, setStatus] = useState<{ text: string; error: boolean }>({ text: '', error: false })
  const cancelRef = useRef<(() => void) | null>(null)

  const report = fixResult?.report ?? analysis?.report
  const score = report?.total ?? 0
  const tone = score >= 80 ? 'good' : score >= 60 ? 'warm' : 'low'
  const stale = !!analysis && (analysis.jdText !== job.text || analysis.resumeText !== resume?.text)
  const providers = catalog?.providers ?? BUILTIN_PROVIDERS
  const providerLabel = providers.find((p) => p.id === provider)?.label ?? 'the AI provider'
  const roleName = job.company.trim() || analysis?.jd.company || analysis?.jd.title || job.title.trim() || 'Role'
  const canScore = !!resume?.text.trim() && !!job.text.trim() && busy === ''

  const currentSettings = () => ({
    provider: provider ?? undefined, model, target,
    apiKey: serverStore || !provider ? undefined : localKeys[provider] || undefined,
  })

  /** Short status line at the bottom (above any dialog). Errors stay longer. */
  function say(text: string, error = false) {
    const next = { text, error }
    setStatus(next)
    window.setTimeout(() => setStatus((s) => (s === next ? { text: '', error: false } : s)), error ? 8000 : 4000)
  }

  function resetResults() {
    setAnalysis(null)
    setFixResult(null)
    setDrafts(null)
    setScoreError(null)
    setFixError(null)
    setOutreachError(null)
    setDownloadError(null)
  }

  /** Loads the provider catalog and this extension's workspace settings from the server (never history). */
  function connect(base: string) {
    setServer({ state: 'checking', message: '' })
    apiGetSettings()
      .then((st) => {
        setServerStore(true)
        setServer({ state: 'ok', message: '' })
        if (st.provider) setProvider(st.provider)
        const p = st.provider ?? (st.model ? DEFAULT_PROVIDER : null)
        if (st.model) setModel(migrateModel(p ?? '', st.model) ?? st.model)
        if (st.target) setTarget(st.target)
        setSavedKeys(keysOf(st))
      })
      .catch((e: unknown) => {
        setServerStore(false)
        const kind = (e as { kind?: string }).kind
        if (kind === 'network') setServer({ state: 'down', message: `Could not reach ${base}. Check that this computer is on your Tailscale network and the server is running.` })
        else setServer({ state: 'nodb', message: 'Connected. The server keeps no settings, so your key stays in this extension.' })
      })
    void apiProviders().then(setCatalog)
  }

  function applyPending(p: PendingJob) {
    setJob((j) => ({ ...j, text: p.text, title: p.title || j.title, url: p.url || j.url }))
    setGrabError(null)
    setGrabNote(`Took ${wordCount(p.text)} words from your selection.`)
    resetResults()
  }

  useEffect(() => {
    let live = true
    void (async () => {
      const base = await loadApiBase(area).catch(() => DEFAULT_API)
      setApiBase(base)
      if (!live) return
      setApiBaseState(base)
      setApiDraft(base)
      const [r, j, pending] = await Promise.all([
        loadResume(area).catch(() => null),
        loadJob(area).catch(() => null),
        takePendingJob(area).catch(() => null),
      ])
      if (!live) return
      setResume(r)
      if (j) setJob(j)
      if (pending) applyPending(pending)
      setReady(true)
      connect(base)
    })()
    const onChange = (changes: Record<string, chrome.storage.StorageChange>, areaName: string) => {
      if (areaName === 'local' && changes[KEYS.pendingJob]?.newValue) void takePendingJob(area).then((p) => { if (p) applyPending(p) })
    }
    chrome.storage.onChanged.addListener(onChange)
    return () => { live = false; chrome.storage.onChanged.removeListener(onChange) }
  }, [])

  // nothing chosen yet: adopt the server's default provider and its default model
  useEffect(() => {
    if (provider || !catalog || serverStore === null) return
    const p = catalog.providers.find((x) => x.id === catalog.defaultProvider) ?? catalog.providers[0]
    setProvider(p.id)
    setModel(modelForProvider(p, {}))
  }, [provider, catalog, serverStore])

  // keep the job draft across panel closes
  useEffect(() => {
    if (!ready) return
    const t = window.setTimeout(() => void saveJob(area, job), 400)
    return () => window.clearTimeout(t)
  }, [job, ready])

  // a file dropped outside the upload area must not navigate the panel to the file
  useEffect(() => {
    const stop = (e: DragEvent) => { if (e.dataTransfer?.types.includes('Files')) e.preventDefault() }
    window.addEventListener('dragover', stop)
    window.addEventListener('drop', stop)
    return () => { window.removeEventListener('dragover', stop); window.removeEventListener('drop', stop) }
  }, [])

  function toggleTheme() {
    const next: Theme = theme === 'light' ? 'dark' : 'light'
    setTheme(next)
    saveTheme(next)
  }

  async function handleFile(file?: File) {
    if (!file) return
    setBusy('parsing')
    setResumeError(null)
    try {
      const text = await parseResumeFile(file)
      setResume(await saveResume(area, file.name, text))
      resetResults()
      say(`Resume loaded: ${file.name}`)
    } catch (e) {
      setResumeError(toPanelError(e, apiBase))
    } finally {
      setBusy('')
      if (fileInput.current) fileInput.current.value = ''
    }
  }

  function onDrop(e: React.DragEvent) {
    e.preventDefault()
    setDragging(false)
    if (busy !== '') return
    const files = [...e.dataTransfer.files]
    if (files.length !== 1) { setResumeError({ message: files.length ? 'Drop one file at a time.' : 'That was not a file. Drop a PDF, DOCX or TXT file.' }); return }
    void handleFile(files[0])
  }

  async function removeResume() {
    await clearResume(area)
    setResume(null)
    resetResults()
    say('Resume removed from the extension.')
  }

  async function grab() {
    setBusy('grabbing')
    setGrabError(null)
    setGrabNote('')
    try {
      const [tab] = await chrome.tabs.query({ active: true, currentWindow: true })
      if (tab?.id === undefined) throw new Error('No active tab')
      await chrome.scripting.executeScript({ target: { tabId: tab.id }, files: ['content.js'] })
      const [res] = await chrome.scripting.executeScript({
        target: { tabId: tab.id },
        func: () => (globalThis as unknown as { __kindredExtract?: () => unknown }).__kindredExtract?.() ?? null,
      })
      const g = res?.result as JobGrab | null | undefined
      if (!g || typeof g.text !== 'string' || !g.text.trim()) {
        setGrabError({ message: 'No job description was found on this page.', hint: 'Select the description on the page and press Grab again, or paste it below.' })
        return
      }
      setJob((j) => ({ ...j, text: g.text, title: g.title || '', company: g.company || '', url: g.url || tab.url || '' }))
      resetResults()
      setGrabNote(`Took ${wordCount(g.text)} words from ${SOURCE_LABEL[g.source] ?? 'the page'}. Check it below.`)
    } catch (e) {
      setGrabError(grabErrorMessage(e))
    } finally {
      setBusy('')
    }
  }

  /** Runs one API step with cancel and timeout; returns null when it failed or was cancelled. */
  async function step<T>(kind: Busy, run: (f: typeof fetch) => Promise<T>, onError: (e: PanelError | null) => void): Promise<T | null> {
    const ctl = abortableFetch()
    cancelRef.current = ctl.cancel
    setBusy(kind)
    onError(null)
    try {
      return await run(ctl.fetch)
    } catch (e) {
      const why = ctl.reason()
      if (why === 'cancelled') say('Cancelled.')
      else if (why === 'timeout') onError({ message: 'The server took too long to answer.', hint: 'Try again, or pick a faster model in Preferences.' })
      else onError(toPanelError(e, apiBase))
      return null
    } finally {
      cancelRef.current = null
      setBusy('')
      setProgress('')
    }
  }

  async function runScore() {
    if (!resume || !job.text.trim()) return
    setProgress('Reading your resume and the role…')
    const state = await step('scoring', (f) => analyze(resume.text, job.text, currentSettings(), { fetch: f }), setScoreError)
    if (!state) return
    setAnalysis(state)
    setFixResult(null)
    setDrafts(null)
    setJob((j) => ({ ...j, title: j.title || state.jd.title || '', company: j.company || state.jd.company || '' }))
    say(`Match score: ${state.report.total} out of 100.`)
  }

  async function fixResume() {
    if (!analysis) return
    const result = await step('fixing', (f) => runFix(analysis, [], currentSettings(), setProgress, { fetch: f }), setFixError)
    if (!result) return
    setFixResult(result)
    setDrafts(null)
    if (result.error) setFixError({ message: result.error })
    else say(`Score ${result.before} → ${result.after}.`)
  }

  async function draftOutreach() {
    if (!analysis) return
    const input = { company: job.company.trim() || undefined, referrerName: job.referrer.trim() || undefined, jobUrl: job.url.trim() || undefined }
    const o = await step('drafting', (f) => runOutreach(analysis, fixResult, input, currentSettings(), { fetch: f }), setOutreachError)
    if (!o) return
    setDrafts(o)
    say(o.source === 'ai' ? 'Drafts are ready. Edit them before you send them yourself.' : 'The AI drafts did not pass the honesty check, so a plain template is shown.')
  }

  function download(kind: 'pdf' | 'tex' | 'docx') {
    if (!analysis) return
    setDownloadError(null)
    try {
      const r = tailoredResume(analysis, fixResult)
      const files = tailoredFiles(r)
      const data = kind === 'pdf' ? files.pdf() : kind === 'docx' ? files.docx() : files.tex
      const name = tailoredFileName(r.name || analysis.resume.name, roleName === 'Role' ? '' : roleName, kind)
      saveBlob(data as BlobPart, MIME[kind], name)
      say(`Saved ${name}.`)
    } catch {
      setDownloadError({ message: 'Could not build that file. Try another format.' })
    }
  }

  function downloadPack() {
    if (!analysis) return
    setDownloadError(null)
    try {
      const pack = rolePack(analysis, fixResult, drafts, { company: job.company.trim() || undefined, jobUrl: job.url.trim() || undefined })
      saveBlob(pack.bytes as BlobPart, MIME.zip, pack.fileName)
      say(drafts ? `Saved ${pack.fileName}.` : `Saved ${pack.fileName}. Draft the referral messages first to include them.`)
    } catch {
      setDownloadError({ message: 'Could not build the role pack.' })
    }
  }

  function downloadOutreach(kind: 'docx' | 'pdf') {
    if (!drafts) return
    try {
      const files = outreachFiles(drafts, roleName)
      const name = outreachFileName(roleName, kind)
      saveBlob((kind === 'docx' ? files.docx() : files.pdf()) as BlobPart, MIME[kind], name)
      say(`Saved ${name}.`)
    } catch {
      setOutreachError({ message: 'Could not build that file. Try the other format.' })
    }
  }

  function editDraft(patch: { subject?: string; body?: string; linkedinNote?: string; linkedinMessage?: string }) {
    setDrafts((d) => d && {
      ...d,
      linkedinNote: patch.linkedinNote ?? d.linkedinNote,
      linkedinMessage: patch.linkedinMessage ?? d.linkedinMessage,
      referralEmail: { subject: patch.subject ?? d.referralEmail.subject, body: patch.body ?? d.referralEmail.body },
    })
  }

  async function saveServer() {
    setServerError(null)
    const base = normalizeApiBase(apiDraft)
    if (!base) { setServerError({ message: 'Enter an https:// address, for example https://nova.tail3f778a.ts.net' }); return }
    try {
      if (base !== DEFAULT_API) {
        // must be the first await: Chrome only shows the permission prompt during the click
        const granted = await chrome.permissions.request({ origins: [originPattern(base)] })
        if (!granted) { setServerError({ message: 'Chrome did not allow access to that server, so it was not saved.' }); return }
      }
      const saved = await saveApiBase(area, base)
      setApiBase(saved)
      setApiBaseState(saved)
      setApiDraft(saved)
      setSavedKeys({})
      resetResults()
      connect(saved)
      say(`Server set to ${saved}.`)
    } catch (e) {
      setServerError(toPanelError(e, base))
    }
  }

  function onPrefsSaved(v: PrefsValue, message: string) {
    setProvider(v.provider)
    setModel(v.model)
    setTarget(v.target)
    setPrefsOpen(false)
    say(message)
  }

  const ringStyle = { '--progress': `${score * 3.6}deg` } as React.CSSProperties
  const missing = useMemo(() => report?.missingKeywords.slice(0, 10) ?? [], [report])
  const working = busy === 'scoring' || busy === 'fixing' || busy === 'drafting'
  const cancelButton = working && <button type="button" className="sp-chip" onClick={() => cancelRef.current?.()}><Square size={12} /> Cancel</button>

  return (
    <div className="app-shell sp" data-theme={theme}>
      <header className="sp-head">
        <span className="sp-brand"><span className="brand-leaf small" aria-hidden="true">k</span> kindred</span>
        <div className="sp-head-tools">
          <button type="button" className="sp-icon" onClick={toggleTheme} aria-label={`Switch to ${theme === 'light' ? 'dark' : 'light'} mode`} title={`Switch to ${theme === 'light' ? 'dark' : 'light'} mode`}>
            {theme === 'light' ? <Moon size={16} /> : <Sun size={16} />}
          </button>
          <button type="button" className="sp-icon" onClick={() => setPrefsOpen(true)} aria-label="Preferences" title="Preferences"><Settings2 size={16} /></button>
        </div>
      </header>

      {server.state === 'down' && <div className="sp-banner" role="alert"><CircleAlert size={15} aria-hidden="true" /><span>{server.message} <a className="sp-link" href="#sp-server">Change server</a></span></div>}

      <main className="sp-main">
        <section className="sp-card" aria-labelledby="sp-resume-title">
          <h2 id="sp-resume-title" className="sp-title"><span className="sp-step">1</span> Your resume</h2>
          {resume ? (
            <div className="sp-file">
              <FileText size={17} aria-hidden="true" />
              <div className="sp-file-info"><b title={resume.name}>Resume: {resume.name}</b><small>{wordCount(resume.text)} words · kept in this extension</small></div>
              <button type="button" className="sp-chip" onClick={() => fileInput.current?.click()} disabled={busy !== ''}>Replace</button>
              <button type="button" className="sp-icon" onClick={() => void removeResume()} aria-label="Remove resume" title="Remove resume" disabled={busy !== ''}><X size={15} /></button>
            </div>
          ) : (
            <button
              type="button"
              className={`sp-drop${dragging ? ' dragging' : ''}`}
              onClick={() => fileInput.current?.click()}
              disabled={busy === 'parsing'}
              onDragEnter={(e) => { if (e.dataTransfer.types.includes('Files')) { e.preventDefault(); setDragging(true) } }}
              onDragOver={(e) => { if (e.dataTransfer.types.includes('Files')) { e.preventDefault(); e.dataTransfer.dropEffect = 'copy' } }}
              onDragLeave={(e) => { if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setDragging(false) }}
              onDrop={onDrop}
            >
              <FileUp size={20} aria-hidden="true" />
              <span><b>{busy === 'parsing' ? 'Reading your file…' : dragging ? 'Drop your resume here' : 'Upload your resume'}</b><small>Click or drop a PDF, DOCX or TXT file (up to 10 MB)</small></span>
            </button>
          )}
          {resume && <div className="sp-dropline" onDragOver={(e) => { if (e.dataTransfer.types.includes('Files')) e.preventDefault() }} onDrop={onDrop}>{busy === 'parsing' ? 'Reading your file…' : 'Or drop a new file here to replace it'}</div>}
          <input ref={fileInput} className="hidden" type="file" accept=".pdf,.docx,.txt" aria-label="Choose a resume file" onChange={(e) => void handleFile(e.target.files?.[0])} />
          <ErrorNote error={resumeError} />
        </section>

        <section className="sp-card" aria-labelledby="sp-job-title">
          <h2 id="sp-job-title" className="sp-title"><span className="sp-step">2</span> Job description</h2>
          <button type="button" className="sp-primary ghost" onClick={() => void grab()} disabled={busy !== ''}>
            <ScanText size={16} aria-hidden="true" /> {busy === 'grabbing' ? 'Reading this page…' : 'Grab job description from this page'}
          </button>
          <p className="sp-hint">Uses the text you selected, if any. Otherwise it reads LinkedIn, Indeed, Naukri, Greenhouse, Lever, Workday and Wellfound job pages, or the main text of other pages.</p>
          {grabNote && <p className="sp-ok" role="status"><Check size={13} aria-hidden="true" /> {grabNote}</p>}
          <ErrorNote error={grabError} />
          <label className="sp-label" htmlFor="sp-jd">Job description <span>{wordCount(job.text)} words</span></label>
          <textarea id="sp-jd" className="sp-textarea" value={job.text} onChange={(e) => setJob({ ...job, text: e.target.value })} placeholder="Paste the job description here, or grab it from the page." />
          <div className="sp-grid">
            <label className="sp-label">Job title<input className="sp-input" value={job.title} onChange={(e) => setJob({ ...job, title: e.target.value })} maxLength={200} placeholder="For example Data Engineer" /></label>
            <label className="sp-label">Company<input className="sp-input" value={job.company} onChange={(e) => setJob({ ...job, company: e.target.value })} maxLength={120} placeholder="Company name" /></label>
            <label className="sp-label wide">Job link<input className="sp-input" type="url" value={job.url} onChange={(e) => setJob({ ...job, url: e.target.value })} maxLength={2000} placeholder="https://…" /></label>
          </div>
          {job.text && <button type="button" className="sp-link" onClick={() => { setJob({ ...EMPTY_JOB, referrer: job.referrer }); setGrabNote(''); resetResults() }}>Clear job</button>}
        </section>

        <section className="sp-card" aria-labelledby="sp-score-title" aria-busy={busy === 'scoring'}>
          <h2 id="sp-score-title" className="sp-title"><span className="sp-step">3</span> Match score</h2>
          <div className="sp-row">
            <button type="button" className="sp-primary" onClick={() => void runScore()} disabled={!canScore}>
              <Sparkles size={16} aria-hidden="true" /> {busy === 'scoring' ? 'Scoring…' : analysis ? 'Score again' : 'Score my resume'}
            </button>
            {busy === 'scoring' && cancelButton}
          </div>
          {!resume?.text.trim() || !job.text.trim() ? <p className="sp-hint">{!resume ? 'Upload your resume first.' : 'Add the job description first.'}</p> : null}
          {busy === 'scoring' ? <p className="sp-hint" role="status">{progress}</p> : <p className="sp-hint">Uses {providerLabel} ({model}). <button type="button" className="sp-link" onClick={() => setPrefsOpen(true)}>Change</button></p>}
          {stale && busy === '' && <p className="sp-warn">The resume or job description changed since this score. Score again to update it.</p>}
          <ErrorNote error={scoreError} onPrefs={() => setPrefsOpen(true)} />
          {report && (
            <div className="sp-score">
              <div className="sp-score-top">
                <div className={`score-ring ${tone}`} style={ringStyle} role="img" aria-label={`Score ${score} out of 100`}>
                  <div className="ring-center"><strong>{score}</strong><span>out of 100</span></div>
                </div>
                <div>
                  <span className={`score-status ${tone}`}>{score >= target ? 'Strong match' : score >= 60 ? 'Good foundation' : 'Needs work'}</span>
                  <p className="sp-small">Target {target}. {fixResult ? `Was ${fixResult.before} before the rewrite.` : 'This is an estimate; every employer’s ATS works differently.'}</p>
                  {(analysis?.jd.title || analysis?.jd.company) && <p className="sp-small"><b>{analysis?.jd.title}</b>{analysis?.jd.company ? ` · ${analysis.jd.company}` : ''}</p>}
                </div>
              </div>
              <h3 className="sp-sub">Top missing keywords <span>{report.missingKeywords.length}</span></h3>
              {missing.length
                ? <div className="keyword-tags missing-tags">{missing.map((k) => <span key={k.term} title={`+${k.points} points`}>{k.term}</span>)}</div>
                : <p className="sp-small">None. Your resume covers the key terms.</p>}
              {report.topFixes.length > 0 && <>
                <h3 className="sp-sub">Top fixes</h3>
                <ul className="sp-list">{report.topFixes.slice(0, 4).map((f) => <li key={f}>{f}</li>)}</ul>
              </>}
            </div>
          )}
        </section>

        {analysis && (
          <section className="sp-card" aria-labelledby="sp-fix-title" aria-busy={busy === 'fixing'}>
            <h2 id="sp-fix-title" className="sp-title"><span className="sp-step">4</span> Fix resume</h2>
            <p className="sp-hint">An honest rewrite for this role. It never adds skills or results you do not have.</p>
            <div className="sp-row">
              <button type="button" className="sp-primary" onClick={() => void fixResume()} disabled={busy !== ''}>
                <Sparkles size={16} aria-hidden="true" /> {busy === 'fixing' ? 'Rewriting…' : fixResult ? 'Rewrite again' : 'Fix resume'}
              </button>
              {busy === 'fixing' && cancelButton}
            </div>
            {busy === 'fixing' && <p className="sp-hint" role="status">{progress || 'Starting…'}</p>}
            <ErrorNote error={fixError} onPrefs={() => setPrefsOpen(true)} />
            {fixResult && (
              <div className="sp-fixed">
                <p className="sp-delta" aria-label={`Score ${fixResult.before} before, ${fixResult.after} after`}>
                  <span>{fixResult.before}</span><ArrowRight size={16} aria-hidden="true" /><b>{fixResult.after}</b>
                </p>
                {fixResult.changes.length
                  ? <ul className="sp-list">{fixResult.changes.slice(0, 6).map((c, i) => <li key={i}><b>{c.field}:</b> {c.reason}</li>)}</ul>
                  : <p className="sp-small">No changes were made. Your original resume is kept.</p>}
                {fixResult.gaps.length > 0 && <p className="sp-small">Still missing: {fixResult.gaps.slice(0, 6).map((g) => g.term).join(', ')}. Add them only if you really have them, in the full app.</p>}
              </div>
            )}
          </section>
        )}

        {analysis && (
          <section className="sp-card" aria-labelledby="sp-dl-title">
            <h2 id="sp-dl-title" className="sp-title"><span className="sp-step">5</span> Downloads</h2>
            <p className="sp-label">{fixResult ? 'Tailored CV' : 'CV (not rewritten yet)'}</p>
            <div className="sp-buttons">
              <button type="button" className="sp-chip" onClick={() => download('pdf')} aria-label="Download CV as PDF"><ArrowDownToLine size={13} /> PDF</button>
              <button type="button" className="sp-chip" onClick={() => download('tex')} aria-label="Download CV as LaTeX"><ArrowDownToLine size={13} /> LaTeX (.tex)</button>
              <button type="button" className="sp-chip" onClick={() => download('docx')} aria-label="Download CV as DOCX"><ArrowDownToLine size={13} /> DOCX</button>
            </div>
            <button type="button" className="sp-primary ghost" onClick={downloadPack} disabled={busy !== ''}><PackageOpen size={16} aria-hidden="true" /> Download role pack (.zip)</button>
            <ErrorNote error={downloadError} />

            <h3 className="sp-sub">Referral messages <span>drafts only, never sent</span></h3>
            <label className="sp-label">Referrer name (optional)<input className="sp-input" value={job.referrer} onChange={(e) => setJob({ ...job, referrer: e.target.value })} maxLength={80} placeholder="Their first name" /></label>
            <div className="sp-row">
              <button type="button" className="sp-primary" onClick={() => void draftOutreach()} disabled={busy !== ''}><Mail size={16} aria-hidden="true" /> {busy === 'drafting' ? 'Drafting…' : drafts ? 'Draft again' : 'Draft referral messages'}</button>
              {busy === 'drafting' && cancelButton}
            </div>
            <ErrorNote error={outreachError} onPrefs={() => setPrefsOpen(true)} />
            {drafts && (
              <div className="sp-drafts">
                {drafts.source === 'template' && <p className="sp-warn">The AI drafts added facts that are not in your resume, so a plain template is shown instead.</p>}
                <div className="sp-draft-head"><label htmlFor="sp-subject">Email subject and body</label><CopyButton label="email" text={`Subject: ${drafts.referralEmail.subject}\n\n${drafts.referralEmail.body}`} /></div>
                <input id="sp-subject" className="sp-input" value={drafts.referralEmail.subject} onChange={(e) => editDraft({ subject: e.target.value })} aria-label="Email subject" />
                <textarea className="sp-textarea mid" value={drafts.referralEmail.body} onChange={(e) => editDraft({ body: e.target.value })} aria-label="Email body" />
                <div className="sp-draft-head"><label htmlFor="sp-note">LinkedIn note <span className={drafts.linkedinNote.length > 300 ? 'over' : ''}>{drafts.linkedinNote.length} / 300</span></label><CopyButton label="LinkedIn note" text={drafts.linkedinNote} /></div>
                <textarea id="sp-note" className="sp-textarea short" value={drafts.linkedinNote} onChange={(e) => editDraft({ linkedinNote: e.target.value })} />
                <div className="sp-draft-head"><label htmlFor="sp-msg">LinkedIn message</label><CopyButton label="LinkedIn message" text={drafts.linkedinMessage} /></div>
                <textarea id="sp-msg" className="sp-textarea mid" value={drafts.linkedinMessage} onChange={(e) => editDraft({ linkedinMessage: e.target.value })} />
                <div className="sp-buttons">
                  <button type="button" className="sp-chip" onClick={() => downloadOutreach('docx')} aria-label="Download referral drafts as DOCX"><ArrowDownToLine size={13} /> Drafts .docx</button>
                  <button type="button" className="sp-chip" onClick={() => downloadOutreach('pdf')} aria-label="Download referral drafts as PDF"><ArrowDownToLine size={13} /> Drafts .pdf</button>
                </div>
              </div>
            )}
          </section>
        )}

        <section className="sp-card" id="sp-server" aria-labelledby="sp-server-title">
          <h2 id="sp-server-title" className="sp-title"><Server size={15} aria-hidden="true" /> API server</h2>
          <label className="sp-label" htmlFor="sp-api">Server address</label>
          <div className="sp-row">
            <input id="sp-api" className="sp-input" type="url" value={apiDraft} onChange={(e) => setApiDraft(e.target.value)} spellCheck={false} autoComplete="off" />
            <button type="button" className="sp-chip" onClick={() => void saveServer()} disabled={busy !== '' || normalizeApiBase(apiDraft) === apiBase}>Save</button>
          </div>
          {apiBase !== DEFAULT_API && <button type="button" className="sp-link" onClick={() => setApiDraft(DEFAULT_API)}>Use the default server</button>}
          <p className={`sp-small sp-server-${server.state}`} role="status">
            {server.state === 'checking' ? 'Checking the server…' : server.state === 'ok' ? 'Connected. Your provider, model and key settings are kept for this extension on the server.' : server.message}
          </p>
          <ErrorNote error={serverError} />
          <a className="sp-link" href={apiBase} target="_blank" rel="noopener noreferrer">Open full app <ArrowUpRight size={12} aria-hidden="true" /></a>
          <p className="sp-hint">The extension does not save runs to your history. Your resume and job stay in this browser; they are sent to the server only when you score, fix or draft.</p>
        </section>
      </main>

      {prefsOpen && <Preferences
        catalog={catalog ?? { providers: BUILTIN_PROVIDERS, defaultProvider: DEFAULT_PROVIDER, source: 'builtin' }}
        value={{ provider: provider && providers.some((p) => p.id === provider) ? provider : (catalog?.defaultProvider ?? DEFAULT_PROVIDER), model, target }}
        serverStore={serverStore}
        savedKeys={savedKeys}
        localKeys={localKeys}
        privacyNote={(label) => `Your resume is sent to ${apiBase} and ${label} only when you score, fix or draft. The extension saves no runs.`}
        onClose={() => setPrefsOpen(false)}
        onSaved={onPrefsSaved}
        onKeysChanged={(saved, local) => { setSavedKeys(saved); setLocalKeys(local) }}
        notify={(message, isError) => say(message, isError)}
      />}
      <div className={`sp-status${status.error ? ' error' : ''}${status.text ? ' show' : ''}`} role="status" aria-live="polite">{status.text}</div>
    </div>
  )
}

createRoot(document.getElementById('root')!).render(<SidePanel />)
