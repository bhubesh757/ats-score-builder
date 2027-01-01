import { useEffect, useState } from 'react'
import { formatDateTime, formatDuration, isRunActive, RUN_STATUS_LABEL, runStatusTone, sourceStatusTone } from '../format'
import type { Run, RunDetail } from '../types'
import { ErrorNote, toProblem, type ApiProblem } from './common'
import type { FlowClient } from './flowApi'

const POLL_MS = 5_000

/** The chosen run of one flow, step by step, with its history. */
export function RunTimeline({ client, flowId, runId, onSelect, version }: {
  client: FlowClient; flowId: string; runId: number | null; onSelect: (id: number) => void; version: number
}) {
  const [history, setHistory] = useState<Run[]>([])
  const [run, setRun] = useState<RunDetail | null>(null)
  const [error, setError] = useState<ApiProblem | null>(null)
  const [retry, setRetry] = useState(0)
  const shown = runId ?? history[0]?.id ?? null
  const current = run && run.id === shown ? run : null
  const status = current?.status

  useEffect(() => {
    let cancelled = false
    client.listRuns(flowId).then((r) => { if (!cancelled) setHistory(r.items) })
      .catch((e) => { if (!cancelled) setError(toProblem(e)) })
    return () => { cancelled = true }
  }, [client, flowId, version, status, retry])

  useEffect(() => {
    if (shown === null) return
    let cancelled = false
    let timer: ReturnType<typeof setTimeout> | undefined
    const load = () => client.getRun(shown).then((r) => {
      if (cancelled) return
      setRun(r)
      setError(null)
      if (isRunActive(r.status)) timer = setTimeout(load, POLL_MS)
    }).catch((e) => {
      if (cancelled) return
      setError(toProblem(e))
      timer = setTimeout(load, POLL_MS * 3)
    })
    void load()
    return () => { cancelled = true; clearTimeout(timer) }
  }, [client, shown, version, retry])

  const failed = current?.steps.filter((s) => s.status === 'failed').length ?? 0

  return (
    <section className="jr-panel jr-flow-timeline" aria-label="Runs of this flow">
      <div className="jr-section-head">
        <h3>{shown === null ? 'Runs' : `Run #${shown}`} {current && <span className={`jr-pill ${runStatusTone(current.status)}`}>{RUN_STATUS_LABEL[current.status]}</span>}</h3>
        {current && <span className="jr-dim">{current.trigger} · started {formatDateTime(current.startedAt)} · {isRunActive(current.status) ? 'running' : formatDuration(current.durationMs)} · fetched {current.fetched}, new {current.newJobs}, matched {current.matched}</span>}
        {history.length > 0 && <select aria-label="Run history" value={shown ?? ''} onChange={(e) => onSelect(Number(e.target.value))}>
          {shown !== null && !history.some((r) => r.id === shown) && <option value={shown}>#{shown}</option>}
          {history.map((r) => <option key={r.id} value={r.id}>#{r.id} {RUN_STATUS_LABEL[r.status]} {formatDateTime(r.startedAt)}</option>)}
        </select>}
      </div>
      <p className="sr-only" aria-live="polite">
        {current ? `Run ${current.id}: ${RUN_STATUS_LABEL[current.status]}${failed ? `, ${failed} step${failed === 1 ? '' : 's'} failed` : ''}` : ''}
      </p>
      <ErrorNote error={error} onRetry={() => setRetry((n) => n + 1)} />
      {current?.error && <p className="jr-banner bad">{current.error}</p>}
      {shown === null ? <p className="jr-empty">No runs yet. Press Run flow now.</p>
        : !current ? !error && <p className="jr-empty">Loading run…</p>
          : <ol className="jr-flow-steps">
            {current.steps.map((s) => (
              <li key={s.seq} className={s.status}>
                <span className={`jr-pill ${sourceStatusTone(s.status)}`}>{s.status === 'failed' ? 'FAILED' : s.status}</span>
                <b>{s.name}</b>
                <span className="jr-flow-counts">{s.itemsIn} → {s.itemsOut}</span>
                <span className="jr-dim">{formatDuration(s.durationMs)}{s.llmCalls ? ` · ${s.llmCalls} model call${s.llmCalls === 1 ? '' : 's'}` : ''}</span>
                {(s.errorText || s.errorCode) && <span className="jr-err"><code>{s.errorCode}</code> {s.errorText}</span>}
                {s.note && <span className="jr-flow-hint">{s.note}</span>}
              </li>
            ))}
            {!current.steps.length && <li className="jr-empty">{isRunActive(current.status) ? 'Waiting for the first step…' : 'No steps were recorded for this run.'}</li>}
          </ol>}
    </section>
  )
}
