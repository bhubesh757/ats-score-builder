/* The form for each template's spec (FLOW-SPEC 4.2 to 4.7). */
import type { TemplateId } from '../flowTypes'
import { asList, asRecord, asText, put, TEMPLATE_HINTS, type Spec } from './builderLogic'
import { JsonValue, KeyValues, List, Num, Select, Text } from './fields'
import { RuleBuilder } from './RuleBuilder'

type Props = { spec: Spec; onChange: (s: Spec) => void }

const FIELD_NAMES = ['title', 'url', 'company', 'location', 'description', 'postedAt', 'salary', 'externalId']

/** Each mapped field is a path, or a template that builds a value such as a URL from {{item.id}}. */
function FieldMapForm({ value, onChange, path, optional }: { value: unknown; onChange: (v: Record<string, unknown> | undefined) => void; path: string; optional?: boolean }) {
  const map = asRecord(value)
  const set = (name: string, v: unknown) => {
    const next = put(map, name, v)
    onChange(optional && !Object.keys(next).length ? undefined : next)
  }
  return (
    <fieldset className="jr-flow-fieldset">
      <legend>Field mapping</legend>
      {FIELD_NAMES.map((name) => {
        const current = map[name]
        const isTemplate = typeof current === 'object' && current !== null
        const text = isTemplate ? asText(asRecord(current).template) : asText(current)
        const label = `${name}${!optional && (name === 'title' || name === 'url') ? ' *' : ''}`
        return (
          <div key={name} className="jr-flow-map">
            <Text label={label} path={`${path}.${name}`} value={text} placeholder={isTemplate ? 'https://site.com/jobs/{{item.id}}' : optional ? 'default' : 'path'}
              onChange={(t) => set(name, isTemplate ? { template: t } : t || undefined)} />
            <label className="jr-check"><input type="checkbox" checked={isTemplate} aria-label={`${name} is a template`}
              onChange={(e) => set(name, e.target.checked ? { template: text } : text || undefined)} /> template</label>
          </div>
        )
      })}
    </fieldset>
  )
}

function HttpJsonForm({ spec, onChange }: Props) {
  const set = (k: string, v: unknown) => onChange(put(spec, k, v))
  const page = asRecord(spec.pagination)
  const type = asText(page.type) || 'none'
  const setPage = (k: string, v: unknown) => set('pagination', put(page, k, v))
  return <>
    <h4>Request</h4>
    <div className="jr-flow-method">
      <Select label="Method" path="spec.method" value={spec.method ?? 'GET'} options={['GET', 'POST']} onChange={(v) => onChange(put(v === 'GET' ? put(spec, 'body', undefined) : spec, 'method', v))} />
      <Text label="URL" path="spec.url" value={spec.url} onChange={(v) => set('url', v)} placeholder="https://example.com/api/jobs" />
    </div>
    <KeyValues label="Query parameters" path="spec.query" value={spec.query} onChange={(v) => set('query', v)} />
    <KeyValues label="Headers" path="spec.headers" value={spec.headers} onChange={(v) => set('headers', v)} />
    {spec.method === 'POST' && <JsonValue label="Body (JSON)" path="spec.body" value={spec.body} onChange={(v) => set('body', v)} />}
    <h4>Response</h4>
    <Text label="Items path" path="spec.items" value={spec.items} onChange={(v) => set('items', v)} placeholder="jobs[*]" hint="Where the list of jobs is in the response." />
    <FieldMapForm path="spec.fields" value={spec.fields} onChange={(v) => set('fields', v ?? {})} />
    <h4>Pages</h4>
    <div className="jr-grid">
      <Select label="Pagination" path="spec.pagination.type" value={type} options={['none', 'page', 'cursor']}
        onChange={(v) => set('pagination', v === 'page' ? { type: v, param: 'page', start: 1, maxPages: 2 } : v === 'cursor' ? { type: v, param: 'cursor', nextPath: 'next', maxPages: 2 } : { type: 'none' })} />
      {type !== 'none' && <>
        <Text label="Parameter name" path="spec.pagination.param" value={page.param} onChange={(v) => setPage('param', v)} />
        {type === 'page' ? <Num label="First page" path="spec.pagination.start" value={page.start} onChange={(v) => setPage('start', v)} />
          : <Text label="Next cursor path" path="spec.pagination.nextPath" value={page.nextPath} onChange={(v) => setPage('nextPath', v)} />}
        <Num label="Max pages (up to 10)" path="spec.pagination.maxPages" min={1} max={10} value={page.maxPages} onChange={(v) => setPage('maxPages', v)} />
      </>}
      <Num label="Max jobs" path="spec.maxItems" min={1} max={1000} value={spec.maxItems} onChange={(v) => set('maxItems', v)} />
      <Num label="Cache for (seconds)" path="spec.minIntervalSeconds" min={0} value={spec.minIntervalSeconds} onChange={(v) => set('minIntervalSeconds', v)} />
    </div>
  </>
}

function RssForm({ spec, onChange }: Props) {
  const set = (k: string, v: unknown) => onChange(put(spec, k, v))
  const split = spec.titleSplit ? asRecord(spec.titleSplit) : null
  return <>
    <Text label="Feed URL" path="spec.url" value={spec.url} onChange={(v) => set('url', v)} placeholder="https://example.com/jobs.rss" />
    <label className="jr-check"><input type="checkbox" checked={!!split} onChange={(e) => set('titleSplit', e.target.checked ? { separator: ':', company: 'before' } : undefined)} /> The title also contains the company name</label>
    {split && <div className="jr-grid">
      <Text label="Separator" path="spec.titleSplit.separator" value={split.separator} onChange={(v) => set('titleSplit', put(split, 'separator', v))} />
      <Select label="Company is" path="spec.titleSplit.company" value={split.company} options={[['before', 'before the separator'], ['after', 'after the separator']]} onChange={(v) => set('titleSplit', put(split, 'company', v))} />
    </div>}
    <Num label="Max jobs" path="spec.maxItems" min={1} value={spec.maxItems} onChange={(v) => set('maxItems', v)} />
    <FieldMapForm optional path="spec.fields" value={spec.fields} onChange={(v) => set('fields', v)} />
  </>
}

function RuleForm({ spec, onChange }: Props) {
  const set = (k: string, v: unknown) => onChange(put(spec, k, v))
  return <>
    <div className="jr-grid">
      <Select label="When the condition is true" path="spec.action" value={spec.action} onChange={(v) => set('action', v)}
        options={[['reject', 'reject the job'], ['keep', 'keep it, reject the rest'], ['flag', 'flag it for review'], ['tag', 'tag it']]} />
      <Text label="Label" path="spec.label" value={spec.label} onChange={(v) => set('label', v)} hint="Shown as the reason on the job." />
    </div>
    <h4>Condition</h4>
    <RuleBuilder node={spec.when} onChange={(v) => set('when', v)} />
  </>
}

function AiForm({ spec, onChange }: Props) {
  const set = (k: string, v: unknown) => onChange(put(spec, k, v))
  const output = asText(spec.output) || 'label'
  return <>
    <Text label="Prompt" path="spec.prompt" rows={7} value={spec.prompt} onChange={(v) => set('prompt', v)} hint="You can use {{job.title}}, {{job.jdText}} and {{config.name}}. Secrets cannot be used." />
    <div className="jr-grid">
      <Select label="Model answers with" path="spec.output" value={output} options={[['label', 'a label'], ['score', 'a score from 0 to 100'], ['tags', 'tags']]} onChange={(v) => set('output', v)} />
      <Num label="Max model calls per run" path="spec.maxCalls" min={1} max={100} value={spec.maxCalls} onChange={(v) => set('maxCalls', v)} />
      {output === 'label' && <>
        <List label="Allowed labels (2 to 10)" path="spec.labels" value={spec.labels} onChange={(v) => set('labels', v)} />
        <List label="Reject these labels" path="spec.rejectLabels" value={spec.rejectLabels} onChange={(v) => set('rejectLabels', v)} />
      </>}
      {output === 'score' && <Num label="Reject below" path="spec.minScore" min={0} max={100} value={spec.minScore} onChange={(v) => set('minScore', v)} />}
      {output === 'tags' && <List label="Reject these tags" path="spec.rejectTags" value={spec.rejectTags} onChange={(v) => set('rejectTags', v)} />}
    </div>
  </>
}

function WebhookForm({ spec, onChange }: Props) {
  const set = (k: string, v: unknown) => onChange(put(spec, k, v))
  const decisions = spec.onlyDecisions === undefined ? ['match'] : asList(spec.onlyDecisions)
  return <>
    <Text label="Webhook URL" path="spec.url" value={spec.url} onChange={(v) => set('url', v)} hint="If the URL is itself a secret, enter {{secrets.webhookUrl}}, add a secret named webhookUrl and list its host under allowed hosts." />
    <KeyValues label="Headers" path="spec.headers" value={spec.headers} onChange={(v) => set('headers', v)} />
    <JsonValue label="Message body (JSON)" path="spec.body" value={spec.body} onChange={(v) => set('body', v)} hint={'Example: {"text": "{{job.title}} at {{job.company}} {{job.url}}"}'} />
    <div className="jr-grid">
      <Select label="Send" path="spec.mode" value={spec.mode ?? 'per_job'} options={[['per_job', 'one message per job'], ['batch', 'one message for all jobs ({{jobs}})']]} onChange={(v) => set('mode', v)} />
      <Num label="Max jobs per run" path="spec.maxPerRun" min={1} max={50} value={spec.maxPerRun} onChange={(v) => set('maxPerRun', v)} />
    </div>
    <fieldset className="jr-flow-fieldset">
      <legend>Send jobs marked</legend>
      {['match', 'review'].map((d) => <label key={d} className="jr-check"><input type="checkbox" checked={decisions.includes(d)}
        onChange={(e) => set('onlyDecisions', e.target.checked ? [...decisions, d] : decisions.filter((x) => x !== d))} /> {d}</label>)}
    </fieldset>
  </>
}

function McpForm({ spec, onChange }: Props) {
  const set = (k: string, v: unknown) => onChange(put(spec, k, v))
  const mode = asText(spec.mode) || 'source'
  const step = asRecord(spec.step)
  const setStep = (k: string, v: unknown) => set('step', put(step, k, v))
  const changeMode = (m: string) => {
    const base = put(put(put(spec, 'items', undefined), 'fields', undefined), 'step', undefined)
    onChange(m === 'step' ? { ...base, mode: m, step: { resultPath: '', maxCalls: 20 } } : { ...base, mode: m, items: '', fields: {} })
  }
  return <>
    <div className="jr-grid">
      <Text label="Server URL (streamable HTTP)" path="spec.url" value={spec.url} onChange={(v) => set('url', v)} placeholder="https://example.com/mcp" />
      <Text label="Tool name" path="spec.tool" value={spec.tool} onChange={(v) => set('tool', v)} />
      <Select label="Use it as" path="spec.mode" value={mode} options={[['source', 'a source of jobs'], ['step', 'a step that checks each job']]} onChange={changeMode} />
    </div>
    <KeyValues label="Headers" path="spec.headers" value={spec.headers} onChange={(v) => set('headers', v)} />
    <JsonValue label="Tool arguments (JSON)" path="spec.arguments" value={spec.arguments} onChange={(v) => set('arguments', v)} />
    {mode === 'source' ? <>
      <Text label="Items path" path="spec.items" value={spec.items} onChange={(v) => set('items', v)} placeholder="jobs[*]" />
      <FieldMapForm path="spec.fields" value={spec.fields} onChange={(v) => set('fields', v ?? {})} />
    </> : <div className="jr-grid">
      <Text label="Result path" path="spec.step.resultPath" value={step.resultPath} onChange={(v) => setStep('resultPath', v)} />
      <List label="Reject when the result is" path="spec.step.rejectWhen" value={step.rejectWhen} onChange={(v) => setStep('rejectWhen', v)} />
      <Num label="Max calls per run" path="spec.step.maxCalls" min={1} max={50} value={step.maxCalls} onChange={(v) => setStep('maxCalls', v)} />
    </div>}
  </>
}

const FORMS: Record<TemplateId, (p: Props) => React.ReactNode> = {
  http_json: HttpJsonForm, rss: RssForm, rule: RuleForm, ai: AiForm, webhook: WebhookForm, mcp: McpForm,
}

export function SpecForm({ template, ...props }: Props & { template: TemplateId }) {
  const Form = FORMS[template]
  return <>
    {TEMPLATE_HINTS[template] && <p className="jr-note-box">{TEMPLATE_HINTS[template]}</p>}
    <Form {...props} />
  </>
}
