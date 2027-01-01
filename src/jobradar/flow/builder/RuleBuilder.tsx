import { Plus, X } from 'lucide-react'
import { useState } from 'react'
import { asList, asRecord, asText, changeLeaf, NEW_LEAF, NUMBER_FIELDS, opsFor, RULE_FIELDS, ruleValue, type RuleLeaf } from './builderLogic'

const OP_LABEL: Record<string, string> = {
  contains: 'contains', notContains: 'does not contain', regex: 'matches pattern', gt: 'is more than', gte: 'is at least',
  lt: 'is less than', lte: 'is at most', eq: 'equals', isRemote: 'is remote', inLocations: 'is one of',
}
const MAX_DEPTH = 4

/** Nested all/any groups (FLOW-SPEC 4.4). */
export function RuleBuilder({ node, onChange, onRemove, depth = 1 }: {
  node: unknown; onChange: (n: unknown) => void; onRemove?: () => void; depth?: number
}) {
  const n = asRecord(node)
  const remove = onRemove && <button type="button" className="jr-icon" aria-label="Remove this condition" onClick={onRemove}><X size={12} /></button>

  if ('not' in n) {
    return (
      <div className="jr-flow-group">
        <div className="jr-flow-row"><b>NOT</b><button type="button" className="jr-link" onClick={() => onChange(n.not)}>Remove NOT</button>{remove}</div>
        <RuleBuilder node={n.not} depth={depth + 1} onChange={(c) => onChange({ not: c })} />
      </div>
    )
  }
  const group = 'all' in n ? 'all' : 'any' in n ? 'any' : null
  if (group) {
    const children = Array.isArray(n[group]) ? (n[group] as unknown[]) : []
    const set = (list: unknown[]) => onChange({ [group]: list })
    return (
      <div className="jr-flow-group">
        <div className="jr-flow-row">
          <select aria-label="Group type" value={group} onChange={(e) => onChange({ [e.target.value]: children })}>
            <option value="all">All of these</option>
            <option value="any">Any of these</option>
          </select>
          <button type="button" className="jr-link" onClick={() => onChange({ not: node })}>Negate</button>
          {remove}
        </div>
        {children.map((c, i) => (
          <RuleBuilder key={`${i}-${children.length}`} node={c} depth={depth + 1}
            onChange={(next) => set(children.map((x, j) => (j === i ? next : x)))}
            onRemove={() => set(children.filter((_, j) => j !== i))} />
        ))}
        <div className="jr-flow-row">
          <button type="button" className="jr-btn small" onClick={() => set([...children, { ...NEW_LEAF }])}><Plus size={10} /> Condition</button>
          {depth < MAX_DEPTH - 1 && <button type="button" className="jr-btn small" onClick={() => set([...children, { any: [{ ...NEW_LEAF }] }])}><Plus size={10} /> Group</button>}
        </div>
      </div>
    )
  }
  return <Leaf leaf={{ field: asText(n.field) || 'title', op: asText(n.op) || 'contains', value: n.value }} onChange={onChange}
    onWrap={depth < MAX_DEPTH ? () => onChange({ all: [node] }) : undefined} remove={remove} />
}

function Leaf({ leaf, onChange, onWrap, remove }: { leaf: RuleLeaf; onChange: (n: unknown) => void; onWrap?: () => void; remove: React.ReactNode }) {
  const numeric = NUMBER_FIELDS.includes(leaf.field)
  const shown = () => (Array.isArray(leaf.value) ? asList(leaf.value).join(', ') : asText(leaf.value))
  const [text, setText] = useState(shown)
  // The typed text is kept while it still means the same value ("a," while typing a list).
  const value = JSON.stringify(ruleValue(leaf.op, text)) === JSON.stringify(leaf.value) ? text : shown()
  return (
    <div className="jr-flow-leaf">
      <select aria-label="Field" value={leaf.field} onChange={(e) => onChange(changeLeaf(leaf, { field: e.target.value }))}>
        {RULE_FIELDS.map((f) => <option key={f} value={f}>{f}</option>)}
      </select>
      <select aria-label="Comparison" value={leaf.op} onChange={(e) => onChange(changeLeaf(leaf, { op: e.target.value }))}>
        {opsFor(leaf.field).map((o) => <option key={o} value={o}>{OP_LABEL[o]}</option>)}
      </select>
      {leaf.op !== 'isRemote' && (numeric
        ? <input aria-label="Value" type="number" value={typeof leaf.value === 'number' ? leaf.value : ''} onChange={(e) => onChange({ ...leaf, value: e.target.value === '' ? undefined : Number(e.target.value) })} />
        : <input aria-label="Value" value={value} placeholder={leaf.op === 'regex' ? 'pattern' : 'word, another word'} onChange={(e) => { setText(e.target.value); onChange({ ...leaf, value: ruleValue(leaf.op, e.target.value) }) }} />)}
      {onWrap && <button type="button" className="jr-link" onClick={onWrap}>Group</button>}
      {remove}
    </div>
  )
}
