/* Name, description, settings fields, secrets and hosts: the parts every template shares. */
import { Plus, X } from 'lucide-react'
import { useContext } from 'react'
import { isRecord, parseItems } from '../flowLogic'
import type { ConfigProp, CustomDefinition, DefinitionSecret } from '../flowTypes'
import { BuilderContext, List, Text, useRows } from './fields'
import { issuesAt, put } from './builderLogic'

type Change = (next: CustomDefinition) => void
type Row = { key: string; prop: ConfigProp; required: boolean }

const TYPES: [string, string][] = [['string', 'text'], ['integer', 'whole number'], ['number', 'number'], ['boolean', 'yes/no'], ['array', 'list']]

function parseDefault(type: ConfigProp['type'], text: string): unknown {
  if (type === 'array') return text.trim() ? parseItems(text) : undefined
  if (type === 'integer' || type === 'number') return text === '' || !Number.isFinite(Number(text)) ? undefined : Number(text)
  return text || undefined
}

function SettingFields({ value, onChange }: { value: CustomDefinition; onChange: Change }) {
  const { issues } = useContext(BuilderContext)
  const schema = value.configSchema
  const { rows, add, set, remove } = useRows<Row>(
    () => Object.entries(schema.properties).map(([key, prop]) => ({ key, prop, required: !!schema.required?.includes(key) })),
    (list) => {
      const named = list.filter((r) => r.key)
      const required = named.filter((r) => r.required).map((r) => r.key)
      onChange({ ...value, configSchema: put({ ...schema, properties: Object.fromEntries(named.map((r) => [r.key, r.prop])) }, 'required', required.length ? required : undefined) })
    },
  )
  const keys = rows.map((r) => r.row.key)
  const error = issuesAt(issues, 'configSchema')
  return (
    <fieldset className="jr-flow-fieldset">
      <legend>Settings fields</legend>
      <p className="jr-flow-hint">Settings someone can change in a flow. Use them as {'{{config.key}}'}.</p>
      {rows.map(({ id, row }, i) => {
        const n = `Field ${i + 1}`
        const d = row.prop.default
        return (
          <div key={id} className="jr-flow-pair wide">
            <input aria-label={`${n} key`} placeholder="key" value={row.key} onChange={(e) => set(id, { key: e.target.value.trim() })} />
            <select aria-label={`${n} type`} value={row.prop.type} onChange={(e) => {
              const type = e.target.value as ConfigProp['type']
              set(id, { prop: { type, ...(row.prop.title ? { title: row.prop.title } : {}), ...(type === 'array' ? { items: { type: 'string' } } : {}) } })
            }}>{TYPES.map(([v, t]) => <option key={v} value={v}>{t}</option>)}</select>
            <input aria-label={`${n} title`} placeholder="title" value={row.prop.title ?? ''} onChange={(e) => set(id, { prop: put({ ...row.prop }, 'title', e.target.value || undefined) })} />
            {row.prop.type === 'boolean'
              ? <label className="jr-check"><input type="checkbox" checked={d === true} onChange={(e) => set(id, { prop: { ...row.prop, default: e.target.checked } })} /> default on</label>
              : <input aria-label={`${n} default`} placeholder="default" defaultValue={Array.isArray(d) ? d.join(', ') : isRecord(d) ? '' : String(d ?? '')}
                onChange={(e) => set(id, { prop: put({ ...row.prop }, 'default', parseDefault(row.prop.type, e.target.value)) })} />}
            <label className="jr-check"><input type="checkbox" checked={row.required} onChange={(e) => set(id, { required: e.target.checked })} /> required</label>
            <button type="button" className="jr-icon" aria-label={`Remove ${n}`} onClick={() => remove(id)}><X size={12} /></button>
            {row.key && keys.indexOf(row.key) !== i && <p className="jr-flow-error">Two fields have the key "{row.key}".</p>}
          </div>
        )
      })}
      <button type="button" className="jr-btn small" onClick={() => add({ key: '', prop: { type: 'string' }, required: false })}><Plus size={10} /> Add field</button>
      {error && <p className="jr-flow-error">{error}</p>}
    </fieldset>
  )
}

function SecretFields({ value, onChange }: { value: CustomDefinition; onChange: Change }) {
  const { issues } = useContext(BuilderContext)
  const { rows, add, set, remove } = useRows<DefinitionSecret>(() => value.secrets, (secrets) => onChange({ ...value, secrets }))
  const error = issuesAt(issues, 'secrets')
  return (
    <fieldset className="jr-flow-fieldset">
      <legend>Secrets</legend>
      <p className="jr-flow-hint">API keys and tokens. Use them as {'{{secrets.name}}'}; the values are entered in the Test panel.</p>
      {rows.map(({ id, row }, i) => (
        <div key={id} className="jr-flow-pair wide">
          <input aria-label={`Secret ${i + 1} name`} placeholder="name" value={row.name} onChange={(e) => set(id, { name: e.target.value.trim() })} />
          <input aria-label={`Secret ${i + 1} label`} placeholder="label" value={row.label} onChange={(e) => set(id, { label: e.target.value })} />
          <label className="jr-check"><input type="checkbox" checked={row.required} onChange={(e) => set(id, { required: e.target.checked })} /> required</label>
          <button type="button" className="jr-icon" aria-label={`Remove secret ${i + 1}`} onClick={() => remove(id)}><X size={12} /></button>
        </div>
      ))}
      <button type="button" className="jr-btn small" disabled={rows.length >= 10} onClick={() => add({ name: '', label: '', required: true })}><Plus size={10} /> Add secret</button>
      {error && <p className="jr-flow-error">{error}</p>}
    </fieldset>
  )
}

export function CommonForm({ value, onChange }: { value: CustomDefinition; onChange: Change }) {
  return <>
    <div className="jr-grid">
      <Text label="Name" path="name" value={value.name} onChange={(name) => onChange({ ...value, name })} />
      <Text label="Description" path="description" value={value.description} onChange={(description) => onChange({ ...value, description })} />
    </div>
    <SettingFields value={value} onChange={onChange} />
    <SecretFields value={value} onChange={onChange} />
    <List label="Allowed hosts" path="allowedHosts" value={value.allowedHosts} onChange={(allowedHosts) => onChange({ ...value, allowedHosts })}
      hint="Only needed when a URL is a secret. Hosts written in URLs are allowed already." />
  </>
}
