import { ChevronDown, ChevronUp, X } from 'lucide-react'
import { useEffect, useRef, type Dispatch, type KeyboardEvent } from 'react'
import { KIND_LABEL } from './Catalog'
import { groupInstances, type FlowAction, type KindMap } from './flowLogic'
import { KINDS, type PluginInfo, type PluginInstance } from './flowTypes'

/** The flow as sources, steps and outputs. Reorder with the arrow buttons, or Alt+Up / Alt+Down on a name. */
export function FlowEditor({ instances, plugins, kinds, selected, onSelect, dispatch, problems }: {
  instances: PluginInstance[]; plugins: PluginInfo[]; kinds: KindMap; selected: string | null
  onSelect: (id: string) => void; dispatch: Dispatch<FlowAction>; problems: Set<string>
}) {
  const groups = groupInstances(instances, kinds)
  const byId = new Map(plugins.map((p) => [p.id, p]))
  const refs = useRef(new Map<string, HTMLButtonElement>())
  const refocus = useRef<string | null>(null)

  // Moving a row can drop keyboard focus; put it back on the control that was used.
  useEffect(() => {
    const key = refocus.current
    if (!key) return
    refocus.current = null
    const el = refs.current.get(key)
    ;(el && !el.disabled ? el : refs.current.get(`${key.slice(0, key.lastIndexOf(':'))}:name`))?.focus()
  }, [instances])

  const ref = (key: string) => (el: HTMLButtonElement | null) => { if (el) refs.current.set(key, el); else refs.current.delete(key) }
  const move = (instanceId: string, delta: -1 | 1, control: string) => {
    refocus.current = `${instanceId}:${control}`
    dispatch({ type: 'move', instanceId, delta, kinds })
  }
  const onKey = (e: KeyboardEvent, id: string) => {
    if (!e.altKey || (e.key !== 'ArrowUp' && e.key !== 'ArrowDown')) return
    e.preventDefault()
    move(id, e.key === 'ArrowUp' ? -1 : 1, 'name')
  }

  return (
    <section className="jr-panel jr-flow-editor" aria-label="This flow">
      <h3>This flow</h3>
      {KINDS.map((kind) => (
        <div key={kind}>
          <h4>{KIND_LABEL[kind]}</h4>
          {!groups[kind].length && <p className="jr-dim">None. Add one from the plugin list.</p>}
          <ol className="jr-flow-list">
            {groups[kind].map((inst, i) => {
              const plugin = byId.get(inst.pluginId)
              const name = plugin?.name ?? inst.pluginId
              const id = inst.instanceId
              return (
                <li key={id} className={`${selected === id ? 'selected' : ''} ${inst.enabled ? '' : 'off'}`}>
                  <input type="checkbox" checked={inst.enabled} aria-label={`Turn ${name} on`}
                    onChange={(e) => dispatch({ type: 'toggle', instanceId: id, enabled: e.target.checked })} />
                  <button type="button" ref={ref(`${id}:name`)} className="jr-flow-name" aria-pressed={selected === id}
                    onClick={() => onSelect(id)} onKeyDown={(e) => onKey(e, id)}>
                    {name}
                    {!inst.enabled && <span className="jr-pill muted">off</span>}
                    {!plugin && <span className="jr-pill bad">missing</span>}
                    {problems.has(id) && <span className="jr-pill bad">check settings</span>}
                  </button>
                  <button type="button" ref={ref(`${id}:up`)} className="jr-icon" aria-label={`Move ${name} up`} disabled={i === 0} onClick={() => move(id, -1, 'up')}><ChevronUp size={13} /></button>
                  <button type="button" ref={ref(`${id}:down`)} className="jr-icon" aria-label={`Move ${name} down`} disabled={i === groups[kind].length - 1} onClick={() => move(id, 1, 'down')}><ChevronDown size={13} /></button>
                  <button type="button" className="jr-icon" aria-label={`Remove ${name}`} onClick={() => dispatch({ type: 'remove', instanceId: id })}><X size={13} /></button>
                </li>
              )
            })}
          </ol>
        </div>
      ))}
    </section>
  )
}
