import { ExternalLink } from 'lucide-react'
import { safeUrl, sourceLabel } from './portals'
import type { JobLink } from './types'

/** Only http(s) links, one per address, with a readable portal name. */
export function applyLinks(links: readonly JobLink[]): { label: string; url: string }[] {
  const out = new Map<string, string>()
  for (const l of links) {
    const url = safeUrl(l.url)
    if (url && !out.has(url)) out.set(url, sourceLabel(l.source) || 'Job page')
  }
  return [...out].map(([url, label]) => ({ url, label }))
}

/** Compact chips for the jobs table. Clicking one must not open the row. */
export function ApplyChips({ links, title }: { links: readonly JobLink[]; title: string }) {
  const list = applyLinks(links)
  if (!list.length) return <span className="jr-dim">No link</span>
  return (
    <div className="jr-chips" onClick={(e) => e.stopPropagation()}>
      {list.map((l) => (
        <a key={l.url} className="jr-portal" href={l.url} target="_blank" rel="noopener noreferrer"
          aria-label={`Apply for ${title} on ${l.label} (opens a new tab)`}>{l.label} <ExternalLink size={10} aria-hidden="true" /></a>
      ))}
    </div>
  )
}

/** One primary button per portal, for the job details. */
export function ApplyBlock({ links, closed }: { links: readonly JobLink[]; closed?: boolean }) {
  const list = applyLinks(links)
  return (
    <section className="jr-apply" aria-label="Apply">
      <h4>Apply</h4>
      {closed && <p className="jr-dim">This posting looks closed. The links may no longer work.</p>}
      {list.length ? (
        <div className="jr-form-actions">
          {list.map((l) => (
            <a key={l.url} className="jr-btn primary" href={l.url} target="_blank" rel="noopener noreferrer">
              Apply on {l.label} <ExternalLink size={12} aria-hidden="true" />
            </a>
          ))}
        </div>
      ) : <p className="jr-dim">No apply link was captured for this job.</p>}
    </section>
  )
}
