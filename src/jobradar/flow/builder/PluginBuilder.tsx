import { ArrowLeft, Download, Save } from 'lucide-react'
import { useCallback, useEffect, useMemo, useState } from 'react'
import { ErrorNote, toProblem, type ApiProblem } from '../common'
import type { FlowClient } from '../flowApi'
import { cleanConfig, defaultConfig, jsonFromText, jsonFromValue, validateConfig, type Config, type JsonSync } from '../flowLogic'
import type { CustomDefinition, CustomPlugin, Issue, TemplateId, TemplateInfo } from '../flowTypes'
import { SchemaForm } from '../SchemaForm'
import { TestPanel } from '../TestPanel'
import { bindingSignature, TEMPLATE_LABEL } from './builderLogic'
import { CommonForm } from './CommonForm'
import { BuilderContext } from './fields'
import { SpecForm } from './SpecForms'

interface Draft { template: TemplateId; sync: JsonSync; revision: number }

export function PluginBuilder({ client, plugin, notify, onBack }: {
  client: FlowClient; plugin: CustomPlugin | null; notify: (msg: string, isError?: boolean) => void; onBack: () => void
}) {
  const [saved, setSaved] = useState(plugin)
  const [templates, setTemplates] = useState<TemplateInfo[] | null>(null)
  const [draft, setDraft] = useState<Draft | null>(() => plugin ? { template: plugin.template, sync: jsonFromValue(plugin.definition), revision: 0 } : null)
  const [mode, setMode] = useState<'form' | 'json'>('form')
  const [invalid, setInvalidSet] = useState<ReadonlySet<string>>(new Set())
  const [issues, setIssues] = useState<Issue[]>([])
  const [error, setError] = useState<ApiProblem | null>(null)
  const [templateError, setTemplateError] = useState<ApiProblem | null>(null)
  const [retry, setRetry] = useState(0)
  const [busy, setBusy] = useState(false)
  const [config, setConfig] = useState<Config>(() => (plugin ? defaultConfig(plugin.definition.configSchema) : {}))
  const [secrets, setSecrets] = useState<Record<string, string | null>>({})

  useEffect(() => {
    if (plugin) return
    let cancelled = false
    client.listTemplates().then((t) => { if (!cancelled) { setTemplates(t); setTemplateError(null) } })
      .catch((e) => { if (!cancelled) setTemplateError(toProblem(e)) })
    return () => { cancelled = true }
  }, [client, plugin, retry])

  const setInvalid = useCallback((id: string, bad: boolean) => setInvalidSet((s) => {
    if (s.has(id) === bad) return s
    const next = new Set(s)
    if (bad) next.add(id)
    else next.delete(id)
    return next
  }), [])

  const template = draft?.template
  const value = draft?.sync.value
  const jsonError = draft?.sync.error ?? ''

  // Ask the server to check the definition half a second after the last change.
  useEffect(() => {
    if (!template || !value || jsonError) return
    let cancelled = false
    const timer = setTimeout(() => {
      client.validatePlugin(template, value).then((r) => { if (!cancelled) setIssues(r.issues) })
        .catch((e) => { if (!cancelled) setError(toProblem(e)) })
    }, 500)
    return () => { cancelled = true; clearTimeout(timer) }
  }, [client, template, value, jsonError])

  const context = useMemo(() => ({ issues, setInvalid }), [issues, setInvalid])
  const dirty = !!draft && (!saved || JSON.stringify(draft.sync.value) !== JSON.stringify(saved.definition)
    || !!draft.sync.error || Object.values(secrets).some((v) => v !== ''))

  const change = useCallback((next: CustomDefinition) => setDraft((d) => (d ? { ...d, sync: jsonFromValue(next) } : d)), [])

  function back() {
    if (draft && dirty && !window.confirm('Leave without saving this plugin?')) return
    onBack()
  }

  function pick(t: TemplateInfo) {
    setDraft({ template: t.template, sync: jsonFromValue(structuredClone(t.starter)), revision: 0 })
    setConfig(defaultConfig(t.starter.configSchema))
    setSecrets({})
    setIssues([])
  }

  const header = (title: string) => (
    <div className="jr-flow-row jr-flow-builder-head">
      <button type="button" className="jr-btn" onClick={back}><ArrowLeft size={12} /> Back to flow</button>
      <h3>{title}</h3>
    </div>
  )

  if (!draft) {
    return (
      <div className="jr-flow">
        {header('New plugin: pick a type')}
        <ErrorNote error={templateError} onRetry={() => setRetry((n) => n + 1)} />
        {!templates ? !templateError && <p className="jr-empty" aria-live="polite">Loading templates…</p> : (
          <div className="jr-flow-templates">
            {templates.map((t) => (
              <button key={t.template} type="button" className="jr-panel" onClick={() => pick(t)}>
                <b>{t.name}</b> <span className="jr-pill muted">{t.kind}</span>
                <span>{t.description}</span>
              </button>
            ))}
          </div>
        )}
      </div>
    )
  }

  const def = draft.sync.value
  const blocked = !!jsonError || invalid.size > 0
  const entered = Object.fromEntries(Object.entries(secrets).filter(([k, v]) => v !== '' && def.secrets.some((s) => s.name === k)))
  const testSecrets = Object.fromEntries(Object.entries(entered).filter((e): e is [string, string] => e[1] !== null))
  const configErrors = validateConfig(def.configSchema, config)
  const losesSecrets = !!saved && saved.secrets.some((s) => s.set) && bindingSignature(def) !== bindingSignature(saved.definition)

  async function save() {
    if (!draft) return
    setBusy(true)
    setError(null)
    try {
      const p = saved
        ? await client.updatePlugin(saved.id, def, Object.keys(entered).length ? entered : undefined)
        : await client.createPlugin(draft.template, def, Object.keys(testSecrets).length ? testSecrets : undefined)
      setSaved(p)
      setSecrets({})
      // The server may fill in defaults; show what it stored.
      setDraft({ template: p.template, sync: jsonFromValue(p.definition), revision: draft.revision + 1 })
      notify(`Plugin "${p.definition.name}" saved. Add it to a flow from the plugin list.`)
    } catch (e) { setError(toProblem(e)) } finally { setBusy(false) }
  }

  async function exportFile() {
    if (!saved) return
    setError(null)
    try {
      const doc = await client.exportPlugin(saved.id)
      const url = URL.createObjectURL(new Blob([JSON.stringify(doc, null, 2)], { type: 'application/json' }))
      const a = document.createElement('a')
      a.href = url
      a.download = `${saved.id}.json`
      a.click()
      URL.revokeObjectURL(url)
    } catch (e) { setError(toProblem(e)) }
  }

  return (
    <BuilderContext.Provider value={context}>
      <div className="jr-flow">
        {header(`${saved ? 'Edit' : 'New'} plugin: ${TEMPLATE_LABEL[draft.template]}`)}
        <ErrorNote error={error} />
        <div className="jr-flow-builder">
          <section className="jr-panel" aria-label="Plugin definition">
            <div className="jr-flow-row" role="group" aria-label="Editor">
              <button type="button" className="jr-btn small" aria-pressed={mode === 'form'} disabled={!!jsonError} title={jsonError ? 'Fix the JSON first' : undefined} onClick={() => setMode('form')}>Form</button>
              <button type="button" className="jr-btn small" aria-pressed={mode === 'json'} disabled={invalid.size > 0} title={invalid.size ? 'Fix the JSON field first' : undefined} onClick={() => setMode('json')}>JSON</button>
            </div>
            {mode === 'form' ? (
              <div key={draft.revision}>
                <CommonForm value={def} onChange={change} />
                <SpecForm template={draft.template} spec={def.spec} onChange={(spec) => change({ ...def, spec })} />
              </div>
            ) : (
              <label className="jr-field">
                <span>Definition (JSON)</span>
                <textarea className="jr-flow-code" spellCheck={false} rows={28} value={draft.sync.text} aria-invalid={!!jsonError}
                  onChange={(e) => { const text = e.target.value; setDraft((d) => (d ? { ...d, sync: jsonFromText(d.sync, text) } : d)) }} />
              </label>
            )}
            <div aria-live="polite">
              {jsonError && <p className="jr-banner bad">{jsonError}</p>}
              {!jsonError && issues.length > 0 && <div className="jr-banner warn"><ul className="jr-flow-issues">
                {issues.map((i, n) => <li key={n}><code>{i.path}</code> {i.message}</li>)}
              </ul></div>}
            </div>
          </section>

          <section className="jr-panel" aria-label="Test and save">
            <h3>Test</h3>
            <SchemaForm schema={def.configSchema} value={config} onChange={setConfig} errors={configErrors} />
            {def.secrets.filter((s) => s.name).map((s) => {
              const set = saved?.secrets.some((x) => x.name === s.name && x.set)
              const removing = secrets[s.name] === null
              return (
                <div key={s.name}>
                  <label className="jr-field">
                    <span>{s.label || s.name} <small>{removing ? 'will be removed on save' : set ? 'saved' : 'not set'}</small></span>
                    <input type="password" autoComplete="new-password" value={secrets[s.name] ?? ''} placeholder={set ? 'Type to replace' : ''}
                      onChange={(e) => setSecrets({ ...secrets, [s.name]: e.target.value })} />
                  </label>
                  {set && <button type="button" className="jr-link" onClick={() => setSecrets({ ...secrets, [s.name]: removing ? '' : null })}>{removing ? 'Keep it' : 'Remove'}</button>}
                </div>
              )
            })}
            {losesSecrets && <p className="jr-banner warn" role="alert">Saved secrets will be removed; enter them again. This happens when the URL, query, allowed hosts, method, headers, body, tool or tool arguments change.</p>}
            <TestPanel label="Run test" canSend={draft.template === 'webhook'}
              disabled={blocked ? 'Fix the JSON to test.' : Object.keys(configErrors).length ? 'Fix the settings above to test.' : undefined}
              run={(o) => client.testDraftPlugin({
                ...o, template: draft.template, definition: def, config: cleanConfig(config), id: saved?.id,
                secrets: Object.keys(testSecrets).length ? testSecrets : undefined,
              })} />
            <div className="jr-form-actions">
              <button type="button" className="jr-btn primary" disabled={busy || blocked || !dirty || !def.name.trim()} onClick={() => void save()}><Save size={12} /> {busy ? 'Saving…' : 'Save plugin'}</button>
              <button type="button" className="jr-btn" disabled={!saved || dirty} title={!saved || dirty ? 'Save first' : undefined} onClick={() => void exportFile()}><Download size={12} /> Export</button>
              {dirty && saved && <span className="jr-dim">Unsaved changes</span>}
            </div>
          </section>
        </div>
      </div>
    </BuilderContext.Provider>
  )
}
