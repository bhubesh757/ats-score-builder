/**
 * A very small HTML parser and selector engine, just enough to run the extractors in tests without jsdom.
 * Supports: tag, .class, #id, [attr], [attr="v"], [attr*="v"], [attr^="v"], compounds, descendant combinator,
 * comma lists. innerText adds line breaks around block elements, like a browser does.
 */
import type { Doc, El } from '../src/extract'

type Child = FakeEl | string

const VOID = new Set(['br', 'img', 'meta', 'input', 'hr', 'link', 'source', 'wbr'])
const SKIP = new Set(['script', 'style', 'template', 'noscript'])
const BLOCK = new Set(['p', 'div', 'li', 'ul', 'ol', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'section', 'article', 'main', 'header', 'footer', 'tr', 'br', 'body', 'html', 'nav', 'aside'])

const decode = (s: string) => s
  .replace(/&nbsp;/g, '\u00a0').replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/&quot;/g, '"').replace(/&#39;/g, "'").replace(/&amp;/g, '&')

export class FakeEl implements El {
  children: Child[] = []
  constructor(public tag: string, public attrs: Record<string, string>, public parent: FakeEl | null) {}
  get tagName() { return this.tag.toUpperCase() }
  get textContent(): string { return this.children.map((c) => (typeof c === 'string' ? c : c.textContent)).join('') }
  get innerText(): string {
    const inner = this.children.map((c) => (typeof c === 'string' ? c.replace(/\s+/g, ' ') : c.innerText)).join('')
    return BLOCK.has(this.tag) ? `\n${inner}\n` : inner
  }
  getAttribute(name: string) { return name in this.attrs ? this.attrs[name] : null }
  *descendants(): Generator<FakeEl> {
    for (const c of this.children) if (typeof c !== 'string') { yield c; yield* c.descendants() }
  }
  querySelectorAll(selector: string): FakeEl[] {
    const groups = parseSelector(selector)
    return [...this.descendants()].filter((el) => groups.some((g) => matchesChain(el, g)))
  }
  querySelector(selector: string): FakeEl | null { return this.querySelectorAll(selector)[0] ?? null }
}

interface AttrTest { name: string; op: '' | '=' | '*=' | '^='; value: string }
interface Compound { tag?: string; ids: string[]; classes: string[]; attrs: AttrTest[] }

function parseCompound(src: string): Compound {
  const c: Compound = { ids: [], classes: [], attrs: [] }
  const re = /^([a-zA-Z][\w-]*)|\.([\w-]+)|#([\w-]+)|\[([\w-]+)(?:(\*=|\^=|=)"?([^"\]]*)"?)?\]/g
  let m: RegExpExecArray | null
  let consumed = 0
  while ((m = re.exec(src))) {
    if (m.index !== consumed) break
    consumed = re.lastIndex
    if (m[1]) c.tag = m[1].toLowerCase()
    else if (m[2]) c.classes.push(m[2])
    else if (m[3]) c.ids.push(m[3])
    else c.attrs.push({ name: m[4], op: (m[5] ?? '') as AttrTest['op'], value: m[6] ?? '' })
  }
  if (consumed !== src.length) throw new Error(`fakeDom: unsupported selector "${src}"`)
  return c
}

function parseSelector(selector: string): Compound[][] {
  return selector.split(',').map((part) => {
    // split on spaces that are not inside [...]
    const pieces: string[] = []
    let cur = ''
    let depth = 0
    for (const ch of part.trim()) {
      if (ch === '[') depth++
      if (ch === ']') depth--
      if (ch === ' ' && depth === 0) { if (cur) pieces.push(cur); cur = '' } else cur += ch
    }
    if (cur) pieces.push(cur)
    return pieces.map(parseCompound)
  })
}

function matchesCompound(el: FakeEl, c: Compound): boolean {
  if (c.tag && el.tag !== c.tag) return false
  const classes = (el.attrs.class ?? '').split(/\s+/)
  if (!c.classes.every((x) => classes.includes(x))) return false
  if (!c.ids.every((x) => el.attrs.id === x)) return false
  return c.attrs.every((a) => {
    const v = el.attrs[a.name]
    if (v === undefined) return false
    if (a.op === '=') return v === a.value
    if (a.op === '*=') return v.includes(a.value)
    if (a.op === '^=') return v.startsWith(a.value)
    return true
  })
}

function matchesChain(el: FakeEl, chain: Compound[]): boolean {
  if (!matchesCompound(el, chain[chain.length - 1])) return false
  let i = chain.length - 2
  let node = el.parent
  while (i >= 0 && node) {
    if (matchesCompound(node, chain[i])) i--
    node = node.parent
  }
  return i < 0
}

export function parseHtml(html: string): FakeEl {
  const root = new FakeEl('#root', {}, null)
  let cur = root
  const re = /<!--[\s\S]*?-->|<\/([a-zA-Z][\w-]*)\s*>|<([a-zA-Z][\w-]*)((?:\s+[^\s=>/]+(?:\s*=\s*(?:"[^"]*"|'[^']*'|[^\s>]+))?)*)\s*(\/?)>|([^<]+)/g
  let m: RegExpExecArray | null
  while ((m = re.exec(html))) {
    if (m[1]) {
      const tag = m[1].toLowerCase()
      let n: FakeEl | null = cur
      while (n && n.tag !== tag) n = n.parent
      if (n?.parent) cur = n.parent
    } else if (m[2]) {
      const tag = m[2].toLowerCase()
      const attrs: Record<string, string> = {}
      for (const a of (m[3] ?? '').matchAll(/([^\s=>/]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+)))?/g)) {
        attrs[a[1].toLowerCase()] = decode(a[2] ?? a[3] ?? a[4] ?? '')
      }
      const el = new FakeEl(tag, attrs, cur)
      if (SKIP.has(tag)) {
        const end = html.toLowerCase().indexOf(`</${tag}>`, re.lastIndex)
        re.lastIndex = end < 0 ? html.length : end + tag.length + 3
        continue
      }
      cur.children.push(el)
      if (!VOID.has(tag) && !m[4]) cur = el
    } else if (m[5]) {
      cur.children.push(decode(m[5]))
    }
  }
  return root
}

/** A fake `Document` for the extractors. */
export function fakeDocument(html: string, url: string, selection = ''): Doc {
  const root = parseHtml(html)
  const u = new URL(url)
  return {
    title: (root.querySelector('title')?.textContent ?? '').trim(),
    body: root.querySelector('body') ?? root,
    location: { href: u.href, hostname: u.hostname },
    querySelector: (s) => root.querySelector(s),
    querySelectorAll: (s) => root.querySelectorAll(s),
    getSelection: () => ({ toString: () => selection }),
  }
}
