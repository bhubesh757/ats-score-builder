import { CheckCircle2, Copy, Terminal, TriangleAlert } from 'lucide-react'
import { useEffect, useState } from 'react'
import type { JobRadarClient } from './api'
import type { SdkInfo } from './types'

export function SdkSetupModal({
  client, notify, onClose,
}: {
  client: JobRadarClient
  notify: (msg: string, isError?: boolean) => void
  onClose: () => void
}) {
  const [info, setInfo] = useState<SdkInfo | null>(null)
  const [error, setError] = useState('')

  useEffect(() => {
    let cancelled = false
    client.sdkInfo()
      .then((d) => { if (!cancelled) setInfo(d) })
      .catch(() => { if (!cancelled) setError('Could not load SDK setup info.') })
    return () => { cancelled = true }
  }, [client])

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') onClose() }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [onClose])

  async function copyText(text: string, label: string) {
    try {
      await navigator.clipboard.writeText(text)
      notify(`Copied ${label}.`)
    } catch {
      notify(`Could not copy ${label}.`, true)
    }
  }

  return (
    <div className="jr-drawer-backdrop jr-modal-center" onClick={(e) => e.target === e.currentTarget && onClose()}>
      <section className="jr-modal" role="dialog" aria-modal="true" aria-label="Job Search Engine SDK setup">
        <div className="jr-drawer-head">
          <div>
            <h2><Terminal size={16} className="jr-inline-ico" aria-hidden="true" /> Job Search Engine — SDK Setup</h2>
            <p>Use Job Radar programmatically in Python scripts, cron jobs, bots, or custom APIs.</p>
          </div>
          <button type="button" className="jr-btn small" onClick={onClose}>Close</button>
        </div>

        <div className="jr-modal-body">
          {error && <p className="jr-banner bad">{error}</p>}
          {!info && !error && <p className="jr-empty">Loading SDK setup…</p>}
          {info && (
            <div className="jr-stack">
              <div className="jr-scan-result">
                <b>Environment &amp; API Key Readiness</b>
                <div className="jr-scan-list">
                  {info.envVars.map((ev) => (
                    <div key={ev.name} className="jr-scan-row">
                      <span className="jr-sdk-key">
                        {ev.configured
                          ? <CheckCircle2 size={13} className="jr-good-text" aria-hidden="true" />
                          : <TriangleAlert size={13} className="jr-warn-text" aria-hidden="true" />}
                        <code>{ev.name}</code>
                      </span>
                      <span className={`jr-pill ${ev.configured ? 'good' : 'warn'}`}>
                        {ev.configured ? 'Ready' : 'Not set'}
                      </span>
                      <small className="jr-dim">{ev.purpose}</small>
                    </div>
                  ))}
                </div>
                <small className="jr-dim">Always on (no key required): {info.freeSourcesAlwaysOn.join(', ')}.</small>
              </div>

              <div className="jr-scan-result">
                <div className="jr-audit-head">
                  <b>Python SDK Quickstart</b>
                  <button type="button" className="jr-btn small" onClick={() => void copyText(info.pythonSnippet, 'Python snippet')}>
                    <Copy size={11} /> Copy code
                  </button>
                </div>
                <pre className="jr-sdk-code">{info.pythonSnippet}</pre>
              </div>

              <div className="jr-scan-result">
                <div className="jr-audit-head">
                  <b>CLI Commands</b>
                  <button type="button" className="jr-btn small" onClick={() => void copyText(info.cliCommands.join('\n'), 'CLI commands')}>
                    <Copy size={11} /> Copy commands
                  </button>
                </div>
                <pre className="jr-sdk-code">{info.cliCommands.join('\n')}</pre>
              </div>
            </div>
          )}
        </div>
      </section>
    </div>
  )
}
