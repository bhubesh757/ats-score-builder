import { TriangleAlert } from 'lucide-react'
import { useState } from 'react'
import { JobRadarError } from '../api'
import type { PluginSecret } from './flowTypes'

export interface ApiProblem { kind: string; message: string }

export function toProblem(e: unknown): ApiProblem {
  return e instanceof JobRadarError ? { kind: e.kind, message: e.message } : { kind: 'error', message: 'Something went wrong. Please try again.' }
}

/** The API's {"error":{"kind","message"}}, shown next to what failed. */
export function ErrorNote({ error, onRetry }: { error: ApiProblem | null; onRetry?: () => void }) {
  if (!error) return null
  return (
    <div className="jr-banner bad" role="alert">
      <TriangleAlert size={13} />
      <span><code>{error.kind}</code> {error.message} {onRetry && <button type="button" className="jr-link" onClick={onRetry}>Retry</button>}</span>
    </div>
  )
}

/** Write-only: the saved value is never sent to the page, only whether there is one. */
export function SecretField({ secret, onSave, busy }: {
  secret: PluginSecret; onSave: (value: string | null) => Promise<boolean>; busy: boolean
}) {
  const [value, setValue] = useState('')
  const [replacing, setReplacing] = useState(false)
  const stored = secret.set || secret.fromEnv
  const save = async () => { if (await onSave(value)) { setValue(''); setReplacing(false) } }
  return (
    <div className="jr-flow-secret">
      <label className="jr-field">
        <span>{secret.label}{secret.required ? ' *' : ''} <small>{secret.set ? 'saved' : secret.fromEnv ? 'set on the server' : 'not set'}</small></span>
        {(!stored || replacing) && <input type="password" autoComplete="new-password" value={value} onChange={(e) => setValue(e.target.value)}
          onKeyDown={(e) => { if (e.key === 'Enter' && value) void save() }} />}
      </label>
      <div className="jr-flow-row">
        {(!stored || replacing) && <button type="button" className="jr-btn small" disabled={!value || busy} onClick={() => void save()}>Save secret</button>}
        {stored && !replacing && <button type="button" className="jr-btn small" onClick={() => setReplacing(true)}>Replace</button>}
        {replacing && <button type="button" className="jr-link" onClick={() => { setReplacing(false); setValue('') }}>Cancel</button>}
        {secret.set && !replacing && <button type="button" className="jr-link" disabled={busy} onClick={() => void onSave(null)}>Remove</button>}
      </div>
    </div>
  )
}
