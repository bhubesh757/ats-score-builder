import { useEffect, useMemo, useState } from 'react'
import { ArrowRight, ArrowUpRight, RefreshCw, ShieldCheck, X } from 'lucide-react'
import {
  ApiError, apiProviderModels, apiPutSettings, apiTestKey, savedKeys as keysOf,
  type KeyState, type ModelList, type Provider, type ProviderCatalog,
} from '../api/client'
import { saveLocalKey, saveSettings } from '../lib/storage'
import { filterModels, groupModels, keyHint, modelForProvider, providerOptionLabel, settingsUpdate } from '../lib/providers'

const CUSTOM = '__custom__'

/** Model lists already fetched this session, per provider (refresh button refetches). */
const modelCache = new Map<string, ModelList>()

export interface PrefsValue { provider: string; model: string; target: number }

interface Props {
  catalog: ProviderCatalog
  value: PrefsValue
  serverStore: boolean | null
  savedKeys: Record<string, KeyState>
  localKeys: Record<string, string>
  privacyNote: (providerLabel: string) => string
  onClose: () => void
  onSaved: (v: PrefsValue, message: string) => void
  onKeysChanged: (saved: Record<string, KeyState>, local: Record<string, string>) => void
  notify: (message: string, isError?: boolean) => void
}

const errText = (e: unknown) => (e instanceof ApiError ? e.message : 'Something went wrong. Please try again.')

export function Preferences({ catalog, value, serverStore, savedKeys, localKeys, privacyNote, onClose, onSaved, onKeysChanged, notify }: Props) {
  const [providerId, setProviderId] = useState(value.provider)
  const [model, setModel] = useState(value.model)
  const [custom, setCustom] = useState(false)
  const [target, setTarget] = useState(value.target)
  const [typedKey, setTypedKey] = useState('')
  const [filter, setFilter] = useState('')
  const [models, setModels] = useState<{ for: string; state: 'loading' | 'ready'; list: ModelList; note: string }>({ for: '', state: 'loading', list: { models: [], source: 'static' }, note: '' })
  const [keyTest, setKeyTest] = useState<{ state: '' | 'testing' | 'pass' | 'fail'; message: string }>({ state: '', message: '' })
  const [saving, setSaving] = useState(false)

  const provider: Provider = catalog.providers.find((p) => p.id === providerId) ?? catalog.providers[0]
  const localKey = localKeys[provider.id] ?? ''
  const saved = savedKeys[provider.id]
  const keyForRequests = () => typedKey.trim() || (serverStore ? undefined : localKey || undefined)

  async function loadModels(refresh = false) {
    const id = provider.id
    const cached = modelCache.get(id)
    if (cached && !refresh) { setModels({ for: id, state: 'ready', list: cached, note: '' }); return }
    setModels((m) => ({ ...m, for: id, state: 'loading', note: '' }))
    try {
      const list = await apiProviderModels(id, { apiKey: keyForRequests() })
      const usable = list.models.length ? list : { models: provider.models, source: 'static' as const }
      modelCache.set(id, usable)
      setModels((m) => (m.for === id ? { for: id, state: 'ready', list: usable, note: '' } : m))
    } catch (e) {
      const note = `Could not load the live list (${errText(e)}). Showing the default list.`
      setModels((m) => (m.for === id ? { for: id, state: 'ready', list: { models: provider.models, source: 'static' }, note } : m))
    }
  }

  useEffect(() => { void loadModels() }, [provider.id])

  // a saved model that is not in the list is shown as a custom id
  useEffect(() => {
    if (models.for === provider.id && models.state === 'ready' && model && !models.list.models.some((m) => m.id === model)) setCustom(true)
  }, [models, model, provider.id])

  function chooseProvider(id: string) {
    const next = catalog.providers.find((p) => p.id === id)
    if (!next) return
    setProviderId(id)
    setModel(modelForProvider(next, value))
    setCustom(false)
    setFilter('')
    setTypedKey('')
    setKeyTest({ state: '', message: '' })
  }

  const visible = useMemo(() => filterModels(models.list.models, filter, custom ? undefined : model), [models, filter, model, custom])
  const groups = useMemo(() => groupModels(visible), [visible])

  async function testKey() {
    setKeyTest({ state: 'testing', message: 'Testing with one small request…' })
    try {
      const r = await apiTestKey({ provider: provider.id, model: model.trim(), apiKey: keyForRequests() })
      const who = r.keySource === 'user' ? 'Your key' : r.keySource === 'saved' ? 'Your saved key' : 'The server key'
      setKeyTest({ state: 'pass', message: `Pass. ${who} works with ${r.model} (${r.latencyMs} ms).` })
    } catch (e) {
      setKeyTest({ state: 'fail', message: `Fail. ${errText(e)}` })
    }
  }

  async function removeKey() {
    if (serverStore) {
      try {
        const st = await apiPutSettings({ keys: { [provider.id]: '' } })
        onKeysChanged(keysOf(st), localKeys)
        notify(`Saved ${provider.label} key removed from the server.`)
      } catch (e) { notify(errText(e), true) }
    } else {
      saveLocalKey(provider.id, '')
      const { [provider.id]: _gone, ...rest } = localKeys
      onKeysChanged(savedKeys, rest)
      notify(`${provider.label} key removed from this browser.`)
    }
    setKeyTest({ state: '', message: '' })
  }

  async function save() {
    const m = model.trim()
    if (!m) { notify('Choose a model or type a model id.', true); return }
    const next = { provider: provider.id, model: m, target }
    setSaving(true)
    try {
      if (serverStore) {
        const st = await apiPutSettings(settingsUpdate({ ...next, typedKey }))
        saveSettings(next)
        saveLocalKey(provider.id, '') // the key lives on the server, encrypted; not in this browser
        const { [provider.id]: _gone, ...rest } = localKeys
        onKeysChanged(keysOf(st), rest)
        setTypedKey('')
        onSaved(next, typedKey.trim() ? `Saved. Your ${provider.label} key is stored encrypted on the server.` : 'Settings saved.')
      } else {
        saveSettings({ ...next, apiKey: typedKey.trim() ? typedKey : undefined })
        if (typedKey.trim()) onKeysChanged(savedKeys, { ...localKeys, [provider.id]: typedKey.trim() })
        setTypedKey('')
        onSaved(next, 'Settings saved in this browser.')
      }
    } catch (e) {
      notify(errText(e), true)
    } finally {
      setSaving(false)
    }
  }

  const hasSaved = !!saved?.hasKey || (!serverStore && !!localKey)
  const savedHint = saved?.hasKey ? saved.keyHint ?? '' : keyHint(localKey)
  const listNote = models.state === 'loading' ? 'loading…' : models.list.source === 'live' ? `live list · ${models.list.models.length} models` : 'default list'

  return (
    <div className="modal-backdrop" onClick={(event) => event.target === event.currentTarget && onClose()}>
      <section className="settings-modal prefs-modal" role="dialog" aria-modal="true" aria-labelledby="settings-title">
        <div className="modal-head">
          <div><div className="eyebrow"><span className="eyebrow-line" /> PREFERENCES</div><h2 id="settings-title">Make it yours.</h2><p>Choose the AI provider and model, and how your match report works.</p></div>
          <button className="icon-button" onClick={onClose} aria-label="Close settings"><X size={18} /></button>
        </div>

        <label className="modal-label">AI PROVIDER {catalog.source === 'builtin' && <span>built-in list (the server did not send one)</span>}
          <select value={provider.id} onChange={(e) => chooseProvider(e.target.value)}>
            {catalog.providers.map((p) => <option key={p.id} value={p.id}>{providerOptionLabel(p, savedKeys[p.id], serverStore ? undefined : localKeys[p.id])}</option>)}
          </select>
        </label>

        <div className="modal-label model-head">
          <label htmlFor="pref-model">MODEL</label>
          <span className={`model-source ${models.list.source}`}>{listNote}</span>
          <button type="button" className="text-button model-refresh" onClick={() => void loadModels(true)} disabled={models.state === 'loading'} aria-label={`Refresh ${provider.label} model list`} title="Refresh the model list"><RefreshCw size={11} /> Refresh</button>
        </div>
        {models.list.models.length > 10 && <input className="model-filter" type="search" value={filter} onChange={(e) => setFilter(e.target.value)} placeholder={`Filter ${models.list.models.length} models…`} aria-label="Filter models" />}
        <select id="pref-model" className="model-select" value={custom ? CUSTOM : model} onChange={(e) => {
          if (e.target.value === CUSTOM) { setCustom(true); return }
          setCustom(false)
          setModel(e.target.value)
        }}>
          {groups.map((g) => g.label
            ? <optgroup key={g.label} label={g.label}>{g.models.map((m) => <option key={m.id} value={m.id}>{m.label && m.label !== m.id ? `${m.label} (${m.id})` : m.id}</option>)}</optgroup>
            : g.models.map((m) => <option key={m.id} value={m.id}>{m.label && m.label !== m.id ? `${m.label} (${m.id})` : m.id}</option>))}
          {!visible.length && <option value="" disabled>No models match the filter</option>}
          <option value={CUSTOM}>Custom model id…</option>
        </select>
        {custom && <label className="modal-label">CUSTOM MODEL ID <span>{provider.id === 'openrouter' ? 'for example google/gemini-3.8-flash' : `as ${provider.label} names it`}</span><input value={model} onChange={(e) => setModel(e.target.value)} spellCheck={false} autoComplete="off" placeholder={provider.defaultModel} /></label>}
        {models.note && <p className="modal-hint">{models.note}</p>}

        {provider.needsKey ? <>
          <label className="modal-label">{provider.label.toUpperCase()} API KEY <span>{hasSaved ? `saved ${serverStore ? 'on the server' : 'in this browser'} (${savedHint || '…'}); paste a new one to replace it` : provider.serverKey ? 'optional: the server has its own key' : 'required for this provider'}</span>
            <input type="password" autoComplete="off" spellCheck={false} placeholder={hasSaved ? `Saved ${savedHint}` : provider.keyPrefix ? `${provider.keyPrefix}…` : 'Paste your API key'} value={typedKey} onChange={(e) => { setTypedKey(e.target.value); setKeyTest({ state: '', message: '' }) }} />
          </label>
          <div className="key-test-row">
            <button type="button" className="cancel-button" onClick={() => void testKey()} disabled={keyTest.state === 'testing'}>{keyTest.state === 'testing' ? 'Testing…' : 'Test key'}</button>
            {hasSaved && <button type="button" className="text-button" onClick={() => void removeKey()}>Remove saved key</button>}
            {provider.keyUrl && <a className="text-button key-link" href={provider.keyUrl} target="_blank" rel="noopener noreferrer">Get a key <ArrowUpRight size={11} /></a>}
          </div>
          {keyTest.message && <p className={`key-test ${keyTest.state}`} role="status">{keyTest.message}</p>}
          <p className="modal-hint">{serverStore ? 'On save, your key is stored encrypted on the server for this workspace and used only for your requests. It is never shown again.' : "Your key stays in this browser and is sent only to this app's server, which uses it for your request and does not store it."}</p>
        </> : <div className="key-test-row">
          <button type="button" className="cancel-button" onClick={() => void testKey()} disabled={keyTest.state === 'testing'}>{keyTest.state === 'testing' ? 'Testing…' : 'Test model'}</button>
          {keyTest.message && <span className={`key-test ${keyTest.state}`} role="status">{keyTest.message}</span>}
        </div>}

        <label className="modal-label">TARGET SCORE <div className="target-control"><input type="range" min="50" max="95" step="5" value={target} onChange={(e) => setTarget(Number(e.target.value))} aria-label="Target score" /><b>{target}</b></div></label>
        <div className="modal-privacy"><ShieldCheck size={16} /><span><b>Your resume stays yours.</b> {privacyNote(provider.label)}</span></div>
        <div className="modal-actions">
          <button className="cancel-button" onClick={onClose}>Cancel</button>
          <button className="save-button" onClick={() => void save()} disabled={saving}>{saving ? 'Saving…' : 'Save preferences'} <ArrowRight size={15} /></button>
        </div>
      </section>
    </div>
  )
}
