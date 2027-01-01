import { ExternalLink, Globe, Loader2, Plus, RefreshCw, Trash2, TriangleAlert } from 'lucide-react'
import { useEffect, useState } from 'react'
import type { JobRadarClient } from './api'
import type { ScanWebsiteResult, SearchAllResult, WatchlistSite } from './types'

const PRESETS = [
  'https://boards.greenhouse.io/razorpay',
  'https://jobs.lever.co/swiggy',
  'https://jobs.ashbyhq.com/openai',
]

export function ScanWebsiteModal({
  client, notify, onClose, onIngested, initialTitle = '',
}: {
  client: JobRadarClient
  notify: (msg: string, isError?: boolean) => void
  onClose: () => void
  onIngested: (bucket?: string) => void
  initialTitle?: string
}) {
  const [tab, setTab] = useState<'scan' | 'all' | 'watchlist'>(initialTitle ? 'all' : 'scan')
  const [url, setUrl] = useState('')
  const [label, setLabel] = useState('')
  const [saveWatch, setSaveWatch] = useState(true)
  const [scanning, setScanning] = useState(false)
  const [scanResult, setScanResult] = useState<ScanWebsiteResult | null>(null)

  // Search all platforms
  const [title, setTitle] = useState(initialTitle || 'AI Engineer')
  const [location, setLocation] = useState('India')
  const [remoteOnly, setRemoteOnly] = useState(false)
  const [datePosted, setDatePosted] = useState<'all' | 'today' | '3days' | 'week' | 'month'>('week')
  const [searchingAll, setSearchingAll] = useState(false)
  const [allResult, setAllResult] = useState<SearchAllResult | null>(null)

  // Watchlist
  const [sites, setSites] = useState<WatchlistSite[]>([])
  const [busySite, setBusySite] = useState<number | null>(null)

  const loadSites = () => {
    client.listWatchlist().then((r) => setSites(r.items)).catch(() => { /* ignore */ })
  }
  useEffect(() => { loadSites() }, [client])

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') onClose() }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [onClose])

  async function runScan(targetUrl = url, targetLabel = label) {
    if (!targetUrl.trim()) return
    setScanning(true)
    setScanResult(null)
    try {
      const r = await client.scanWebsite({ url: targetUrl.trim(), label: targetLabel.trim(), saveToWatchlist: saveWatch })
      setScanResult(r)
      notify(`Scanned ${r.discovered} listing${r.discovered === 1 ? '' : 's'} — ${r.buckets.strong ?? 0} strong match, ${r.buckets.invalid ?? 0} invalid.`)
      onIngested()
      loadSites()
    } catch (e) {
      notify(e instanceof Error ? e.message : 'Scan failed.', true)
    } finally {
      setScanning(false)
    }
  }

  async function runSearchAll() {
    if (!title.trim()) return
    setSearchingAll(true)
    setAllResult(null)
    try {
      const r = await client.searchAll({ title: title.trim(), location: location.trim(), remoteOnly, datePosted, includeWatchlist: true })
      setAllResult(r)
      notify(`Searched all platforms: fetched ${r.fetched} jobs, saved ${r.saved} into buckets.`)
      onIngested()
    } catch (e) {
      notify(e instanceof Error ? e.message : 'Search failed.', true)
    } finally {
      setSearchingAll(false)
    }
  }

  async function rescanSite(s: WatchlistSite) {
    setBusySite(s.id)
    try {
      const r = await client.scanWatchlistSite(s.id)
      notify(`Re-scanned ${s.label || s.url}: ${r.saved} jobs (${r.buckets.strong ?? 0} strong).`)
      onIngested()
      loadSites()
    } catch (e) {
      notify(e instanceof Error ? e.message : 'Re-scan failed.', true)
    } finally {
      setBusySite(null)
    }
  }

  async function deleteSite(id: number) {
    try {
      await client.deleteWatchlistSite(id)
      setSites((prev) => prev.filter((x) => x.id !== id))
      notify('Removed from watchlist.')
    } catch (e) {
      notify(e instanceof Error ? e.message : 'Remove failed.', true)
    }
  }

  return (
    <div className="jr-drawer-backdrop jr-modal-center" onClick={(e) => e.target === e.currentTarget && onClose()}>
      <section className="jr-modal" role="dialog" aria-modal="true" aria-label="Scan websites and search all platforms">
        <div className="jr-drawer-head">
          <div>
            <h2>Scan Website &amp; Search All Platforms</h2>
            <p>Crawl company career pages (ATS + sitemap + JSON-LD) or query LinkedIn, Naukri, Indeed &amp; free boards together.</p>
          </div>
          <button type="button" className="jr-btn small" onClick={onClose}>Close</button>
        </div>

        <div className="jr-quicktabs jr-modal-tabs">
          <button type="button" className={`jr-qtab${tab === 'all' ? ' selected' : ''}`} onClick={() => setTab('all')}>Search All Platforms</button>
          <button type="button" className={`jr-qtab${tab === 'scan' ? ' selected' : ''}`} onClick={() => setTab('scan')}>Scan Career Website</button>
          <button type="button" className={`jr-qtab${tab === 'watchlist' ? ' selected' : ''}`} onClick={() => setTab('watchlist')}>
            Watchlist <span className="jr-qcount">{sites.length}</span>
          </button>
        </div>

        <div className="jr-modal-body">
          {tab === 'all' && (
            <div className="jr-stack">
              <form className="jr-grid" onSubmit={(e) => { e.preventDefault(); void runSearchAll() }}>
                <label className="jr-field"><span>Job title</span>
                  <input value={title} onChange={(e) => setTitle(e.target.value)} placeholder="AI Engineer, Backend Engineer, SRE" />
                </label>
                <label className="jr-field"><span>Location</span>
                  <input value={location} onChange={(e) => setLocation(e.target.value)} placeholder="India, Bengaluru, Remote" />
                </label>
                <label className="jr-field"><span>Posted within</span>
                  <select value={datePosted} onChange={(e) => setDatePosted(e.target.value as typeof datePosted)}>
                    <option value="today">Today (24h)</option>
                    <option value="3days">Last 3 days</option>
                    <option value="week">Last 7 days</option>
                    <option value="month">Last 30 days</option>
                    <option value="all">Any time</option>
                  </select>
                </label>
                <label className="jr-check" style={{ alignSelf: 'end', paddingBottom: 6 }}>
                  <input type="checkbox" checked={remoteOnly} onChange={(e) => setRemoteOnly(e.target.checked)} /> Remote only
                </label>
                <div className="jr-form-actions jr-wide">
                  <button type="submit" className="jr-btn primary" disabled={searchingAll || !title.trim()}>
                    {searchingAll ? <><Loader2 size={13} className="jr-spin" /> Searching all platforms…</> : <><Globe size={13} /> Search LinkedIn, Naukri, Indeed &amp; more</>}
                  </button>
                </div>
              </form>

              {allResult && (
                <div className="jr-scan-result">
                  <div className="jr-result-summary">
                    <b>{allResult.saved} jobs bucketed</b> (from {allResult.fetched} fetched)
                    <span className="jr-pill good">{allResult.buckets.strong ?? 0} Strong</span>
                    <span className="jr-pill info">{allResult.buckets.good ?? 0} Good</span>
                    <span className="jr-pill warn">{allResult.buckets.stretch ?? 0} Stretch</span>
                    <span className="jr-pill muted">{allResult.buckets.low ?? 0} Low</span>
                    <span className="jr-pill bad">{allResult.buckets.invalid ?? 0} Invalid</span>
                  </div>
                  <div className="jr-scan-list">
                    {allResult.results.map((r, i) => (
                      <div key={i} className="jr-scan-row">
                        <b>{r.label}</b>
                        <span className={`jr-pill ${r.status === 'ok' ? 'good' : r.status === 'needs_key' ? 'warn' : 'bad'}`}>
                          {r.status === 'ok' ? `${r.fetched} jobs` : r.status === 'needs_key' ? 'Needs API key' : 'Error'}
                        </span>
                        <small className="jr-dim">{r.message}</small>
                      </div>
                    ))}
                  </div>
                  <div className="jr-form-actions">
                    <span className="jr-dim">Direct live search:</span>
                    {allResult.portalLinks.map((l) => (
                      <a key={l.portal} className="jr-btn small" href={l.url} target="_blank" rel="noopener noreferrer">
                        {l.portal} <ExternalLink size={10} />
                      </a>
                    ))}
                    <button type="button" className="jr-btn small primary" onClick={() => { onIngested('all'); onClose() }}>View all jobs</button>
                  </div>
                </div>
              )}
            </div>
          )}

          {tab === 'scan' && (
            <div className="jr-stack">
              <form className="jr-stack" onSubmit={(e) => { e.preventDefault(); void runScan() }}>
                <div className="jr-grid">
                  <label className="jr-field"><span>Company careers URL</span>
                    <input type="url" value={url} onChange={(e) => setUrl(e.target.value)} placeholder="https://company.com/careers" />
                  </label>
                  <label className="jr-field"><span>Label <small>optional</small></span>
                    <input value={label} onChange={(e) => setLabel(e.target.value)} placeholder="e.g. Razorpay" />
                  </label>
                </div>
                <div className="jr-form-actions">
                  <label className="jr-check" style={{ marginTop: 0 }}>
                    <input type="checkbox" checked={saveWatch} onChange={(e) => setSaveWatch(e.target.checked)} /> Save to Watchlist
                  </label>
                  <button type="submit" className="jr-btn primary" disabled={scanning || !url.trim()}>
                    {scanning ? <><Loader2 size={13} className="jr-spin" /> Scanning website…</> : <><Globe size={13} /> Scan &amp; Validate</>}
                  </button>
                </div>
                <div className="jr-chips">
                  <span className="jr-dim">Try ATS board:</span>
                  {PRESETS.map((p) => (
                    <button key={p} type="button" className="jr-portal" onClick={() => setUrl(p)}>{p.replace('https://', '')}</button>
                  ))}
                </div>
              </form>

              {scanResult && (
                <div className="jr-scan-result">
                  <div className="jr-result-summary">
                    <b>{scanResult.saved} jobs saved</b>
                    <span className="jr-pill good">{scanResult.buckets.strong ?? 0} Strong</span>
                    <span className="jr-pill info">{scanResult.buckets.good ?? 0} Good</span>
                    <span className="jr-pill warn">{scanResult.buckets.stretch ?? 0} Stretch</span>
                    <span className="jr-pill muted">{scanResult.buckets.low ?? 0} Low</span>
                    <span className="jr-pill bad">{scanResult.buckets.invalid ?? 0} Invalid</span>
                  </div>
                  <ul className="jr-scan-steps">
                    {scanResult.steps.map((s, i) => <li key={i}>✓ {s}</li>)}
                  </ul>
                  {scanResult.warnings.length > 0 && (
                    <div className="jr-banner warn"><TriangleAlert size={13} /><div>{scanResult.warnings.map((w, i) => <p key={i}>{w}</p>)}</div></div>
                  )}
                  <div className="jr-form-actions">
                    <button type="button" className="jr-btn small primary" onClick={() => { onIngested('all'); onClose() }}>View bucketed jobs</button>
                  </div>
                </div>
              )}
            </div>
          )}

          {tab === 'watchlist' && (
            <div className="jr-stack">
              {sites.length === 0 ? (
                <p className="jr-empty">No saved career websites yet. Scan any company URL with "Save to Watchlist" checked.</p>
              ) : (
                <div className="jr-scan-list">
                  {sites.map((s) => (
                    <div key={s.id} className="jr-watch-row">
                      <div className="min-w-0">
                        <b>{s.label || s.url}</b>
                        <small className="jr-sub">{s.url} · {s.lastJobCount} jobs · {s.lastStatus}</small>
                      </div>
                      <div className="jr-actions">
                        <button type="button" className="jr-btn small" disabled={busySite === s.id} onClick={() => void rescanSite(s)}>
                          <RefreshCw size={11} /> {busySite === s.id ? 'Scanning…' : 'Scan'}
                        </button>
                        <button type="button" className="jr-icon" aria-label={`Remove ${s.label || s.url}`} onClick={() => void deleteSite(s.id)}>
                          <Trash2 size={13} />
                        </button>
                      </div>
                    </div>
                  ))}
                </div>
              )}
              <button type="button" className="jr-btn small" onClick={() => setTab('scan')}>
                <Plus size={12} /> Add another website
              </button>
            </div>
          )}
        </div>
      </section>
    </div>
  )
}
