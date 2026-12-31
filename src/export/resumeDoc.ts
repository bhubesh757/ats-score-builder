import type { Outreach, Resume } from '../ai/schemas'

/**
 * One structured form of a resume that every download format renders (Markdown, DOCX, PDF, LaTeX), so they stay
 * consistent. Built either from the structured Resume or from plain text the user edited.
 */
export interface Link { label: string; url: string }
export type Block =
  /** Structured header: name + email on line 1, headline + phone on line 2, links on line 3. */
  | { kind: 'header'; name: string; email?: string; headline?: string; phone?: string; links: Link[] }
  /** Header lines parsed from edited plain text. */
  | { kind: 'title'; text: string }
  | { kind: 'subtitle'; text: string }
  | { kind: 'contact'; text: string }
  | { kind: 'heading'; text: string }
  /** A role or degree: `left` in bold, then `rest` (", company") in regular, `right` (dates) in italics on the right. */
  | { kind: 'entry'; left: string; rest?: string; right?: string }
  | { kind: 'project'; name: string; stack?: string; url?: string }
  | { kind: 'meta'; text: string }
  | { kind: 'para'; text: string; label?: string }
  /** A skills line: "Group: items" without a bullet. */
  | { kind: 'skill'; text: string; label?: string }
  | { kind: 'bullet'; text: string; label?: string }
  /** Certifications as one line: the first in bold, the rest joined with "; ". */
  | { kind: 'certs'; items: string[] }

const DASH = '\u2013'

export const dateRange = (start: string, end: string, dash = ` ${DASH} `) => [start, end].filter((x) => x?.trim()).map((x) => x.trim()).join(dash)

/** "8.4" -> "CGPA 8.4"; anything else (e.g. "First class") as written. */
export const cgpaText = (c: string) => (/^[\d.\s/]+$/.test(c) ? `CGPA ${c.trim()}` : c.trim())

/** "LLM incident audit: did X" -> ["LLM incident audit", "did X"]: a short lead-in (at most 6 words) before ": ". */
export function splitLeadIn(text: string): [string, string] | null {
  const m = /^([^:]{2,60}?):\s+(\S.*)$/s.exec(text.trim())
  if (!m || m[1].includes('//') || m[1].trim().split(/\s+/).length > 6) return null
  return [m[1].trim(), m[2]]
}

/** Text of a link for display: its label, else the URL without the scheme. */
export const linkText = (l: Link) => l.label.trim() || l.url.replace(/^[a-z]+:\/\//i, '').replace(/\/$/, '')

export function resumeToBlocks(r: Resume): Block[] {
  const B: Block[] = [{
    kind: 'header', name: r.name?.trim() || 'Resume',
    ...(r.email?.trim() ? { email: r.email.trim() } : {}),
    ...(r.headline?.trim() ? { headline: r.headline.trim() } : {}),
    ...(r.phone?.trim() ? { phone: r.phone.trim() } : {}),
    links: r.links.filter((l) => l.url?.trim()).map((l) => ({ label: l.label ?? '', url: l.url.trim() })),
  }]
  if (r.summary?.trim()) B.push({ kind: 'heading', text: 'Summary' }, { kind: 'para', text: r.summary.trim() })
  const skills = r.skills.filter((g) => g.items.length)
  if (skills.length) {
    B.push({ kind: 'heading', text: 'Technical Skills' })
    for (const g of skills) B.push({ kind: 'skill', text: g.items.join(', '), ...(g.group ? { label: g.group } : {}) })
  }
  if (r.experience.length) {
    B.push({ kind: 'heading', text: 'Experience' })
    for (const e of r.experience) {
      const rest = [e.company, e.location].filter((x) => x?.trim()).join(', ')
      const right = dateRange(e.start, e.end)
      B.push({ kind: 'entry', left: e.title || e.company, ...(rest && e.title ? { rest } : {}), ...(right ? { right } : {}) })
      for (const b of e.bullets) if (b.trim()) B.push({ kind: 'bullet', text: b.trim() })
    }
  }
  if (r.projects.length) {
    B.push({ kind: 'heading', text: 'Projects' })
    for (const p of r.projects) {
      B.push({ kind: 'project', name: p.name, ...(p.stack.length ? { stack: p.stack.join(', ') } : {}), ...(p.url?.trim() ? { url: p.url.trim() } : {}) })
      for (const b of p.bullets) if (b.trim()) B.push({ kind: 'bullet', text: b.trim() })
    }
  }
  if (r.education.length) {
    B.push({ kind: 'heading', text: 'Education' })
    for (const e of r.education) {
      const rest = [e.school, e.cgpa ? `(${cgpaText(e.cgpa)})` : ''].filter(Boolean).join(' ')
      const right = dateRange(e.start, e.end)
      B.push({ kind: 'entry', left: e.degree || e.school, ...(rest && e.degree ? { rest } : {}), ...(right ? { right } : {}) })
    }
  }
  const certs = r.certifications.filter((c) => c.trim())
  if (certs.length) B.push({ kind: 'heading', text: 'Certifications' }, { kind: 'certs', items: certs })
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
      const names = datey ? parts.slice(0, -1) : parts
      B.push({ kind: 'entry', left: names[0], ...(names.length > 1 ? { rest: names.slice(1).join(', ') } : {}), ...(datey ? { right: last } : {}) })
      return
    }
    B.push({ kind: 'para', text: t })
  })
  if (!B.length) B.push({ kind: 'title', text: 'Resume' })
  return B
}

/** The three outreach drafts as blocks (one document with three headed sections). */
export function outreachToBlocks(o: Outreach, company: string): Block[] {
  const paras = (s: string): Block[] => s.split(/\n+/).map((t) => t.trim()).filter(Boolean).map((t) => ({ kind: 'para', text: t }))
  return [
    { kind: 'title', text: `Outreach drafts${company ? `: ${company}` : ''}` },
    { kind: 'meta', text: 'Drafts only. Review and edit them, then send them yourself. This app never sends anything.' },
    { kind: 'heading', text: 'Referral email' },
    { kind: 'para', label: 'Subject', text: o.referralEmail.subject },
    ...paras(o.referralEmail.body),
    { kind: 'heading', text: 'LinkedIn connection note' },
    ...paras(o.linkedinNote),
    { kind: 'meta', text: `${o.linkedinNote.length} of 300 characters` },
    { kind: 'heading', text: 'LinkedIn message' },
    ...paras(o.linkedinMessage),
  ]
}

/** Title-case a heading for Markdown ("EXPERIENCE" -> "Experience"); leave mixed-case headings alone. */
const headingCase = (t: string) => (t === t.toUpperCase() ? t.charAt(0) + t.slice(1).toLowerCase() : t)

export function blocksToMarkdown(blocks: Block[]): string {
  const L: string[] = []
  let prev: Block['kind'] | '' = ''
  for (const b of blocks) {
    switch (b.kind) {
      case 'header': {
        L.push(`# ${b.name}`)
        if (b.headline) L.push(`**${b.headline}**`)
        const contact = [b.email, b.phone, ...b.links.map((l) => l.url)].filter(Boolean).join(' · ')
        if (contact) L.push('', contact)
        break
      }
      case 'title': L.push(`# ${b.text}`); break
      case 'subtitle': L.push(`**${b.text}**`); break
      case 'contact': L.push('', b.text); break
      case 'heading': L.push('', `## ${headingCase(b.text)}`, ''); break
      case 'entry':
        if (prev !== 'heading') L.push('')
        L.push(`### ${b.left}${b.rest ? `, ${b.rest}` : ''}`)
        if (b.right) L.push(b.right)
        break
      case 'project':
        if (prev !== 'heading') L.push('')
        L.push(`### ${b.name}${b.stack ? ` (${b.stack})` : ''}`)
        if (b.url) L.push(b.url)
        break
      case 'meta': L.push(b.text); break
      case 'para': L.push(b.label ? `**${b.label}:** ${b.text}` : b.text); break
      case 'skill': L.push(b.label ? `- **${b.label}:** ${b.text}` : `- ${b.text}`); break
      case 'certs': L.push(...b.items.map((c) => `- ${c}`)); break
      case 'bullet':
        if (prev === 'entry' || prev === 'meta' || prev === 'project') L.push('')
        L.push(b.label ? `- **${b.label}:** ${b.text}` : `- ${b.text}`)
        break
    }
    prev = b.kind
  }
  return L.join('\n').replace(/\n{3,}/g, '\n\n') + '\n'
}

/** File-name-safe text: ASCII letters, digits, '-' and '_' only. */
export const fileSafe = (s: string, max = 40) =>
  s.normalize('NFKD').replace(/[\u0300-\u036f]/g, '').replace(/[^\w-]+/g, '_').replace(/_+/g, '_').replace(/^_|_$/g, '').slice(0, max)

/** `<Name>_<Company or Role>_Tailored.<ext>`, safe for every file system. */
export function tailoredFileName(name: string, companyOrRole: string, ext: string): string {
  const parts = [fileSafe(name) || 'Resume', fileSafe(companyOrRole), 'Tailored'].filter(Boolean)
  return `${parts.join('_')}.${ext}`
}
