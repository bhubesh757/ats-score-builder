import React, { useEffect, useMemo, useRef, useState } from 'react'
import {
  ArrowDownToLine, ArrowRight, ArrowUpRight, Check, CheckCircle2, ChevronDown,
  CircleHelp, FileText, History, Trash2, FileUp, Gauge, Info, LockKeyhole, Moon, MoreHorizontal,
  Mail, PackageOpen, RotateCcw, Settings2, ShieldCheck, Sparkles, X,
  Sun,
} from 'lucide-react'
import {
  MODEL_OPTIONS, ApiError, apiGetSettings, apiHistoryAdd, apiHistoryDelete, apiHistoryGet, apiHistoryList,
  apiHistoryUpdate, apiPutSettings, apiTestKey, type HistoryItem,
} from './api/client'
import { fix as runFix, analyze, outreach as runOutreach, rolePack, type AnalysisState } from './pipeline'
import type { Outreach } from './ai/schemas'
import { estimateChances } from './estimate/oa'
import type { FixResult } from './fix/fixer'
import { diffLines, resumeToText } from './lib/resumeText'
import { loadSettings, loadTheme, saveSettings, saveTheme, type Theme } from './lib/storage'
import { ParseError, parseHealth, parseResumeFile } from './parse'
import { CATEGORY_LABELS, type Category } from './score/weights'

const startingResume = `MAYA PATEL\nProduct Designer\nSan Francisco, CA  ·  maya.patel@email.com  ·  linkedin.com/in/mayapatel\n\nSUMMARY\nProduct designer with 5 years of experience creating thoughtful, accessible digital products. I turn complex user needs into clear interfaces and partner with engineering to bring ideas to life.\n\nEXPERIENCE\nSenior Product Designer  ·  Northstar Labs  ·  2022 — Present\n• Led redesign of the onboarding journey, improving activation by 28% across web and mobile.\n• Partnered with 8 engineers and product leads to ship an accessible component library used by 4 teams.\n• Ran 30+ customer interviews and usability sessions to shape the product roadmap.\n\nProduct Designer  ·  Fieldwork  ·  2020 — 2022\n• Designed end-to-end workflows for a B2B analytics platform with 12k monthly active users.\n• Reduced support requests by 18% through research-led improvements to information architecture.\n\nSKILLS\nFigma · Prototyping · User research · Design systems · Accessibility · Interaction design · FigJam · HTML/CSS\n\nEDUCATION\nBFA, Interaction Design  ·  California College of the Arts  ·  2016 — 2020`

const startingJD = `We're looking for a Senior Product Designer to help make complex tools feel simple. You'll own product experiences from early discovery through launch, working closely with product and engineering partners.\n\nWhat you'll do\n• Lead end-to-end design for core product workflows\n• Plan and conduct user research, then turn insights into clear product direction\n• Build and evolve a scalable design system\n• Partner with engineering to ship polished, accessible experiences\n• Use data and experimentation to improve activation and retention\n\nWhat we're looking for\n• 5+ years of product design experience\n• Strong Figma skills and a portfolio showing shipped work\n• Experience with design systems and accessibility (WCAG)\n• Proficiency with prototyping and usability testing\n• Familiarity with B2B SaaS and data-rich products\n• Bonus: experience with SQL or analytics tools`

const CATEGORY_ORDER: Category[] = ['keywords', 'requirements', 'experience', 'parse', 'impact', 'readability']
const CATEGORY_MAX: Record<Category, number> = { keywords: 40, requirements: 20, experience: 15, parse: 10, impact: 10, readability: 5 }

function errorMessage(e: unknown): string {
  if (e instanceof ApiError || e instanceof ParseError) return e.message
  return 'Something went wrong. Please try again.'
}

function escapeRe(s: string) { return s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&') }

function App() {
  const [resumeText, setResumeText] = useState(startingResume)
  const [jdText, setJdText] = useState(startingJD)
  const [resumeName, setResumeName] = useState('Sample_Resume.txt')
  const [analysis, setAnalysis] = useState<AnalysisState | null>(null)
  const [fixResult, setFixResult] = useState<FixResult | null>(null)
  const [busy, setBusy] = useState<'' | 'parsing' | 'scoring' | 'fixing' | 'drafting'>('')
  const [progress, setProgress] = useState('')
  const [activeTab, setActiveTab] = useState('Diff')
  const [checkedGaps, setCheckedGaps] = useState<string[]>([])
  const [settingsOpen, setSettingsOpen] = useState(false)
  const [menuOpen, setMenuOpen] = useState(false)
  const [initial] = useState(loadSettings)
  const [target, setTarget] = useState(initial.target)
  const [model, setModel] = useState(initial.model)
  const [apiKey, setApiKey] = useState(initial.apiKey ?? '')
  const [serverStore, setServerStore] = useState<boolean | null>(null)
  const [savedKey, setSavedKey] = useState<{ hasKey: boolean; keyHint: string | null }>({ hasKey: false, keyHint: null })
  const [historyOpen, setHistoryOpen] = useState(false)
  const [historyItems, setHistoryItems] = useState<HistoryItem[]>([])
  const [historyId, setHistoryId] = useState<string | null>(null)
  const [keyTest, setKeyTest] = useState<{ state: '' | 'testing' | 'pass' | 'fail'; message: string }>({ state: '', message: '' })
  const [company, setCompany] = useState('')
  const [referrer, setReferrer] = useState('')
  const [jobUrl, setJobUrl] = useState('')
  const [drafts, setDrafts] = useState<Outreach | null>(null)
  const [toast, setToast] = useState('')
  const [toastError, setToastError] = useState(false)
  const [theme, setTheme] = useState<Theme>(loadTheme)
  const fileInput = useRef<HTMLInputElement>(null)
  const toastTimer = useRef<number | undefined>(undefined)

  const scored = !!analysis
  const fixed = !!fixResult
  const report = fixResult ? fixResult.report : analysis?.report
  const finalScore = report?.total ?? 0
  const scoreTone = finalScore >= 80 ? 'good' : finalScore >= 60 ? 'warm' : 'low'
  const health = useMemo(() => (resumeText.trim() ? parseHealth(resumeText) : null), [resumeText])
  const extractedSkills = useMemo(() => analysis?.resume.skills.flatMap((g) => g.items) ?? [], [analysis])
  const tickable = useMemo(() => fixResult?.gaps.filter((g) => g.kind === 'keyword' && g.canTick) ?? [], [fixResult])
  const otherGaps = useMemo(() => fixResult?.gaps.filter((g) => !(g.kind === 'keyword' && g.canTick)) ?? [], [fixResult])
  const diff = useMemo(
    () => (analysis && fixResult ? diffLines(resumeToText(analysis.resume), resumeToText(fixResult.resume)).filter((l) => l.kind !== 'same') : []),
    [analysis, fixResult],
  )
  const previewParts = useMemo(() => {
    if (!fixResult) return []
    const text = resumeToText(fixResult.resume)
    const kws = fixResult.report.matchedKeywords
    if (!kws.length) return [{ t: text, hit: false }]
    const re = new RegExp(`(${kws.map(escapeRe).join('|')})`, 'gi')
    return text.split(re).map((t, i) => ({ t, hit: i % 2 === 1 }))
  }, [fixResult])
  const estimate = useMemo(() => (analysis && report ? estimateChances(report, analysis.jd) : null), [analysis, report])
  const ringStyle = { '--progress': `${finalScore * 3.6}deg` } as React.CSSProperties
  const jdReqs = (analysis?.jd.mustHave ?? []).filter((m) => m.length <= 40).slice(0, 8)
  const currentSettings = () => ({ model, target, apiKey })

  useEffect(() => {
    let live = true
    apiGetSettings()
      .then((st) => {
        if (!live) return
        setServerStore(true)
        if (st.model) setModel(st.model)
        if (st.target) setTarget(st.target)
        setSavedKey({ hasKey: st.hasKey, keyHint: st.keyHint })
      })
      .catch(() => { if (live) setServerStore(false) })
    return () => { live = false }
  }, [])

  /** Saves (or updates) this run in the workspace history on the server. Never blocks the UI. */
  async function persistRun(a: AnalysisState, f: FixResult | null, d: Outreach | null, id: string | null, fresh = false): Promise<string | null> {
    if (!serverStore) return id
    const item = {
      company: ((fresh ? '' : company.trim()) || a.jd.company || '').slice(0, 200),
      roleTitle: (a.jd.title || '').slice(0, 200),
      scoreBefore: a.report.total,
      scoreAfter: f ? f.report.total : null,
      data: (fresh
        ? { v: 1, resumeName, analysis: a, fixResult: f, drafts: d, company: a.jd.company ?? '', referrer: '', jobUrl: '' }
        : { v: 1, resumeName, analysis: a, fixResult: f, drafts: d, company, referrer, jobUrl }) as Record<string, unknown>,
    }
    try {
      if (id) { await apiHistoryUpdate(id, item); return id }
      const saved = await apiHistoryAdd(item)
      setHistoryId(saved.id)
      return saved.id
    } catch {
      notify('Could not save this run to your history.', true)
      return id
    }
  }

  async function openHistoryList() {
    setHistoryOpen(true)
    try { setHistoryItems(await apiHistoryList()) } catch (e) { notify(errorMessage(e), true) }
  }

  async function openHistoryItem(id: string) {
    try {
      const row = await apiHistoryGet(id)
      const d = row.data as { resumeName?: string; analysis: AnalysisState; fixResult: FixResult | null; drafts: Outreach | null; company?: string; referrer?: string; jobUrl?: string }
      setAnalysis(d.analysis)
      setFixResult(d.fixResult)
      setDrafts(d.drafts)
      setResumeText(d.analysis.resumeText)
      setJdText(d.analysis.jdText)
      setResumeName(d.resumeName || 'Resume')
      setCompany(d.company ?? '')
      setReferrer(d.referrer ?? '')
      setJobUrl(d.jobUrl ?? '')
      setCheckedGaps([])
      setHistoryId(row.id)
      setHistoryOpen(false)
      notify('Opened from your history.')
    } catch (e) {
      notify(errorMessage(e), true)
    }
  }

  async function deleteHistoryItem(id: string) {
    try {
      await apiHistoryDelete(id)
      setHistoryItems((items) => items.filter((i) => i.id !== id))
      if (historyId === id) setHistoryId(null)
    } catch (e) {
      notify(errorMessage(e), true)
    }
  }

  function notify(message: string, isError = false) {
    setToast(message)
    setToastError(isError)
    window.clearTimeout(toastTimer.current)
    toastTimer.current = window.setTimeout(() => setToast(''), isError ? 7000 : 3000)
  }

  function resetResults() {
    setAnalysis(null)
    setFixResult(null)
    setCheckedGaps([])
    setDrafts(null)
  }

  async function runScore() {
    if (!resumeText.trim() || !jdText.trim()) {
      notify('Add a resume and job description to get a match score.')
      return
    }
    setBusy('scoring')
    setProgress('Reading your resume and the role...')
    try {
      const state = await analyze(resumeText, jdText, currentSettings())
      setAnalysis(state)
      setFixResult(null)
      setCheckedGaps([])
      setDrafts(null)
      setCompany(state.jd.company ?? '')
      setHistoryId(null)
      void persistRun(state, null, null, null, true)
      notify('Your match report is ready.')
    } catch (e) {
      notify(errorMessage(e), true)
    } finally {
      setBusy('')
    }
  }

  async function fixResume(ticked: string[] = []) {
    if (!analysis) return
    setBusy('fixing')
    try {
      const result = await runFix(analysis, ticked, currentSettings(), setProgress)
      setFixResult(result)
      setDrafts(null)
      setActiveTab('Diff')
      void persistRun(analysis, result, null, historyId)
      if (result.error) notify(result.error, true)
      else notify(`Score ${result.before} \u2192 ${result.after}. Your honest rewrite is ready to review.`)
    } catch (e) {
      notify(errorMessage(e), true)
    } finally {
      setBusy('')
    }
  }

  async function handleUpload(file?: File) {
    if (!file) return
    setBusy('parsing')
    try {
      const text = await parseResumeFile(file)
      setResumeText(text)
      setResumeName(file.name)
      resetResults()
      notify('Resume text loaded.')
    } catch (e) {
      notify(errorMessage(e), true)
    } finally {
      setBusy('')
      if (fileInput.current) fileInput.current.value = ''
    }
  }

  async function testKey() {
    setKeyTest({ state: 'testing', message: 'Testing the key with one small request…' })
    try {
      const r = await apiTestKey({ model, apiKey })
      const who = r.keySource === 'user' ? 'Your key' : r.keySource === 'saved' ? 'Your saved key' : 'The server key'
      setKeyTest({ state: 'pass', message: `Pass. ${who} works with ${r.model} (${r.latencyMs} ms).` })
    } catch (e) {
      setKeyTest({ state: 'fail', message: `Fail. ${errorMessage(e)}` })
    }
  }

  async function save() {
    if (serverStore) {
      try {
        const st = await apiPutSettings({ model, target, apiKey: apiKey.trim() ? apiKey.trim() : undefined })
        setSavedKey({ hasKey: st.hasKey, keyHint: st.keyHint })
        saveSettings({ model, target, apiKey: '' }) // the key now lives on the server, encrypted; not in this browser
        setApiKey('')
        setSettingsOpen(false)
        notify(st.hasKey ? 'Settings saved. Your key is stored encrypted on the server.' : 'Settings saved.')
      } catch (e) {
        notify(errorMessage(e), true)
      }
      return
    }
    saveSettings({ model, target, apiKey })
    setSettingsOpen(false)
    notify('Settings saved in this browser.')
  }

  async function removeSavedKey() {
    try {
      const st = await apiPutSettings({ apiKey: '' })
      setSavedKey({ hasKey: st.hasKey, keyHint: st.keyHint })
      setKeyTest({ state: '', message: '' })
      notify('Saved key removed from the server.')
    } catch (e) {
      notify(errorMessage(e), true)
    }
  }

  function toggleTheme() {
    const next: Theme = theme === 'light' ? 'dark' : 'light'
    setTheme(next)
    saveTheme(next)
  }

  function downloadResume() {
    const output = fixResult ? resumeToText(fixResult.resume) : resumeText
    const blob = new Blob([output], { type: 'text/plain;charset=utf-8' })
    const url = URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = url
    const base = resumeName.replace(/\.[^.]+$/, '') || 'Resume'
    link.download = fixResult ? `${base}_Optimized.txt` : `${base}.txt`
    link.click()
    URL.revokeObjectURL(url)
    setMenuOpen(false)
  }

  async function draftOutreach() {
    if (!analysis) return
    setBusy('drafting')
    try {
      const o = await runOutreach(analysis, fixResult, { company: company.trim() || undefined, referrerName: referrer.trim() || undefined, jobUrl: jobUrl.trim() || undefined }, currentSettings())
      setDrafts(o)
      void persistRun(analysis, fixResult, o, historyId)
      notify(o.source === 'ai' ? 'Drafts are ready. Edit them before you send them yourself.' : 'The AI drafts did not pass the honesty check, so a plain template was used.')
    } catch (e) {
      notify(errorMessage(e), true)
    } finally {
      setBusy('')
    }
  }

  function editDraft(patch: Partial<Omit<Outreach, 'referralEmail'>> & { subject?: string; body?: string }) {
    setDrafts((d) => {
      if (!d) return d
      const { subject, body, ...rest } = patch
      return { ...d, ...rest, referralEmail: { subject: subject ?? d.referralEmail.subject, body: body ?? d.referralEmail.body } }
    })
  }

  function downloadPack() {
    if (!analysis) return
    const pack = rolePack(analysis, fixResult, drafts, { company: company.trim() || undefined, jobUrl: jobUrl.trim() || undefined })
    const url = URL.createObjectURL(new Blob([pack.bytes as BlobPart], { type: 'application/zip' }))
    const link = document.createElement('a')
    link.href = url
    link.download = pack.fileName
    link.click()
    URL.revokeObjectURL(url)
    setMenuOpen(false)
    notify(drafts ? `Saved ${pack.fileName}.` : `Saved ${pack.fileName}. Draft the messages first to include them.`)
  }

  function reFix() {
    void fixResume(checkedGaps)
  }

  const needsFix = scored && !fixed && finalScore < target
  const privacyNote = serverStore
    ? 'Your resume is sent to our server and Google Gemini (through OpenRouter) to analyse it. Each run is saved to your private workspace history so you can reopen it; delete it any time from History.'
    : 'Your resume is sent to our server and Google Gemini (through OpenRouter when you add a key) to analyse it. Nothing is stored.'

  return (
    <div className="app-shell" data-theme={theme}>
      <aside className="rail">
        <div className="brand-mark"><span className="brand-leaf">k</span></div>
        <div className="rail-tools">
          <button className="rail-button active" aria-label="Resume match"><Gauge size={19} /></button>
          <button className="rail-button" aria-label="Resume files" onClick={() => notify('Your resume library is coming soon.')}><FileText size={19} /></button>
          <button className="rail-button" aria-label="Help" onClick={() => notify('This score is an estimate, not a hiring guarantee.')}><CircleHelp size={19} /></button>
        </div>
        <button className="rail-button" aria-label="History" title="History" onClick={openHistoryList}><History size={19} /></button>
        <button className="rail-button rail-bottom" aria-label="Settings" onClick={() => setSettingsOpen(true)}><Settings2 size={19} /></button>
      </aside>

      <main className="workspace">
        <header className="topbar">
          <a className="wordmark" href="#top"><span className="brand-leaf small">k</span> kindred</a>
          <div className="topbar-right">
            <span className="workspace-label"><span className="online-dot" /> Personal workspace</span>
            <button className="theme-toggle" type="button" onClick={toggleTheme} aria-pressed={theme === 'dark'} aria-label={`Switch to ${theme === 'light' ? 'dark' : 'light'} mode`} title={`Switch to ${theme === 'light' ? 'dark' : 'light'} mode`}>
              {theme === 'light' ? <Moon size={15} /> : <Sun size={15} />}<span>{theme === 'light' ? 'Dark mode' : 'Light mode'}</span>
            </button>
            <button className="avatar" aria-label="Open settings" onClick={() => setSettingsOpen(true)}>M</button>
          </div>
        </header>

        <section className="intro" id="top">
          <div>
            <div className="eyebrow"><span className="eyebrow-line" /> RESUME MATCH</div>
            <h1>A clearer path to <span>your next role.</span></h1>
            <p>See how your experience lines up, then make every word count.</p>
          </div>
          <div className="hero-graphic" aria-hidden="true">
            <div className="graphic-orbit orbit-one"><i /></div>
            <div className="graphic-orbit orbit-two"><i /></div>
            <div className="graphic-center"><span>✦</span></div>
            <div className="graphic-spark spark-one">✦</div><div className="graphic-spark spark-two">·</div>
            <div className="graphic-caption">GOOD FITS, FOUND</div>
          </div>
          <button className="settings-trigger" onClick={() => setSettingsOpen(true)}><Settings2 size={16} /> Preferences</button>
        </section>

        <div className="demo-strip"><Sparkles size={15} /><span><b>Sample loaded</b> · Explore the sample profile, or add your own resume and job description.</span><button onClick={() => { setResumeText(startingResume); setJdText(startingJD); setResumeName('Sample_Resume.txt'); resetResults() }}>Reset sample <RotateCcw size={13} /></button></div>

        <section className="panels">
          <article className="panel resume-panel">
            <div className="panel-head">
              <div className="panel-step">01</div>
              <div><h2>Your resume</h2><p>Start with your most recent version</p></div>
              <button className="icon-button head-help" aria-label="Resume tips" onClick={() => notify('A clear, text-based resume gives the most useful results.')}><Info size={16} /></button>
            </div>

            <button className="upload-card" onClick={() => fileInput.current?.click()}>
              <span className="upload-icon"><FileUp size={19} /></span>
              <span className="upload-copy"><b>Replace resume</b><small>{busy === 'parsing' ? 'Reading file…' : 'PDF, DOCX or TXT · up to 10 MB'}</small></span>
              <ArrowUpRight className="upload-arrow" size={17} />
            </button>
            <input ref={fileInput} className="hidden" type="file" accept=".pdf,.docx,.txt" onChange={(event) => void handleUpload(event.target.files?.[0])} />

            <div className="file-row">
              <div className="file-icon"><FileText size={17} /></div>
              <div className="file-info"><b>{resumeName}</b><small>{health ? `About ${health.pages} page${health.pages > 1 ? 's' : ''} · ${health.wordCount} words` : 'Nothing added yet'}</small></div>
              <button className="icon-button" onClick={() => { setResumeText(''); setResumeName('No resume added'); resetResults() }} aria-label="Remove resume"><X size={15} /></button>
            </div>

            <div className="divider" />
            <div className="section-label-row"><span className="section-label">PARSE HEALTH</span><span className="health-score"><CheckCircle2 size={14} /> {!health ? 'No text' : health.percent >= 80 ? 'Good' : health.percent >= 60 ? 'Fair' : 'Needs work'}</span></div>
            <div className="health-card">
              <div className="health-top"><b>{!health ? 'Add a resume' : health.percent >= 80 ? 'Easy to read' : 'Some issues found'}</b><span>{health ? `${health.percent} / 100` : '–'}</span></div>
              <div className="mini-progress"><i style={{ width: `${health?.percent ?? 0}%` }} /></div>
              <div className="health-tags">{health?.passed.slice(0, 3).map((p) => <span key={p}><Check size={12} /> {p}</span>)}{health?.issues.slice(0, 2).map((p) => <span key={p}><Info size={12} /> {p}</span>)}</div>
            </div>

            <div className="skills-block">
              <div className="section-label-row"><span className="section-label">SKILLS FOUND</span><span className="muted-count">{extractedSkills.length} skills</span></div>
              <div className="skill-pills">{(extractedSkills.length ? extractedSkills : ['Score your resume to list its skills']).map((skill) => <span key={skill}>{skill}</span>)}</div>
            </div>
            <div className="panel-foot"><ShieldCheck size={15} /> {serverStore ? "Saved to your private history" : "Nothing is stored"}</div>
          </article>

          <article className="panel jd-panel">
            <div className="panel-head">
              <div className="panel-step">02</div>
              <div><h2>Job description</h2><p>What role are you aiming for?</p></div>
              <button className="icon-button head-help" aria-label="Job description help" onClick={() => notify('Paste the full job description for a more useful comparison.')}><Info size={16} /></button>
            </div>
            <div className="role-card">
              <div className="company-avatar">{(analysis?.jd.company || analysis?.jd.title || 'J').charAt(0).toUpperCase()}</div>
              <div className="role-meta"><b>{analysis?.jd.title || 'Role detected when you score'}</b><span>{analysis?.jd.company || analysis?.jd.seniority || 'Paste the job description below'}</span></div>
              <span className="role-pill">{analysis?.jd.seniority ? analysis.jd.seniority.toUpperCase().slice(0, 12) : 'ROLE'}</span>
            </div>
            <label className="field-label" htmlFor="job-description">JOB DESCRIPTION <span>Required</span></label>
            <textarea id="job-description" className="jd-input" value={jdText} onChange={(event) => setJdText(event.target.value)} placeholder="Paste the job description here…" />
            <div className="jd-footer"><span>{jdText.trim().split(/\s+/).filter(Boolean).length} words</span><button className="text-button" onClick={() => setJdText('')}>Clear text</button></div>
            <div className="keyword-preview">
              <div className="section-label-row"><span className="section-label">KEY REQUIREMENTS</span><span className="muted-count">{analysis ? `${jdReqs.length + (analysis.jd.yearsRequired ? 1 : 0)} identified` : 'after scoring'}</span></div>
              <div className="requirement-pills">{analysis?.jd.yearsRequired ? <span>{analysis.jd.yearsRequired}+ years</span> : null}{jdReqs.map((r) => <span key={r}>{r}</span>)}</div>
            </div>
            <button className="score-button" onClick={() => void runScore()} disabled={busy !== ''}><Sparkles size={16} /> {busy === 'scoring' ? 'Analysing…' : scored ? 'Update match score' : 'Score my resume'} <ArrowRight size={16} /></button>
            <p className="privacy-copy"><LockKeyhole size={13} /> {privacyNote}</p>
          </article>

          <article className="panel result-panel">
            <div className="result-heading">
              <div className="panel-step">03</div>
              <div className="result-title"><h2>Your match report</h2><p>{fixResult ? `Updated after your honest rewrite (was ${fixResult.before})` : busy === 'scoring' ? (progress || 'Analysing…') : 'A guide to help you focus your next edits'}</p></div>
              <button className="more-button" onClick={() => setMenuOpen(!menuOpen)} aria-label="More report actions"><MoreHorizontal size={19} /></button>
              {menuOpen && <div className="action-menu"><button onClick={downloadResume}><ArrowDownToLine size={15} /> Download resume text</button>{scored && <button onClick={downloadPack}><PackageOpen size={15} /> Download role pack (.zip)</button>}<button onClick={() => window.print()}><FileText size={15} /> Print report</button></div>}
            </div>
            <div className="score-overview">
              <div className={`score-ring ${scoreTone}`} style={ringStyle}><div className="ring-center"><strong>{report ? finalScore : '–'}</strong><span>out of 100</span></div></div>
              <div className="score-summary"><span className={`score-status ${scoreTone}`}>{!report ? 'Not scored yet' : finalScore >= target ? 'Strong match' : finalScore >= 60 ? 'Good foundation' : 'Needs work'}</span><h3>{!report ? 'Ready when you are.' : finalScore >= target ? 'You’re on track.' : 'A few gaps to close.'}</h3><p>{!report ? 'Add your resume and the job description, then score.' : finalScore >= target ? 'Your experience aligns well with this role.' : 'Your experience is relevant. Sharpen a few details to stand out.'}</p><button className="target-edit" onClick={() => setSettingsOpen(true)}>Target score <b>{target}</b> <ChevronDown size={13} /></button></div>
            </div>
            <div className="score-disclaimer"><Info size={14} /><span>This is an estimate. Every employer’s ATS works differently.</span></div>

            <div className="breakdown-head"><span className="section-label">SCORE BREAKDOWN</span><button className="text-button" onClick={() => notify('Each category is an estimate based on the resume and role description.')}>How it works <ArrowUpRight size={12} /></button></div>
            <div className="breakdown-list">{CATEGORY_ORDER.map((cat) => {
              const c = report?.breakdown[cat]
              const sc = Math.round(c?.score ?? 0)
              const max = c?.max ?? CATEGORY_MAX[cat]
              return <div className="breakdown-row" key={cat} title={c?.notes.join(' ')}><div className="breakdown-label"><span>{CATEGORY_LABELS[cat]}</span><b>{sc}<i> / {max}</i></b></div><div className="breakdown-track"><i style={{ width: `${sc / max * 100}%` }} className={cat === 'keywords' ? 'accent' : ''} /></div></div>
            })}</div>

            <div className="keyword-lists">
              <div className="keyword-column"><div className="keyword-title positive"><span><Check size={12} /></span> MATCHED <b>{report?.matchedKeywords.length ?? 0}</b></div><div className="keyword-tags">{report?.matchedKeywords.map((word) => <span key={word}>{word}</span>)}</div></div>
              <div className="keyword-column"><div className="keyword-title negative"><span>＋</span> STILL MISSING <b>{report?.missingKeywords.length ?? 0}</b></div><div className="keyword-tags missing-tags">{report?.missingKeywords.map((word) => <span key={word.term} title={`+${word.points} points`}>{word.term}</span>)}</div></div>
            </div>
            {report && !fixed && report.topFixes.length > 0 && <div className="gaps-content"><p><b>Top fixes</b></p>{report.topFixes.map((f) => <p key={f}>{f}</p>)}</div>}
            {scored && (needsFix || fixed || busy === 'fixing') && <div className="fix-card">
              <span className="fix-spark"><Sparkles size={17} /></span>
              <div className="fix-copy"><b>{busy === 'fixing' ? 'Rewriting honestly…' : fixed ? 'Your resume is ready to review' : 'Make your experience work harder'}</b><span>{busy === 'fixing' ? progress : fixed ? `Score ${fixResult?.before} → ${fixResult?.after}. See the changes and what still needs your input.` : 'Get a tailored rewrite without adding anything you haven’t done.'}</span></div>
              <button className="fix-button" disabled={busy !== ''} onClick={fixed ? () => { setActiveTab('Gaps'); document.getElementById('fix-review')?.scrollIntoView({ behavior: 'smooth', block: 'center' }) } : () => void fixResume()}>{fixed ? 'Review' : 'Fix resume'} <ArrowRight size={14} /></button>
            </div>}
            {fixResult && <div className="review-area" id="fix-review"><div className="review-tabs">{['Diff', 'Preview', 'Gaps'].map((tab) => <button key={tab} onClick={() => setActiveTab(tab)} className={activeTab === tab ? 'selected' : ''}>{tab}{tab === 'Gaps' && <small>{tickable.length + otherGaps.length}</small>}</button>)}</div>
              {activeTab === 'Diff' && <div className="diff-content"><div className="diff-note"><Sparkles size={14} /> {fixResult.error ? fixResult.error : diff.length ? `Score ${fixResult.before} → ${fixResult.after} after ${fixResult.iterations.length} pass${fixResult.iterations.length === 1 ? '' : 'es'}` : 'No changes were made to your resume.'}</div>{diff.map((line, i) => <div key={i} className={`diff-line ${line.kind}`}>{line.text}</div>)}{fixResult.changes.map((c, i) => <div className="diff-note" key={`c${i}`}><Info size={14} /> {c.field}: {c.reason}</div>)}<button className="download-link" onClick={downloadResume}><ArrowDownToLine size={14} /> Download revised resume <ChevronDown size={13} /></button></div>}
              {activeTab === 'Preview' && <div className="preview-content"><p style={{ whiteSpace: 'pre-wrap' }}>{previewParts.map((p, i) => p.hit ? <mark key={i}>{p.t}</mark> : <React.Fragment key={i}>{p.t}</React.Fragment>)}</p><button className="download-link" onClick={downloadResume}><ArrowDownToLine size={14} /> Download revised resume</button></div>}
              {activeTab === 'Gaps' && <div className="gaps-content"><p>Only confirm skills you genuinely have. They’ll be included if you re-fix.</p>{tickable.map((item) => <label className="gap-item" key={item.term}><input type="checkbox" checked={checkedGaps.includes(item.term)} onChange={() => setCheckedGaps((prev) => prev.includes(item.term) ? prev.filter((x) => x !== item.term) : [...prev, item.term])} /><span><b>{item.term}</b><small>I really have this. {item.reason}</small></span><em>+{item.points}</em></label>)}{otherGaps.map((item) => <div className="gap-item" key={`${item.kind}-${item.term}`}><span><b>{item.term}</b><small>{item.reason}</small></span>{item.points ? <em>+{item.points}</em> : null}</div>)}{!tickable.length && !otherGaps.length && <p>No gaps left. Nice work.</p>}<button className="refix-button" onClick={reFix} disabled={!checkedGaps.length || busy !== ''}>{busy === 'fixing' ? 'Re-fixing…' : 'Re-fix with confirmed skills'} <ArrowRight size={14} /></button></div>}
            </div>}
            {analysis && estimate && <div className="role-pack" id="role-pack">
              <div className="breakdown-head"><span className="section-label">SHORTLIST AND OA CHANCE</span><span className="muted-count">estimate</span></div>
              <div className="chance-grid">
                <div className="chance-cell"><span>Shortlisted</span><b>{estimate.shortlist.low}–{estimate.shortlist.high}%</b><small>{estimate.shortlist.band} · {estimate.withReferral.shortlist.low}–{estimate.withReferral.shortlist.high}% with a referral</small></div>
                <div className="chance-cell"><span>Online assessment</span><b>{estimate.oa.low}–{estimate.oa.high}%</b><small>{estimate.oa.band} · {estimate.withReferral.oa.low}–{estimate.withReferral.oa.high}% with a referral</small></div>
              </div>
              <div className="chance-reasons">{estimate.helps.map((h) => <p key={h} className="helps"><Check size={11} /> {h}</p>)}{estimate.hurts.map((h) => <p key={h} className="hurts"><Info size={11} /> {h}</p>)}</div>
              <div className="score-disclaimer"><Info size={14} /><span>{estimate.label}</span></div>

              <div className="breakdown-head"><span className="section-label">REFERRAL EMAIL AND LINKEDIN</span><span className="muted-count">drafts only, never sent</span></div>
              <div className="outreach-fields">
                <label className="modal-label">COMPANY<input value={company} onChange={(e) => setCompany(e.target.value)} placeholder="Company name" maxLength={120} /></label>
                <label className="modal-label">REFERRER<input value={referrer} onChange={(e) => setReferrer(e.target.value)} placeholder="Their name (optional)" maxLength={80} /></label>
                <label className="modal-label wide">JOB LINK<input value={jobUrl} onChange={(e) => setJobUrl(e.target.value)} placeholder="https://… (optional)" maxLength={500} /></label>
              </div>
              <button className="refix-button" onClick={() => void draftOutreach()} disabled={busy !== ''}><Mail size={13} /> {busy === 'drafting' ? 'Drafting…' : drafts ? 'Draft again' : 'Draft referral messages'}</button>
              {drafts && <div className="drafts">
                {drafts.source === 'template' && <p className="draft-note">The AI drafts added facts that are not in your resume, so a plain template is shown instead.</p>}
                <label className="field-label">EMAIL SUBJECT</label>
                <input className="draft-subject" value={drafts.referralEmail.subject} onChange={(e) => editDraft({ subject: e.target.value })} />
                <label className="field-label">REFERRAL EMAIL</label>
                <textarea className="jd-input draft-box" value={drafts.referralEmail.body} onChange={(e) => editDraft({ body: e.target.value })} />
                <label className="field-label">LINKEDIN CONNECTION NOTE <span className={drafts.linkedinNote.length > 300 ? 'over' : ''}>{drafts.linkedinNote.length} / 300</span></label>
                <textarea className="jd-input draft-box short" value={drafts.linkedinNote} onChange={(e) => editDraft({ linkedinNote: e.target.value })} />
                <label className="field-label">LINKEDIN MESSAGE</label>
                <textarea className="jd-input draft-box" value={drafts.linkedinMessage} onChange={(e) => editDraft({ linkedinMessage: e.target.value })} />
              </div>}
              <button className="score-button" onClick={downloadPack} disabled={busy !== ''}><PackageOpen size={16} /> Download role pack (.zip) <ArrowRight size={16} /></button>
            </div>}
          </article>
        </section>
        <footer className="page-footer"><span>Made for honest, human job searches.</span><span>Kindred <i>·</i> Your work, in your words.</span></footer>
      </main>

      {historyOpen && <div className="modal-backdrop" onClick={(event) => event.target === event.currentTarget && setHistoryOpen(false)}><section className="settings-modal history-modal" role="dialog" aria-modal="true" aria-labelledby="history-title"><div className="modal-head"><div><div className="eyebrow"><span className="eyebrow-line" /> HISTORY</div><h2 id="history-title">Your role packs.</h2><p>{serverStore ? 'Runs saved in this workspace, newest first.' : 'History needs the server database, which is not available.'}</p></div><button className="icon-button" onClick={() => setHistoryOpen(false)} aria-label="Close history"><X size={18} /></button></div>{serverStore && (historyItems.length ? <ul className="history-list">{historyItems.map((h) => <li key={h.id} className={h.id === historyId ? 'current' : ''}><button className="history-open" onClick={() => openHistoryItem(h.id)}><b>{h.roleTitle || 'Untitled role'}{h.company ? ` · ${h.company}` : ''}</b><small>{new Date(h.createdAt).toLocaleString()} · score {h.scoreBefore ?? '–'}{h.scoreAfter != null ? ` → ${h.scoreAfter}` : ''}</small></button><button className="icon-button" aria-label={`Delete ${h.roleTitle}`} onClick={() => deleteHistoryItem(h.id)}><Trash2 size={15} /></button></li>)}</ul> : <p className="modal-hint">Nothing saved yet. Score a resume and it appears here.</p>)}</section></div>}
      {settingsOpen && <div className="modal-backdrop" onClick={(event) => event.target === event.currentTarget && setSettingsOpen(false)}><section className="settings-modal" role="dialog" aria-modal="true" aria-labelledby="settings-title"><div className="modal-head"><div><div className="eyebrow"><span className="eyebrow-line" /> PREFERENCES</div><h2 id="settings-title">Make it yours.</h2><p>Adjust how your match report works.</p></div><button className="icon-button" onClick={() => setSettingsOpen(false)} aria-label="Close settings"><X size={18} /></button></div><label className="modal-label">MODEL<select value={model} onChange={(event) => setModel(event.target.value)}>{(MODEL_OPTIONS.includes(model as never) ? MODEL_OPTIONS : [model, ...MODEL_OPTIONS]).map((m) => <option key={m}>{m}</option>)}</select></label><label className="modal-label">OPENROUTER API KEY <span>{savedKey.hasKey ? `saved on the server (${savedKey.keyHint ?? '…'}); paste a new one to replace it` : 'optional when the server has its own key'}</span><input type="password" autoComplete="off" spellCheck={false} placeholder={savedKey.hasKey ? `Saved ${savedKey.keyHint ?? ''}` : 'sk-or-v1-…'} value={apiKey} onChange={(event) => { setApiKey(event.target.value); setKeyTest({ state: '', message: '' }) }} /></label><div className="key-test-row"><button type="button" className="cancel-button" onClick={testKey} disabled={keyTest.state === 'testing'}>{keyTest.state === 'testing' ? 'Testing…' : 'Test key'}</button>{savedKey.hasKey && <button type="button" className="text-button" onClick={removeSavedKey}>Remove saved key</button>}{keyTest.message && <span className={`key-test ${keyTest.state}`} role="status">{keyTest.message}</span>}</div><p className="modal-hint">{serverStore ? 'On save, your key is stored encrypted on the server for this workspace and used for your requests. It is never shown again.' : "Your key stays in this browser and is sent only to this app's server, which uses it for your request and does not store it."}</p><label className="modal-label">TARGET SCORE <div className="target-control"><input type="range" min="50" max="95" step="5" value={target} onChange={(event) => setTarget(Number(event.target.value))} /><b>{target}</b></div></label><div className="modal-privacy"><ShieldCheck size={16} /><span><b>Your resume stays yours.</b> {privacyNote}</span></div><div className="modal-actions"><button className="cancel-button" onClick={() => setSettingsOpen(false)}>Cancel</button><button className="save-button" onClick={save}>Save preferences <ArrowRight size={15} /></button></div></section></div>}
      {toast && <div className="toast" role="status" style={toastError ? { background: '#7a2e2e', color: '#fff' } : undefined}><CheckCircle2 size={16} />{toast}</div>}
    </div>
  )
}

export default App
