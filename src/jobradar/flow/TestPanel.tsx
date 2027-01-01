import { ExternalLink, FlaskConical } from 'lucide-react'
import { useState } from 'react'
import { formatDuration, safeUrl } from '../format'
import { ErrorNote, toProblem, type ApiProblem } from './common'
import type { TestResult } from './flowTypes'

/** Runs a plugin test and shows what it really returned. All job text is rendered as text. */
export function TestPanel({ run, canSend, disabled, attribution, label = 'Test plugin' }: {
  run: (opts: { limit: number; send: boolean }) => Promise<TestResult>
  canSend?: boolean; disabled?: string; attribution?: string; label?: string
}) {
  const [busy, setBusy] = useState(false)
  const [result, setResult] = useState<TestResult | null>(null)
  const [error, setError] = useState<ApiProblem | null>(null)
  const [send, setSend] = useState(false)

  async function start() {
    setBusy(true)
    setError(null)
    setResult(null)
    try { setResult(await run({ limit: 5, send: !!canSend && send })) } catch (e) { setError(toProblem(e)) } finally { setBusy(false) }
  }

  return (
    <div className="jr-flow-test">
      <div className="jr-flow-row">
        <button type="button" className="jr-btn" disabled={busy || !!disabled} onClick={() => void start()}>
          <FlaskConical size={12} /> {busy ? 'Testing…' : label}
        </button>
        {canSend && <label className="jr-check"><input type="checkbox" checked={send} onChange={(e) => setSend(e.target.checked)} /> Actually send one message</label>}
      </div>
      {disabled && <p className="jr-flow-hint">{disabled}</p>}
      <div aria-live="polite">
        {busy && <p className="jr-dim">Calling the plugin. This can take up to a minute.</p>}
        <ErrorNote error={error} />
        {result && <TestResultView result={result} />}
      </div>
      {result && attribution && <p className="jr-flow-hint">{attribution}</p>}
    </div>
  )
}

export function TestResultView({ result }: { result: TestResult }) {
  return (
    <div>
      <p className={`jr-banner ${result.ok ? 'good' : 'bad'}`}>
        <span>
          {result.ok ? `OK: ${result.items.length} of ${result.total} job${result.total === 1 ? '' : 's'} shown` : 'Test failed'} in {formatDuration(result.durationMs)}
          {result.llmCalls ? `, ${result.llmCalls} model call${result.llmCalls === 1 ? '' : 's'}` : ''}
          {result.error && <> <code>{result.error.code}</code> {result.error.message}</>}
        </span>
      </p>
      {result.ok && !result.items.length && result.preview == null && <p className="jr-empty">The plugin returned no jobs.</p>}
      <ul className="jr-flow-samples">
        {result.items.map((j, i) => {
          const url = safeUrl(j.url)
          return (
            <li key={i}>
              <b>{url ? <a href={url} target="_blank" rel="noopener noreferrer">{j.title} <ExternalLink size={9} /></a> : j.title}</b>
              <span className="jr-dim">{[j.company, j.location, j.salary, j.postedAt?.slice(0, 10)].filter(Boolean).join(' · ')}</span>
              {(j.decision || j.note) && <span><span className="jr-pill info">{j.decision ?? 'note'}</span> {j.note}</span>}
              {j.description && <p>{j.description}</p>}
            </li>
          )
        })}
      </ul>
      {result.preview != null && <>
        <h4>Preview of what would be sent</h4>
        <pre className="jr-jd">{typeof result.preview === 'string' ? result.preview : JSON.stringify(result.preview, null, 2)}</pre>
      </>}
      {result.logs.length > 0 && <details className="jr-flow-logs">
        <summary>Log ({result.logs.length})</summary>
        {result.logs.map((l, i) => <p key={i}><b>{l.level}</b> {l.message}</p>)}
      </details>}
    </div>
  )
}
