import { ExternalLink, Info, Sparkles } from 'lucide-react'
import { useEffect, useState } from 'react'
import type { JobRadarClient } from './api'
import { parseList } from './format'
import { portalLinks } from './portals'
import type { Filters } from './types'

export interface PortalSearch { roles: string; location: string; years: string; days: number }

export const PORTAL_DAYS = [1, 3, 7, 14, 30]

/** The form's starting values, taken from the saved filters. */
export function portalDefaults(filters: Filters | null): PortalSearch {
  return {
    roles: filters?.roles.join(', ') ?? '',
    location: filters?.locations[0] ?? 'India',
    years: filters && Number.isFinite(filters.maxMinExperience) ? String(filters.maxMinExperience) : '',
    days: 7,
  }
}

export function PortalsTab({ value, onChange, onOpenFlow, client }: {
  value: PortalSearch; onChange: (v: PortalSearch) => void; onOpenFlow: () => void; client?: JobRadarClient
}) {
  // Kept as typed, so commas are not swallowed while editing.
  const [rolesText, setRolesText] = useState(value.roles)
  const [expanding, setExpanding] = useState(false)
  const [expandNote, setExpandNote] = useState('')
  useEffect(() => { setRolesText(value.roles) }, [value.roles])

  const roles = parseList(rolesText)
  const years = value.years.trim() === '' ? null : Number(value.years)
  const set = (patch: Partial<PortalSearch>) => onChange({ ...value, ...patch })

  async function expand() {
    if (!client || !roles.length) return
    setExpanding(true)
    setExpandNote('')
    try {
      const r = await client.expandRoles(roles[0], [], value.location)
      const merged = [...new Set([...roles, ...r.roles])].slice(0, 12)
      const next = merged.join(', ')
      setRolesText(next)
      set({ roles: next })
      setExpandNote(`Added ${merged.length - roles.length} related titles${r.fromAi ? ' via AI' : ' via synonyms'}.`)
    } catch {
      setExpandNote('Could not expand titles right now.')
    } finally {
      setExpanding(false)
    }
  }

  return (
    <div className="jr-stack">
      <div className="jr-panel">
        <div className="jr-section-head">
          <h3>Search all job portals</h3>
          {client && roles.length > 0 && (
            <button type="button" className="jr-btn small" onClick={() => void expand()} disabled={expanding}>
              <Sparkles size={12} aria-hidden="true" /> {expanding ? 'Expanding…' : 'AI expand titles'}
            </button>
          )}
        </div>
        <p className="jr-dim">Opens each portal's live search filtered by role, location, experience, and recency — including LinkedIn, Naukri, Indeed, Foundit, Glassdoor, Google Jobs, Wellfound, Instahyre, and Cutshort.</p>
        <div className="jr-grid five">
          <label className="jr-field jr-span"><span>Roles <small>separate with commas</small></span>
            <input value={rolesText} placeholder="SRE, AI Engineer, Backend Engineer" onChange={(e) => { setRolesText(e.target.value); set({ roles: e.target.value }) }} />
          </label>
          <label className="jr-field"><span>Location</span>
            <input value={value.location} placeholder="India or Remote" onChange={(e) => set({ location: e.target.value })} />
          </label>
          <label className="jr-field"><span>Years of experience</span>
            <input type="number" min={0} max={50} value={value.years} placeholder="Any" onChange={(e) => set({ years: e.target.value })} />
          </label>
          <label className="jr-field"><span>Posted within</span>
            <select value={value.days} onChange={(e) => set({ days: Number(e.target.value) })}>
              {PORTAL_DAYS.map((d) => <option key={d} value={d}>{d === 1 ? 'Last 24 hours' : `Last ${d} days`}</option>)}
            </select>
          </label>
        </div>
        {expandNote && <p className="jr-dim jr-mt-8" role="status">{expandNote}</p>}
        <p className="jr-note-box"><Info size={13} aria-hidden="true" /><span>To pull LinkedIn, Naukri, Indeed &amp; Foundit jobs into Job Radar automatically, add the <b>LinkedIn, Naukri, Indeed (Google Jobs)</b> source in Flow (free JSearch RapidAPI key) or connect Gmail job alerts. <button type="button" className="jr-link" onClick={onOpenFlow}>Open Flow</button></span></p>
      </div>

      {roles.length ? (
        <div className="jr-portal-roles">
          {roles.map((role) => (
            <section key={role} className="jr-panel jr-portal-card" aria-label={`Search for ${role}`}>
              <h3>{role}</h3>
              <div className="jr-portal-buttons">
                {portalLinks({ role, location: value.location, years, days: value.days }).map((l) => (
                  <a key={l.portal} className="jr-btn jr-portal-btn" href={l.url} target="_blank" rel="noopener noreferrer"
                    aria-label={`Search ${role} on ${l.portal} (opens a new tab)`}>{l.portal} <ExternalLink size={11} aria-hidden="true" /></a>
                ))}
              </div>
            </section>
          ))}
        </div>
      ) : <p className="jr-panel jr-empty">Add a role above to get search links across 9 job portals.</p>}
    </div>
  )
}
