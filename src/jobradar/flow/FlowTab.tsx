import { Play, Plus, Save, Trash2, TriangleAlert } from 'lucide-react'
import { useCallback, useEffect, useMemo, useReducer, useRef, useState } from 'react'
import type { JobRadarOptions } from '../api'
import { formatDateTime, formatHours, toggleHour } from '../format'
import { PluginBuilder } from './builder/PluginBuilder'
import { Catalog } from './Catalog'
import { ErrorNote, SecretField, toProblem, type ApiProblem } from './common'
import { createFlowClient } from './flowApi'
import { FlowEditor } from './FlowEditor'
import {
  changedElsewhere, cleanConfig, flowReducer, isFlowDirty, kindMap, MAX_INSTANCES, parseInstanceError, readImport,
  saveFlowChecked, savesNothing, validateConfig,
} from './flowLogic'
import type { CustomPlugin, FlowSummary, PluginInfo } from './flowTypes'
import { RunTimeline } from './RunTimeline'
import { SchemaForm } from './SchemaForm'
import { TestPanel } from './TestPanel'
import './flow.css'

export interface FlowTabProps {
  token: string
  notify: (msg: string, isError?: boolean) => void
  /** The tab is kept mounted while hidden, so unsaved edits survive a tab switch. */
  active: boolean
  activeRunId: number | null
  onDirtyChange: (dirty: boolean) => void
  onRunStarted: () => void
  /** The default flow holds the Filters and Schedule settings, so those must reload after it is saved. */
  onDefaultSaved: () => void
  baseUrl?: JobRadarOptions['baseUrl']
}

export function FlowTab({ token, notify, active, activeRunId, onDirtyChange, onRunStarted, onDefaultSaved, baseUrl }: FlowTabProps) {
  const client = useMemo(() => createFlowClient({ token, baseUrl }), [token, baseUrl])
  const [plugins, setPlugins] = useState<PluginInfo[]>([])
  const [flows, setFlows] = useState<FlowSummary[]>([])
  const [edit, dispatch] = useReducer(flowReducer, { saved: null, draft: null })
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState<ApiProblem | null>(null)
  const [error, setError] = useState<ApiProblem | null>(null)
  const [busy, setBusy] = useState('')
  const [selected, setSelected] = useState<string | null>(null)
  const [builder, setBuilder] = useState<{ plugin: CustomPlugin | null } | null>(null)
  const [newName, setNewName] = useState<string | null>(null)
  const [runId, setRunId] = useState<number | null>(null)
  const [runsVersion, setRunsVersion] = useState(0)

  const { draft } = edit
  const dirty = isFlowDirty(edit)
  const dirtyRef = useRef(dirty)
  const draftIdRef = useRef<string | null>(null)
  dirtyRef.current = dirty
  draftIdRef.current = draft?.id ?? null

  useEffect(() => { onDirtyChange(dirty) }, [dirty, onDirtyChange])

  const open = useCallback((flow: FlowSummary | null) => {
    dispatch({ type: 'load', flow })
    setSelected(null)
    setError(null)
    setRunId(flow?.lastRun?.id ?? null)
  }, [])

  /** Reloads plugins and flows. Unsaved flow edits are kept. */
  const load = useCallback(async (preferId?: string) => {
    setLoading(true)
    try {
      const [p, f] = await Promise.all([client.listPlugins(), client.listFlows()])
      setPlugins(p)
      setFlows(f)
      setLoadError(null)
      if (!dirtyRef.current) {
        const id = preferId ?? draftIdRef.current
        const next = f.find((x) => x.id === id) ?? f.find((x) => x.isDefault) ?? f[0] ?? null
        dispatch({ type: 'load', flow: next })
        if (next && next.id !== draftIdRef.current) setRunId(next.lastRun?.id ?? null)
      }
    } catch (e) { setLoadError(toProblem(e)) } finally { setLoading(false) }
  }, [client])

  useEffect(() => { if (active) void load() }, [active, load])

  // Pick up the run the scheduler or the page header started, and its result.
  const seenRun = useRef(activeRunId)
  useEffect(() => {
    if (seenRun.current === activeRunId) return
    seenRun.current = activeRunId
    setRunsVersion((v) => v + 1)
    if (active) void load()
  }, [activeRunId, active, load])

  const kinds = useMemo(() => kindMap(plugins), [plugins])
  const byId = useMemo(() => new Map(plugins.map((p) => [p.id, p])), [plugins])
  const problems = useMemo(() => {
    const out = new Map<string, Record<string, string>>()
    for (const i of draft?.instances ?? []) {
      const p = byId.get(i.pluginId)
      const errs = p && i.enabled ? validateConfig(p.configSchema, i.config) : {}
      if (Object.keys(errs).length) out.set(i.instanceId, errs)
    }
    const server = error && parseInstanceError(error.message)
    if (server) out.set(server.instanceId, { ...out.get(server.instanceId), [server.field]: server.rule })
    return out
  }, [draft, byId, error])

  async function act(name: string, fn: () => Promise<void>) {
    setBusy(name)
    setError(null)
    try { await fn() } catch (e) { setError(toProblem(e)) } finally { setBusy('') }
  }

  const save = (overwrite = false) => act('save', async () => {
    if (!draft || !edit.saved) return
    const { flow, conflict } = await saveFlowChecked(client, edit.saved, draft, overwrite)
    const stored = flow ?? conflict
    setFlows((list) => list.map((f) => (f.id === stored.id ? { ...f, ...stored } : f)))
    if (!flow) return // the warning below the toolbar asks what to do
    dispatch({ type: 'load', flow })
    dirtyRef.current = false
    notify(`Flow "${flow.name}" saved.`)
    if (flow.isDefault) onDefaultSaved()
    await load(flow.id)
  })

  const runFlow = () => act('run', async () => {
    if (!draft) return
    const r = await client.runFlow(draft.id)
    setRunId(r.runId)
    setRunsVersion((v) => v + 1)
    notify(`Run #${r.runId} started.`)
    onRunStarted()
  })

  const createFlow = () => act('create', async () => {
    const flow = await client.createFlow({ name: (newName ?? '').trim() })
    setNewName(null)
    dirtyRef.current = false
    draftIdRef.current = null
    dispatch({ type: 'load', flow })
    setSelected(null)
    setRunId(null)
    await load(flow.id)
  })

  const deleteFlow = () => act('delete', async () => {
    if (!draft || !window.confirm(`Delete the flow "${draft.name}"? Jobs it saved stay in the list.`)) return
    await client.deleteFlow(draft.id)
    dirtyRef.current = false
    open(null)
    draftIdRef.current = null
    notify('Flow deleted.')
    await load()
  })

  function switchFlow(id: string) {
    if (dirty && !window.confirm('Discard the unsaved changes to this flow?')) return
    open(flows.find((f) => f.id === id) ?? null)
  }

  const editPlugin = (p: PluginInfo) => act('plugin', async () => { setBuilder({ plugin: await client.getCustomPlugin(p.id) }) })

  const deletePlugin = (p: PluginInfo) => act('plugin', async () => {
    if (!window.confirm(`Delete the plugin "${p.name}"?`)) return
    await client.deletePlugin(p.id)
    notify(`Plugin "${p.name}" deleted.`)
    await load()
  })

  const importPlugin = (file: File) => act('plugin', async () => {
    const doc = readImport(await file.text())
    if (typeof doc === 'string') { setError({ kind: 'bad_request', message: doc }); return }
    const created = await client.importPlugin(doc)
    notify(`Imported "${created.definition.name}". Secrets are not part of a file, so enter them again.`)
    await load()
  })

  if (builder) {
    return <PluginBuilder client={client} plugin={builder.plugin} notify={notify}
      onBack={() => { setBuilder(null); void load() }} />
  }

  if (!draft) {
    return (
      <div className="jr-flow">
        <ErrorNote error={loadError} onRetry={() => void load()} />
        {!loadError && <p className="jr-empty" aria-live="polite">{loading ? 'Loading flows…' : 'No flows yet.'}</p>}
      </div>
    )
  }

  const instance = draft.instances.find((i) => i.instanceId === selected) ?? null
  const plugin = instance ? byId.get(instance.pluginId) : undefined
  const summary = flows.find((f) => f.id === draft.id)
  // `flows` is read again whenever this tab is shown, and before every save.
  const conflict = dirty && edit.saved && summary && changedElsewhere(edit.saved, summary) ? summary : null
  const running = activeRunId !== null
  const invalid = problems.size > 0 && !(error && parseInstanceError(error.message))
  const schedule = draft.schedule

  const saveSecret = async (name: string, value: string | null): Promise<boolean> => {
    if (!plugin) return false
    let ok = false
    await act('secret', async () => {
      const updated = await client.savePluginSecrets(plugin.id, { [name]: value })
      setPlugins((list) => list.map((p) => (p.id === updated.id ? updated : p)))
      notify(value === null ? 'Secret removed.' : 'Secret saved.')
      ok = true
    })
    return ok
  }

  return (
    <div className="jr-flow">
      <div className="jr-panel jr-flow-bar">
        <label className="jr-field inline"><span>Flow</span>
          <select value={draft.id} onChange={(e) => switchFlow(e.target.value)}>
            {flows.map((f) => <option key={f.id} value={f.id}>{f.name}{f.isDefault ? ' (main)' : ''}</option>)}
          </select>
        </label>
        <label className="jr-field inline"><span>Name</span>
          <input value={draft.name} maxLength={60} onChange={(e) => dispatch({ type: 'patch', patch: { name: e.target.value } })} />
        </label>
        {newName === null ? <button type="button" className="jr-btn" onClick={() => setNewName('')}><Plus size={12} /> New flow</button> : (
          <form className="jr-flow-row" onSubmit={(e) => { e.preventDefault(); if (newName.trim()) void createFlow() }}>
            <label className="jr-field inline"><span>New flow name</span><input autoFocus value={newName} maxLength={60} onChange={(e) => setNewName(e.target.value)} /></label>
            <button type="submit" className="jr-btn primary" disabled={!newName.trim() || !!busy || dirty} title={dirty ? 'Save this flow first' : undefined}>Create</button>
            <button type="button" className="jr-link" onClick={() => setNewName(null)}>Cancel</button>
          </form>
        )}
        <button type="button" className="jr-btn" disabled={draft.isDefault || running || !!busy} title={draft.isDefault ? 'The main flow cannot be deleted' : undefined} onClick={() => void deleteFlow()}><Trash2 size={12} /> Delete</button>
        <div className="jr-flow-actions">
          {dirty && <span className="jr-dim">Unsaved changes<i className="jr-dot" /></span>}
          <button type="button" className="jr-btn" disabled={!dirty || !draft.name.trim() || invalid || !!busy || !!conflict} title={conflict ? 'Choose reload or overwrite below' : undefined} onClick={() => void save()}><Save size={12} /> {busy === 'save' ? 'Saving…' : 'Save'}</button>
          <button type="button" className="jr-btn primary" disabled={dirty || running || !!busy} title={dirty ? 'Save your changes first' : running ? 'A run is in progress' : undefined}
            onClick={() => void runFlow()}><Play size={12} /> {running ? 'A run is active…' : busy === 'run' ? 'Starting…' : 'Run flow now'}</button>
        </div>
      </div>

      <details className="jr-panel jr-flow-schedule">
        <summary>
          Schedule: {schedule.enabled ? `${formatHours(schedule.hours)} (${schedule.timezone})` : 'off'}
          {summary?.nextRunAt && !dirty && <span className="jr-dim"> · next {formatDateTime(summary.nextRunAt)}</span>}
        </summary>
        <label className="jr-check"><input type="checkbox" checked={schedule.enabled} onChange={(e) => dispatch({ type: 'patch', patch: { schedule: { ...schedule, enabled: e.target.checked } } })} /> Run this flow on a schedule</label>
        <div className="jr-hours" role="group" aria-label="Run hours">
          {Array.from({ length: 24 }, (_, h) => (
            <label key={h} className={schedule.hours.includes(h) ? 'on' : ''}>
              <input type="checkbox" checked={schedule.hours.includes(h)} onChange={() => dispatch({ type: 'patch', patch: { schedule: { ...schedule, hours: toggleHour(schedule.hours, h) } } })} />
              {String(h).padStart(2, '0')}
            </label>
          ))}
        </div>
        <div className="jr-grid">
          <label className="jr-field"><span>Time zone</span>
            <input value={schedule.timezone} onChange={(e) => dispatch({ type: 'patch', patch: { schedule: { ...schedule, timezone: e.target.value } } })} />
          </label>
          <label className="jr-field"><span>Max model calls per run</span>
            <input type="number" min={0} value={draft.llm.maxCallsPerRun} onChange={(e) => dispatch({ type: 'patch', patch: { llm: { maxCallsPerRun: Math.max(0, Math.trunc(Number(e.target.value) || 0)) } } })} />
          </label>
        </div>
      </details>

      <ErrorNote error={loadError} onRetry={() => void load()} />
      <ErrorNote error={error} />
      {conflict && <div className="jr-banner warn" role="alert">
        <TriangleAlert size={13} />
        <span>This flow changed elsewhere (for example in Filters or Schedule &amp; sources), reload or overwrite? Reload drops your unsaved edits here. Overwrite replaces the newer changes with what is on this page.</span>
        <button type="button" className="jr-btn small" disabled={!!busy} onClick={() => open(conflict)}>Reload</button>
        <button type="button" className="jr-btn small" disabled={!draft.name.trim() || invalid || !!busy} onClick={() => void save(true)}>Overwrite</button>
      </div>}
      {savesNothing(draft) && <p className="jr-banner warn"><TriangleAlert size={13} /> Jobs from this flow are not saved. Add the Store output, or turn it on, to see them in Jobs.</p>}

      <div className="jr-flow-columns">
        <Catalog plugins={plugins} full={draft.instances.length >= MAX_INSTANCES}
          onAdd={(p) => { dispatch({ type: 'add', plugin: p, kinds }); notify(`Added ${p.name} to the flow. Save to keep it.`) }}
          onNew={() => setBuilder({ plugin: null })} onImport={(f) => void importPlugin(f)}
          onEdit={(p) => void editPlugin(p)} onDelete={(p) => void deletePlugin(p)} />
        <FlowEditor instances={draft.instances} plugins={plugins} kinds={kinds} selected={selected} onSelect={setSelected}
          dispatch={dispatch} problems={new Set(problems.keys())} />
        <section className="jr-panel jr-flow-settings" aria-label="Plugin settings">
          {!instance ? <><h3>Settings</h3><p className="jr-dim">Pick a plugin in this flow to change its settings and test it.</p></> : <>
            <h3>Settings: {plugin?.name ?? instance.pluginId}</h3>
            {!plugin ? <p className="jr-banner bad">This plugin no longer exists. Remove it from the flow.</p> : <>
              <p className="jr-flow-hint">{plugin.description}</p>
              <SchemaForm key={`${draft.id}:${instance.instanceId}`} schema={plugin.configSchema} value={instance.config} errors={problems.get(instance.instanceId)}
                onChange={(config) => { setError(null); dispatch({ type: 'config', instanceId: instance.instanceId, config }) }} />
              {plugin.secrets.length > 0 && <>
                <h4>Secrets</h4>
                {plugin.origin === 'builtin'
                  ? plugin.secrets.map((s) => <SecretField key={`${plugin.id}.${s.name}`} secret={s} busy={busy === 'secret'} onSave={(v) => saveSecret(s.name, v)} />)
                  : <>
                    {plugin.secrets.map((s) => <p key={s.name}>{s.label}: <span className={`jr-pill ${s.set ? 'good' : 'warn'}`}>{s.set ? 'saved' : 'not set'}</span></p>)}
                    <button type="button" className="jr-link" onClick={() => void editPlugin(plugin)}>Change secrets in the plugin editor</button>
                  </>}
              </>}
              <TestPanel key={`test:${draft.id}:${instance.instanceId}`} attribution={plugin.attribution}
                canSend={plugin.origin === 'custom' && plugin.kind === 'output'}
                disabled={Object.keys(problems.get(instance.instanceId) ?? {}).length ? 'Fix the settings above to test.' : undefined}
                run={(o) => {
                  const body = { ...o, config: cleanConfig(instance.config) }
                  return plugin.origin === 'custom' ? client.testCustomPlugin(plugin.id, body) : client.testPlugin(plugin.id, body)
                }} />
            </>}
          </>}
        </section>
      </div>

      <RunTimeline key={draft.id} client={client} flowId={draft.id} runId={runId} onSelect={setRunId} version={runsVersion} />
    </div>
  )
}

export default FlowTab
