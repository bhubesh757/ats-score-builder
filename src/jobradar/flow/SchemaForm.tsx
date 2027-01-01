import { Plus, X } from 'lucide-react'
import { useId, useState } from 'react'
import { effectiveValue, isRecord, parseItems, widgetFor, type Config } from './flowLogic'
import type { ConfigProp, ConfigSchema } from './flowTypes'

/** A form for the configSchema subset of FLOW-SPEC 1.3. Field order follows property order. */
export function SchemaForm({ schema, value, onChange, errors = {} }: {
  schema: ConfigSchema; value: Config; onChange: (next: Config) => void; errors?: Record<string, string>
}) {
  const entries = Object.entries(schema.properties)
  if (!entries.length) return <p className="jr-dim">No settings.</p>
  return (
    <div className="jr-flow-form">
      {entries.map(([key, prop]) => (
        <Field key={key} name={key} prop={prop} required={!!schema.required?.includes(key)} error={errors[key]}
          value={effectiveValue(key, prop, value)} onChange={(v) => onChange({ ...value, [key]: v })} />
      ))}
    </div>
  )
}

interface FieldProps {
  name: string; prop: ConfigProp; value: unknown; onChange: (v: unknown) => void; required: boolean; error?: string
}

function Field({ name, prop, value, onChange, required, error }: FieldProps) {
  const id = useId()
  const widget = widgetFor(prop)
  const label = `${prop.title || name}${required ? ' *' : ''}`
  const help = `${id}-help`
  const aria = { 'aria-invalid': !!error, 'aria-describedby': error || prop.description ? help : undefined, 'aria-required': required }
  const notes = (error || prop.description) && <p id={help} className={error ? 'jr-flow-error' : 'jr-flow-hint'}>{error || prop.description}</p>

  if (widget === 'checkbox') {
    return (
      <div>
        <label className="jr-check"><input type="checkbox" checked={value === true} onChange={(e) => onChange(e.target.checked)} {...aria} /> {label}</label>
        {notes}
      </div>
    )
  }
  if (widget === 'checks') {
    const picked = Array.isArray(value) ? value.map(String) : []
    return (
      <fieldset className="jr-flow-fieldset" aria-describedby={aria['aria-describedby']}>
        <legend>{label}</legend>
        {prop.items!.enum!.map((opt) => (
          <label key={opt} className="jr-check"><input type="checkbox" checked={picked.includes(opt)}
            onChange={(e) => onChange(e.target.checked ? [...picked, opt] : picked.filter((x) => x !== opt))} /> {opt}</label>
        ))}
        {notes}
      </fieldset>
    )
  }
  if (widget === 'rows') return <Rows label={label} prop={prop} value={value} onChange={onChange} notes={notes} />
  return (
    <div className="jr-field">
      <label htmlFor={id}><span>{label}</span></label>
      {widget === 'select' ? (
        <select id={id} value={String(value ?? '')} {...aria}
          onChange={(e) => onChange(prop.enum!.find((o) => String(o) === e.target.value) ?? null)}>
          {(value === undefined || value === null || value === '') && <option value="">Choose…</option>}
          {prop.enum!.map((o) => <option key={o} value={String(o)}>{o}</option>)}
        </select>
      ) : widget === 'number' ? (
        <input id={id} type="number" min={prop.minimum} max={prop.maximum} step={prop.type === 'integer' ? 1 : 'any'}
          value={typeof value === 'number' ? value : ''} placeholder={prop.default === undefined ? '' : String(prop.default)} {...aria}
          onChange={(e) => onChange(e.target.value === '' ? null : Number(e.target.value))} />
      ) : widget === 'list' ? (
        <ListInput id={id} value={value} onChange={onChange} aria={aria} />
      ) : widget === 'textarea' ? (
        <textarea id={id} rows={4} maxLength={prop.maxLength} value={typeof value === 'string' ? value : ''} {...aria} onChange={(e) => onChange(e.target.value)} />
      ) : (
        <input id={id} type={prop.format === 'uri' ? 'url' : 'text'} maxLength={prop.maxLength} value={typeof value === 'string' ? value : ''} {...aria}
          onChange={(e) => onChange(e.target.value)} />
      )}
      {notes}
    </div>
  )
}

/** Comma or newline separated list; keeps what is being typed. */
export function ListInput({ id, value, onChange, aria = {}, placeholder = 'One per line, or separated by commas' }: {
  id?: string; value: unknown; onChange: (v: string[]) => void; aria?: object; placeholder?: string
}) {
  const [text, setText] = useState(() => (Array.isArray(value) ? value.join(', ') : ''))
  const same = JSON.stringify(parseItems(text)) === JSON.stringify(Array.isArray(value) ? value : [])
  const shown = same ? text : Array.isArray(value) ? value.join(', ') : ''
  return <textarea id={id} rows={2} value={shown} placeholder={placeholder} {...aria}
    onChange={(e) => { setText(e.target.value); onChange(parseItems(e.target.value)) }} />
}

function Rows({ label, prop, value, onChange, notes }: {
  label: string; prop: ConfigProp; value: unknown; onChange: (v: unknown) => void; notes: React.ReactNode
}) {
  const rows = (Array.isArray(value) ? value : []).map((r) => (isRecord(r) ? r : {}))
  const columns = Object.entries(prop.items?.properties ?? {})
  const full = prop.maxItems !== undefined && rows.length >= prop.maxItems
  const set = (i: number, key: string, v: unknown) => onChange(rows.map((r, j) => (j === i ? { ...r, [key]: v } : r)))
  return (
    <fieldset className="jr-flow-fieldset">
      <legend>{label}</legend>
      {rows.map((row, i) => (
        <div key={i} className="jr-flow-group">
          {columns.map(([key, col]) => col.type === 'boolean' ? (
            <label key={key} className="jr-check"><input type="checkbox" checked={row[key] === true} onChange={(e) => set(i, key, e.target.checked)} /> {col.title || key}</label>
          ) : (
            <label key={key} className="jr-field">
              <span>{col.title || key}{prop.items?.required?.includes(key) ? ' *' : ''}</span>
              <input value={typeof row[key] === 'string' ? row[key] : ''} onChange={(e) => set(i, key, e.target.value)} />
            </label>
          ))}
          <button type="button" className="jr-link" onClick={() => onChange(rows.filter((_, j) => j !== i))}><X size={10} /> Remove row {i + 1}</button>
        </div>
      ))}
      <button type="button" className="jr-btn small" disabled={full} onClick={() => onChange([...rows, {}])}><Plus size={10} /> Add row</button>
      {notes}
    </fieldset>
  )
}
