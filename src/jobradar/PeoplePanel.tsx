import { Copy, ExternalLink, Users } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import type { JobRadarClient } from './api'
import { safeUrl } from './portals'
import type { People } from './types'

export const LINKEDIN_NOTE_LIMIT = 300

/** Puts the first name in the note; "there" until one is typed, so a raw {name} is never copied. */
export function fillNote(note: string, firstName: string): string {
  const name = firstName.trim() || 'there'
  return note.split('{name}').join(name)
}

function LinkButton({ href, label, primary, describe }: { href: string; label: string; primary?: boolean; describe: string }) {
  const url = safeUrl(href)
  if (!url) return null
  return (
    <a className={`jr-btn small${primary ? ' primary' : ''}`} href={url} target="_blank" rel="noopener noreferrer" aria-label={`${label}: ${describe}`}>
      {label} <ExternalLink size={11} aria-hidden="true" />
    </a>
  )
}

export function PeopleResult({ people }: { people: People }) {
  const [name, setName] = useState('')
  const [copied, setCopied] = useState('')
  const box = useRef<HTMLTextAreaElement>(null)
  const note = fillNote(people.note, name)
  const everyone = safeUrl(people.companyPeople)

  async function copy() {
    try {
      await navigator.clipboard.writeText(note)
      setCopied('Copied.')
    } catch {
      box.current?.select()
      setCopied('Could not copy automatically. The note is selected: press Ctrl+C or Cmd+C.')
    }
  }

  return (
    <>
      <p><span className={`jr-pill ${people.fromAi ? 'info' : 'muted'}`}>{people.fromAi ? 'AI' : 'Suggested titles'}</span>{' '}
        <span className="jr-dim">These are job titles to search for, not named people.</span></p>
      <ul className="jr-targets">
        {people.targets.map((t) => (
          <li key={t.title} className="jr-target">
            <div><b>{t.title}</b><span className="jr-dim">{t.why}</span></div>
            <div className="jr-target-actions">
              <LinkButton href={t.linkedin} label="Search LinkedIn" primary describe={`${t.title} at ${people.company}`} />
              <LinkButton href={t.google} label="Google" describe={`${t.title} at ${people.company}`} />
            </div>
          </li>
        ))}
      </ul>
      {everyone && <p className="jr-people-all"><a className="jr-link" href={everyone} target="_blank" rel="noopener noreferrer">Everyone at {people.company} on LinkedIn <ExternalLink size={11} aria-hidden="true" /></a></p>}
      {people.note && <>
        <h4>Connection note</h4>
        <label className="jr-field"><span>Their first name</span>
          <input value={name} onChange={(e) => { setName(e.target.value); setCopied('') }} placeholder="Priya" autoComplete="off" />
        </label>
        <textarea ref={box} readOnly rows={4} value={note} aria-label="Connection note" />
        <div className="jr-form-actions">
          <button type="button" className="jr-btn" onClick={() => void copy()}><Copy size={12} aria-hidden="true" /> Copy note</button>
          <span className={note.length > LINKEDIN_NOTE_LIMIT ? 'jr-over' : 'jr-dim'}>{note.length} / {LINKEDIN_NOTE_LIMIT} characters</span>
          <span className="jr-dim" role="status">{copied}</span>
        </div>
      </>}
    </>
  )
}

export function PeoplePanel({ jobId, company, client, onError }: {
  jobId: string; company: string; client: JobRadarClient; onError: (e: unknown) => void
}) {
  const [people, setPeople] = useState<People | null>(null)
  const [loading, setLoading] = useState(false)
  const alive = useRef(true)
  useEffect(() => { alive.current = true; return () => { alive.current = false } }, [])

  async function find() {
    setLoading(true)
    try {
      const r = await client.suggestPeople(jobId)
      if (alive.current) setPeople(r)
    } catch (e) {
      if (alive.current) onError(e)
    } finally {
      if (alive.current) setLoading(false)
    }
  }

  return (
    <section className="jr-people" aria-label="People at this company" aria-busy={loading}>
      <div className="jr-section-head">
        <h4>People at {company || 'this company'}</h4>
        <button type="button" className="jr-btn" onClick={() => void find()} disabled={loading || !company}>
          <Users size={12} aria-hidden="true" /> {loading ? 'Finding…' : people ? 'Find again' : 'Find people'}
        </button>
      </div>
      <p className="jr-dim">{company ? 'Nothing is sent. You open LinkedIn yourself and decide whom to contact.' : 'This job has no company name, so there is no one to search for.'}</p>
      {loading && <p className="jr-dim" role="status">Working out whom to contact. This can take about 10 seconds.</p>}
      {people && <PeopleResult people={people} />}
    </section>
  )
}
