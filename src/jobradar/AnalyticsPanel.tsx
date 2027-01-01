import { BarChart3 } from 'lucide-react'
import { useEffect, useState } from 'react'
import type { JobRadarClient } from './api'
import { sourceLabel } from './portals'
import type { JobRadarAnalytics } from './types'

const STAGE_LABEL: Record<string, string> = {
  new: 'New', shortlisted: 'Shortlisted', sent_to_applyforge: 'Sent', applied: 'Applied',
  assessment: 'OA / Test', interview: 'Interview', offer: 'Offer', rejected: 'Rejected',
}

export function AnalyticsPanel({ client, version }: { client: JobRadarClient; version: number }) {
  const [data, setData] = useState<JobRadarAnalytics | null>(null)
  const [error, setError] = useState('')

  useEffect(() => {
    let cancelled = false
    setError('')
    client.analytics()
      .then((d) => { if (!cancelled) setData(d) })
      .catch(() => { if (!cancelled) setError('Analytics could not be loaded.') })
    return () => { cancelled = true }
  }, [client, version])

  if (error) return <p className="jr-empty">{error}</p>
  if (!data) return <p className="jr-empty">Loading analytics…</p>

  const maxFunnel = Math.max(1, ...data.funnel.map((f) => f.count))
  const maxDaily = Math.max(1, ...data.daily.map((d) => d.count))

  return (
    <div className="jr-panel jr-wide jr-analytics">
      <h3><BarChart3 size={14} /> Pipeline Funnel, Daily Volume &amp; Ghost-Job Rate</h3>
      <div className="jr-analytics-grid">
        <div>
          <h4>Application funnel ({data.totalJobs} total jobs)</h4>
          <div className="jr-bars">
            {data.funnel.map((f) => (
              <div key={f.stage} className="jr-bar">
                <span>{STAGE_LABEL[f.stage] ?? f.stage}</span>
                <div><i style={{ width: `${Math.round((f.count / maxFunnel) * 100)}%` }} /></div>
                <b>{f.count}</b>
              </div>
            ))}
          </div>
        </div>

        <div>
          <h4>New jobs (last 14 days)</h4>
          <div className="jr-spark" role="img" aria-label="Daily jobs over last 14 days">
            {data.daily.map((d) => (
              <div key={d.date} className="jr-spark-col" title={`${d.date}: ${d.count} job${d.count === 1 ? '' : 's'}`}>
                <i style={{ height: `${Math.max(4, Math.round((d.count / maxDaily) * 100))}%` }} />
                <span>{d.date.slice(8)}</span>
              </div>
            ))}
          </div>
        </div>
      </div>

      <h4>Source quality &amp; ghost-job rate</h4>
      {data.sources.length ? (
        <div className="jr-scroll">
          <table className="jr-table compact">
            <thead><tr><th>Platform</th><th>Total</th><th>Strong</th><th>Avg %</th><th>Valid JD</th><th>Ghost risk</th><th>Invalid</th></tr></thead>
            <tbody>
              {data.sources.map((s) => (
                <tr key={s.source}>
                  <td><b>{sourceLabel(s.source)}</b></td>
                  <td>{s.total}</td>
                  <td><span className="jr-good-text">{s.strong}</span></td>
                  <td>{s.avgScore}%</td>
                  <td>{s.validPct}%</td>
                  <td><span className={s.ghostPct >= 40 ? 'jr-warn-text' : 'jr-dim'}>{s.ghostPct}%</span></td>
                  <td><span className={s.invalid > 0 ? 'jr-bad-text' : 'jr-dim'}>{s.invalid}</span></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : <p className="jr-empty">No source analytics yet.</p>}
    </div>
  )
}
