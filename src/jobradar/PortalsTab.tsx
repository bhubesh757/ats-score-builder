import { ExternalLink, Info } from 'lucide-react'
import { useState } from 'react'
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

export function PortalsTab({ value, onChange, onOpenFlow }: { value: PortalSearch; onChange: (v: PortalSearch) => void; onOpenFlow: () => void }) {
  // Kept as typed, so commas are not swallowed while editing.
  const [rolesText, setRolesText] = useState(value.roles)
  const roles = parseList(rolesText)
  const years = value.years.trim() === '' ? null : Number(value.years)
  const set = (patch: Partial<PortalSearch>) => onChange({ ...value, ...patch })

  return (
    <div className="jr-stack">
      <div className="jr-panel">
        <h3>Search job portals</h3>
        <p className="jr-dim">Each button opens that portal's own search in a new tab, where you can apply. Changes here do not change your saved filters.</p>
        <div className="jr-grid five">
          <label className="jr-field jr-span"><span>Roles <small>separate with commas</small></span>
            <input value={rolesText} placeholder="SRE, AI Engineer" onChange={(e) => { setRolesText(e.target.value); set({ roles: e.target.value }) }} />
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
        <p className="jr-note-box"><Info size={13} aria-hidden="true" /><span>To pull these portals' jobs into the radar automatically, add the 'LinkedIn, Naukri, Indeed (Google Jobs)' source in Flow (needs a free JSearch key from RapidAPI). <button type="button" className="jr-link" onClick={onOpenFlow}>Open Flow</button></span></p>
      </div>

      {roles.length ? (
        <div className="jr-portal-roles">
          {roles.map((role) => (
            <section key={role} className="jr-panel" aria-label={`Search for ${role}`}>
              <h3>{role}</h3>
              <div className="jr-portal-buttons">
                {portalLinks({ role, location: value.location, years, days: value.days }).map((l) => (
                  <a key={l.portal} className="jr-btn" href={l.url} target="_blank" rel="noopener noreferrer"
                    aria-label={`Search ${role} on ${l.portal} (opens a new tab)`}>{l.portal} <ExternalLink size={11} aria-hidden="true" /></a>
                ))}
              </div>
            </section>
          ))}
        </div>
      ) : <p className="jr-panel jr-empty">Add a role above to get search links.</p>}
    </div>
  )
}
