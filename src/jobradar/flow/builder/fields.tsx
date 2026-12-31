/* Small controlled inputs for the builder. Each shows the server's validation issues for its path. */
import { Plus, X } from 'lucide-react'
import { createContext, useContext, useEffect, useId, useRef, useState, type ReactNode } from 'react'
import type { Issue } from '../flowTypes'
import { ListInput } from '../SchemaForm'
import { asList, asRecord, asText, issuesAt, splitRowIssues } from './builderLogic'

export const BuilderContext = createContext<{ issues: Issue[]; setInvalid: (id: string, bad: boolean) => void }>({ issues: [], setInvalid: () => {} })

function Wrap({ label, path, hint, children }: { label: string; path?: string; hint?: string; children: (aria: { id: string; 'aria-invalid': boolean; 'aria-describedby'?: string }) => ReactNode }) {
  const id = useId()
  const { issues } = useContext(BuilderContext)
  const error = path ? issuesAt(issues, path) : ''
  return (
    <div className="jr-field">
      <label htmlFor={id}><span>{label}</span></label>
      {children({ id, 'aria-invalid': !!error, 'aria-describedby': error || hint ? `${id}-n` : undefined })}
      {(error || hint) && <p id={`${id}-n`} className={error ? 'jr-flow-error' : 'jr-flow-hint'}>{error || hint}</p>}
    </div>
  )
}

type Base = { label: string; path?: string; hint?: string }

export function Text({ value, onChange, placeholder, rows, ...w }: Base & { value: unknown; onChange: (v: string) => void; placeholder?: string; rows?: number }) {
  return <Wrap {...w}>{(a) => rows
    ? <textarea {...a} rows={rows} value={asText(value)} placeholder={placeholder} onChange={(e) => onChange(e.target.value)} />
    : <input {...a} value={asText(value)} placeholder={placeholder} onChange={(e) => onChange(e.target.value)} />}</Wrap>
}

/** An emptied number is removed from the definition. */
export function Num({ value, onChange, min, max, ...w }: Base & { value: unknown; onChange: (v: number | undefined) => void; min?: number; max?: number }) {
  return <Wrap {...w}>{(a) => <input {...a} type="number" min={min} max={max} value={typeof value === 'number' ? value : ''}
    onChange={(e) => onChange(e.target.value === '' ? undefined : Number(e.target.value))} />}</Wrap>
}

export function Select({ value, onChange, options, ...w }: Base & { value: unknown; onChange: (v: string) => void; options: (string | [string, string])[] }) {
  return <Wrap {...w}>{(a) => <select {...a} value={asText(value)} onChange={(e) => onChange(e.target.value)}>
    {options.map((o) => { const [v, text] = typeof o === 'string' ? [o, o] : o; return <option key={v} value={v}>{text}</option> })}
  </select>}</Wrap>
}

export function List({ value, onChange, ...w }: Base & { value: unknown; onChange: (v: string[]) => void }) {
  return <Wrap {...w}>{(a) => <ListInput id={a.id} aria={a} value={asList(value)} onChange={onChange} />}</Wrap>
}

/** A JSON value (request body, tool arguments). While it does not parse, Test and Save are off. */
export function JsonValue({ value, onChange, label, path, hint }: Base & { value: unknown; onChange: (v: unknown) => void }) {
  const id = useId()
  const { setInvalid } = useContext(BuilderContext)
  const [text, setText] = useState(() => (value === undefined ? '' : JSON.stringify(value, null, 2)))
  const [error, setError] = useState('')
  useEffect(() => () => setInvalid(id, false), [id, setInvalid])
  function type(next: string) {
    setText(next)
    let parsed: unknown
    try { parsed = next.trim() ? JSON.parse(next) : undefined } catch {
      setError('Not valid JSON yet.')
      setInvalid(id, true)
      return
    }
    setError('')
    setInvalid(id, false)
    onChange(parsed)
  }
  return <Wrap label={label} path={path} hint={error || hint}>{(a) => <textarea {...a} className="jr-flow-code" spellCheck={false} rows={5} value={text}
    aria-invalid={a['aria-invalid'] || !!error} onChange={(e) => type(e.target.value)} />}</Wrap>
}

const SECRET_HINT = 'Use a secret: add it under Secrets, then write {{secrets.name}}'

/** Name/value rows for query parameters and headers. */
export function KeyValues({ value, onChange, label, path }: Base & { value: unknown; onChange: (v: Record<string, string> | undefined) => void }) {
  const { issues } = useContext(BuilderContext)
  const [rows, setRows] = useState<[string, string][]>(() => Object.entries(asRecord(value)).map(([k, v]) => [k, asText(v)]))
  const hintId = useId()
  const { byRow, rest } = splitRowIssues(issues, path ?? '', rows.map(([k]) => k))
  function update(next: [string, string][]) {
    setRows(next)
    const named = next.filter(([k]) => k)
    onChange(named.length ? Object.fromEntries(named) : undefined)
  }
  return (
    <fieldset className="jr-flow-fieldset">
      <legend>{label}</legend>
      <p id={hintId} className="jr-flow-hint">{SECRET_HINT}</p>
      {rows.map(([k, v], i) => (
        <div key={i} className="jr-flow-pair">
          <input aria-label={`${label} ${i + 1} name`} placeholder="name" value={k} onChange={(e) => update(rows.map((r, j) => (j === i ? [e.target.value, r[1]] : r)))} />
          <input aria-label={`${label} ${i + 1} value`} placeholder="value" value={v} aria-invalid={!!byRow[i]} aria-describedby={byRow[i] ? `${hintId}-${i} ${hintId}` : hintId}
            onChange={(e) => update(rows.map((r, j) => (j === i ? [r[0], e.target.value] : r)))} />
          <button type="button" className="jr-icon" aria-label={`Remove ${label} ${i + 1}`} onClick={() => update(rows.filter((_, j) => j !== i))}><X size={12} /></button>
          {byRow[i] && <p id={`${hintId}-${i}`} className="jr-flow-error">{byRow[i]}</p>}
        </div>
      ))}
      <button type="button" className="jr-btn small" onClick={() => setRows([...rows, ['', '']])}><Plus size={10} /> Add</button>
      {rest && <p className="jr-flow-error">{rest}</p>}
    </fieldset>
  )
}

/** A list of rows with stable keys, so editing one does not move focus. */
export function useRows<T>(initial: () => T[], publish: (rows: T[]) => void) {
  const next = useRef(0)
  const [rows, setRows] = useState<{ id: number; row: T }[]>(() => initial().map((row) => ({ id: next.current++, row })))
  const commit = (list: { id: number; row: T }[]) => { setRows(list); publish(list.map((r) => r.row)) }
  return {
    rows,
    add: (row: T) => commit([...rows, { id: next.current++, row }]),
    set: (id: number, patch: Partial<T>) => commit(rows.map((r) => (r.id === id ? { id, row: { ...r.row, ...patch } } : r))),
    remove: (id: number) => commit(rows.filter((r) => r.id !== id)),
  }
}
