import type { Resume } from '../ai/schemas'

/**
 * One structured form of a resume that every download format renders (Markdown, DOCX, PDF), so they stay consistent.
 * Built either from the structured Resume or from plain text the user edited.
 */
export type Block =
  | { kind: 'title'; text: string }
  | { kind: 'subtitle'; text: string }
  | { kind: 'contact'; text: string }
  | { kind: 'heading'; text: string }
  /** A role, project or degree: `left` in bold, `right` (dates) aligned right when there is room. */
  | { kind: 'entry'; left: string; right?: string }
  | { kind: 'meta'; text: string }
  | { kind: 'para'; text: string; label?: string }
  | { kind: 'bullet'; text: string; label?: string }

const DASH = '\u2013'

const dates = (start: string, end: string) => [start, end].filter((x) => x?.trim()).join(` ${DASH} `)

export function resumeToBlocks(r: Resume): Block[] {
  const B: Block[] = [{ kind: 'title', text: r.name?.trim() || 'Resume' }]
  if (r.headline) B.push({ kind: 'subtitle', text: r.headline })
  const contact = [r.email, r.phone, ...r.links.map((l) => l.url)].filter((x) => x?.trim()).join(' | ')
  if (contact) B.push({ kind: 'contact', text: contact })
  if (r.summary) B.push({ kind: 'heading', text: 'Summary' }, { kind: 'para', text: r.summary })
  if (r.skills.length) {
    B.push({ kind: 'heading', text: 'Skills' })
    for (const g of r.skills) B.push({ kind: 'bullet', text: g.items.join(', '), ...(g.group ? { label: g.group } : {}) })
  }
  if (r.experience.length) {
    B.push({ kind: 'heading', text: 'Experience' })
    for (const e of r.experience) {
      const left = [e.title, e.company].filter(Boolean).join(', ') + (e.location ? ` (${e.location})` : '')
      B.push({ kind: 'entry', left, right: dates(e.start, e.end) || undefined })
      for (const b of e.bullets) B.push({ kind: 'bullet', text: b })
    }
  }
  if (r.projects.length) {
    B.push({ kind: 'heading', text: 'Projects' })
    for (const p of r.projects) {
      B.push({ kind: 'entry', left: `${p.name}${p.stack.length ? ` (${p.stack.join(', ')})` : ''}` })
      if (p.url) B.push({ kind: 'meta', text: p.url })
      for (const b of p.bullets) B.push({ kind: 'bullet', text: b })
    }
  }
  if (r.education.length) {
    B.push({ kind: 'heading', text: 'Education' })
    for (const e of r.education) {
      B.push({ kind: 'entry', left: [e.degree, e.school].filter(Boolean).join(', '), right: dates(e.start, e.end) || undefined })
      if (e.cgpa) B.push({ kind: 'meta', text: /^[\d.\s/]+$/.test(e.cgpa) ? `CGPA ${e.cgpa.trim()}` : e.cgpa })
    }
  }
  if (r.certifications.length) {
    B.push({ kind: 'heading', text: 'Certifications' })
    for (const c of r.certifications) B.push({ kind: 'bullet', text: c })
  }
  return B
}

const BULLET_RE = /^\s*(?:[-*\u2022\u00b7\u25aa\u25cf\u2023\u2043]|\d+[.)])\s+/

/** A heading is a short line in ALL CAPS, or a short line ending with ':' (e.g. "Experience:"). */
function isHeading(line: string): boolean {
  const t = line.trim()
  if (!t || t.length > 40 || BULLET_RE.test(t)) return false
  if (/^[^a-z]*[A-Z][^a-z]*$/.test(t) && /[A-Z]{2}/.test(t)) return true
  return t.endsWith(':') && t.split(/\s+/).length <= 4
}

/** Plain text (as edited by the user) -> blocks. First line is the name; lines before the first heading are contact. */
export function textToBlocks(text: string): Block[] {
  const lines = text.replace(/\r\n?/g, '\n').split('\n').map((l) => l.replace(/\s+$/, '')).filter((l) => l.trim())
  const B: Block[] = []
  let inHeader = true
  lines.forEach((line, i) => {
    const t = line.trim()
    if (i === 0) { B.push({ kind: 'title', text: t }); return }
    if (isHeading(t)) {
      inHeader = false
      B.push({ kind: 'heading', text: t.replace(/:$/, '') })
      return
    }
    if (inHeader) { B.push({ kind: i === 1 && !/[@|]|\d{3}/.test(t) ? 'subtitle' : 'contact', text: t }); return }
    if (BULLET_RE.test(t)) { B.push({ kind: 'bullet', text: t.replace(BULLET_RE, '') }); return }
    const parts = t.split(/\s+\|\s+/)
    if (parts.length >= 2) {
      // "Title | Company | 2020 - 2022" (the plain-text layout this app writes)
      const last = parts[parts.length - 1]
      const datey = /\d{4}|present|current/i.test(last)
      B.push({ kind: 'entry', left: (datey ? parts.slice(0, -1) : parts).join(', '), right: datey ? last : undefined })
      return
    }
    B.push({ kind: 'para', text: t })
  })
  if (!B.length) B.push({ kind: 'title', text: 'Resume' })
  return B
}

/** Title-case a heading for Markdown ("EXPERIENCE" -> "Experience"); leave mixed-case headings alone. */
const headingCase = (t: string) => (t === t.toUpperCase() ? t.charAt(0) + t.slice(1).toLowerCase() : t)

export function blocksToMarkdown(blocks: Block[]): string {
  const L: string[] = []
  let prev: Block['kind'] | '' = ''
  for (const b of blocks) {
    switch (b.kind) {
      case 'title': L.push(`# ${b.text}`); break
      case 'subtitle': L.push(`**${b.text}**`); break
      case 'contact': L.push('', b.text); break
      case 'heading': L.push('', `## ${headingCase(b.text)}`, ''); break
      case 'entry':
        if (prev !== 'heading') L.push('')
        L.push(`### ${b.left}`)
        if (b.right) L.push(b.right)
        break
      case 'meta': L.push(b.text); break
      case 'para': L.push(b.label ? `**${b.label}:** ${b.text}` : b.text); break
      case 'bullet':
        if (prev === 'entry' || prev === 'meta') L.push('')
        L.push(b.label ? `- **${b.label}:** ${b.text}` : `- ${b.text}`)
        break
    }
    prev = b.kind
  }
  return L.join('\n').replace(/\n{3,}/g, '\n\n') + '\n'
}

/** `<Name>_<Company or Role>_Tailored.<ext>`, safe for every file system. */
export function tailoredFileName(name: string, companyOrRole: string, ext: string): string {
  const clean = (s: string) => s.normalize('NFKD').replace(/[\u0300-\u036f]/g, '').replace(/[^\w-]+/g, '_').replace(/_+/g, '_').replace(/^_|_$/g, '').slice(0, 40)
  const parts = [clean(name) || 'Resume', clean(companyOrRole), 'Tailored'].filter(Boolean)
  return `${parts.join('_')}.${ext}`
}
