import { Pencil, Plus, Trash2, Upload } from 'lucide-react'
import { useState } from 'react'
import { catalogGroups } from './flowLogic'
import type { Kind, PluginInfo } from './flowTypes'

export const KIND_LABEL: Record<Kind, string> = { source: 'Sources', step: 'Steps', output: 'Outputs' }

export function Catalog({ plugins, onAdd, full, onNew, onImport, onEdit, onDelete }: {
  plugins: PluginInfo[]; onAdd: (p: PluginInfo) => void; full: boolean; onNew: () => void
  onImport: (file: File) => void; onEdit: (p: PluginInfo) => void; onDelete: (p: PluginInfo) => void
}) {
  const [query, setQuery] = useState('')
  const groups = catalogGroups(plugins, query)
  return (
    <section className="jr-panel jr-flow-catalog" aria-label="Plugin catalog">
      <h3>Plugins</h3>
      <label className="jr-field">
        <span className="sr-only">Search plugins</span>
        <input type="search" value={query} placeholder="Search plugins" onChange={(e) => setQuery(e.target.value)} />
      </label>
      <div className="jr-flow-scroll">
        {groups.map(({ origin, kinds }) => (
          <div key={origin}>
            <h4>{origin === 'builtin' ? 'Built-in' : 'My plugins'}</h4>
            {!kinds.length && <p className="jr-dim">{query ? 'No matches.' : origin === 'custom' ? 'None yet. Create one below.' : 'No plugins.'}</p>}
            {kinds.map(({ kind, items }) => (
              <div key={kind}>
                <h5>{KIND_LABEL[kind]}</h5>
                <ul className="jr-flow-list">
                  {items.map((p) => (
                    <li key={p.id}>
                      <div>
                        <b>{p.name}</b> {p.experimental && <span className="jr-pill warn">experimental</span>}
                        <small>{p.description}</small>
                      </div>
                      {origin === 'custom' && <>
                        <button type="button" className="jr-icon" aria-label={`Edit ${p.name}`} title="Edit" onClick={() => onEdit(p)}><Pencil size={12} /></button>
                        <button type="button" className="jr-icon" aria-label={`Delete ${p.name}`} title="Delete" onClick={() => onDelete(p)}><Trash2 size={12} /></button>
                      </>}
                      <button type="button" className="jr-icon" aria-label={`Add ${p.name} to this flow`} title="Add to flow" disabled={full} onClick={() => onAdd(p)}><Plus size={14} /></button>
                    </li>
                  ))}
                </ul>
              </div>
            ))}
          </div>
        ))}
      </div>
      <div className="jr-flow-row">
        <button type="button" className="jr-btn primary" onClick={onNew}><Plus size={12} /> New plugin</button>
        <label className="jr-btn jr-flow-file"><Upload size={12} /> Import
          <input type="file" accept="application/json,.json" aria-label="Import a plugin file"
            onChange={(e) => { const f = e.target.files?.[0]; if (f) onImport(f); e.target.value = '' }} />
        </label>
      </div>
    </section>
  )
}
