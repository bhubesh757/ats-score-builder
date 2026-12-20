import type { Resume } from '../ai/schemas'

/** Plain-text rendering of a structured resume (used for keyword matching, diffing and download). */
export function resumeToText(r: Resume): string {
  const L: string[] = []
  if (r.name) L.push(r.name)
  if (r.headline) L.push(r.headline)
  const contact = [r.email, r.phone, ...r.links.map((l) => l.url)].filter(Boolean).join('  |  ')
  if (contact) L.push(contact)
  if (r.summary) L.push('', 'SUMMARY', r.summary)
  if (r.skills.length) {
    L.push('', 'SKILLS')
    for (const g of r.skills) L.push(g.group ? `${g.group}: ${g.items.join(', ')}` : g.items.join(', '))
  }
  if (r.experience.length) {
    L.push('', 'EXPERIENCE')
    for (const e of r.experience) {
      L.push(`${e.title} | ${e.company}${e.location ? ` | ${e.location}` : ''} | ${e.start} - ${e.end}`)
      for (const b of e.bullets) L.push(`- ${b}`)
    }
  }
  if (r.projects.length) {
    L.push('', 'PROJECTS')
    for (const p of r.projects) {
      L.push(`${p.name}${p.stack.length ? ` (${p.stack.join(', ')})` : ''}${p.url ? ` ${p.url}` : ''}`)
      for (const b of p.bullets) L.push(`- ${b}`)
    }
  }
  if (r.education.length) {
    L.push('', 'EDUCATION')
    for (const e of r.education) L.push(`${e.degree} | ${e.school} | ${e.start} - ${e.end}${e.cgpa ? ` | ${e.cgpa}` : ''}`)
  }
  if (r.certifications.length) L.push('', 'CERTIFICATIONS', ...r.certifications.map((c) => `- ${c}`))
  return L.join('\n')
}

export type DiffKind = 'same' | 'added' | 'removed'
export interface DiffLine { kind: DiffKind; text: string }

/** Line-level LCS diff of two resumes' text renderings. */
export function diffLines(before: string, after: string): DiffLine[] {
  const a = before.split('\n').filter((l) => l.trim())
  const b = after.split('\n').filter((l) => l.trim())
  const dp: number[][] = Array.from({ length: a.length + 1 }, () => new Array<number>(b.length + 1).fill(0))
  for (let i = a.length - 1; i >= 0; i--)
    for (let j = b.length - 1; j >= 0; j--)
      dp[i][j] = a[i] === b[j] ? dp[i + 1][j + 1] + 1 : Math.max(dp[i + 1][j], dp[i][j + 1])
  const out: DiffLine[] = []
  let i = 0, j = 0
  while (i < a.length && j < b.length) {
    if (a[i] === b[j]) { out.push({ kind: 'same', text: a[i] }); i++; j++ }
    else if (dp[i + 1][j] >= dp[i][j + 1]) out.push({ kind: 'removed', text: a[i++] })
    else out.push({ kind: 'added', text: b[j++] })
  }
  while (i < a.length) out.push({ kind: 'removed', text: a[i++] })
  while (j < b.length) out.push({ kind: 'added', text: b[j++] })
  return out
}
