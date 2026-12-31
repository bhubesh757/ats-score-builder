import type { KeyState, ModelOption, Provider, SettingsUpdate } from '../api/client'

const VENDORS: Record<string, string> = {
  google: 'Google', anthropic: 'Anthropic', openai: 'OpenAI', 'meta-llama': 'Meta Llama', mistralai: 'Mistral',
  'x-ai': 'xAI', deepseek: 'DeepSeek', qwen: 'Qwen', cohere: 'Cohere', microsoft: 'Microsoft', nvidia: 'NVIDIA',
  amazon: 'Amazon', perplexity: 'Perplexity', moonshotai: 'Moonshot AI', 'z-ai': 'Z.ai', minimax: 'MiniMax',
}

export const vendorLabel = (prefix: string) =>
  VENDORS[prefix] ?? prefix.split(/[-_]/).map((w) => w.charAt(0).toUpperCase() + w.slice(1)).join(' ')

export interface ModelGroup { label: string; models: ModelOption[] }

/** Groups "vendor/model" ids (OpenRouter, Together) by vendor; plain ids stay in one unnamed group. */
export function groupModels(models: ModelOption[]): ModelGroup[] {
  if (!models.some((m) => m.id.includes('/'))) return [{ label: '', models }]
  const groups = new Map<string, ModelOption[]>()
  for (const m of models) {
    const prefix = m.id.includes('/') ? m.id.slice(0, m.id.indexOf('/')) : ''
    const label = prefix ? vendorLabel(prefix) : 'Other'
    groups.set(label, [...(groups.get(label) ?? []), m])
  }
  return [...groups].map(([label, ms]) => ({ label, models: ms }))
}

/** Case-insensitive filter on id and label; the selected model always stays visible. */
export function filterModels(models: ModelOption[], query: string, keep?: string): ModelOption[] {
  const q = query.trim().toLowerCase()
  if (!q) return models
  return models.filter((m) => m.id === keep || m.id.toLowerCase().includes(q) || m.label.toLowerCase().includes(q))
}

/** The model to select after switching to `provider`: the saved one when it belongs there, else its default. */
export function modelForProvider(provider: Provider, saved: { provider?: string | null; model?: string | null }): string {
  if (saved.provider === provider.id && saved.model) return saved.model
  return provider.defaultModel
}

/** "OpenRouter · key saved …abcd", "Gemini · server key", "Ollama · no key needed". */
export function providerOptionLabel(p: Provider, key: KeyState | undefined, localKey?: string): string {
  if (!p.needsKey) return `${p.label} · no key needed`
  if (key?.hasKey) return `${p.label} · key saved ${key.keyHint ?? ''}`.trim()
  if (localKey) return `${p.label} · key saved in this browser ${keyHint(localKey)}`
  if (p.serverKey) return `${p.label} · server key`
  return `${p.label} · needs your key`
}

export const keyHint = (key: string) => (key.length > 4 ? `\u2026${key.slice(-4)}` : '')

/** PUT /api/settings body: the typed key is sent only for the selected provider and only when one was typed. */
export function settingsUpdate(s: { provider: string; model: string; target: number; typedKey?: string }): SettingsUpdate {
  const key = s.typedKey?.trim()
  return { provider: s.provider, model: s.model, target: s.target, ...(key ? { keys: { [s.provider]: key } } : {}) }
}
