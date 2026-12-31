import type { Change, JD, Outreach, Resume } from '../ai/schemas'
import { estimateChances, type ChanceEstimate } from '../estimate/oa'
import type { Gap } from '../fix/fixer'
import { diffLines, resumeToText } from '../lib/resumeText'
import type { ScoreReport } from '../score/scorer'
import { CATEGORY_LABELS, type Category } from '../score/weights'
import { createZip, type ZipEntry } from './zip'

/** Everything one role's pack is built from. `tailored`/`after` equal the originals when no rewrite was needed. */
export interface RolePackInput {
  original: Resume
  tailored: Resume
  jd: JD
  before: ScoreReport
  after: ScoreReport
  changes: Change[]
  gaps: Gap[]
  outreach?: Outreach | null
  company?: string
  jobUrl?: string
  guardViolations?: string[]
  generatedAt?: Date
}

export interface RolePack { folder: string; fileName: string; files: ZipEntry[]; estimate: ChanceEstimate; bytes: Uint8Array }

const CATS: Category[] = ['keywords', 'requirements', 'experience', 'parse', 'impact', 'readability']

export function slug(s: string): string {
  return s.normalize('NFKD').replace(/[^\w\s-]/g, '').trim().replace(/[\s_]+/g, '-').replace(/-+/g, '-').slice(0, 40) || 'role'
}

export function packFolder(jd: JD, company: string | undefined, when: Date): string {
  const comp = company?.trim() || jd.company?.trim() || 'Company'
  const day = when.toISOString().slice(0, 10)
  return `${slug(comp)}_${slug(jd.title || 'Role')}_${day}`
}

export function resumeToMarkdown(r: Resume): string {
  const L: string[] = []
  L.push(`# ${r.name || 'Resume'}`)
  if (r.headline) L.push(`**${r.headline}**`)
  const contact = [r.email, r.phone, ...r.links.map((l) => l.url)].filter(Boolean).join(' · ')
  if (contact) L.push('', contact)
  if (r.summary) L.push('', '## Summary', '', r.summary)
  if (r.skills.length) {
    L.push('', '## Skills', '')
    for (const g of r.skills) L.push(g.group ? `- **${g.group}:** ${g.items.join(', ')}` : `- ${g.items.join(', ')}`)
  }
  if (r.experience.length) {
    L.push('', '## Experience')
    for (const e of r.experience) {
      L.push('', `### ${e.title}, ${e.company}${e.location ? ` (${e.location})` : ''}`, `${e.start} – ${e.end}`, '')
      for (const b of e.bullets) L.push(`- ${b}`)
    }
  }
  if (r.projects.length) {
    L.push('', '## Projects')
    for (const p of r.projects) {
      L.push('', `### ${p.name}${p.stack.length ? ` (${p.stack.join(', ')})` : ''}`)
      if (p.url) L.push(p.url)
      L.push('')
      for (const b of p.bullets) L.push(`- ${b}`)
    }
  }
  if (r.education.length) {
    L.push('', '## Education', '')
    for (const e of r.education) L.push(`- ${e.degree}, ${e.school}, ${e.start} – ${e.end}${e.cgpa ? ` (${e.cgpa})` : ''}`)
  }
  if (r.certifications.length) L.push('', '## Certifications', '', ...r.certifications.map((c) => `- ${c}`))
  return L.join('\n') + '\n'
}

function atsReport(i: RolePackInput): string {
  const { before: b, after: a } = i
  const L = [
    `# ATS report: ${i.jd.title || 'role'}`,
    '',
    `**Score: ${b.total} → ${a.total} / 100** (${a.total - b.total >= 0 ? '+' : ''}${a.total - b.total})`,
    '',
    'This score is an estimate from fixed rules. Every employer\'s ATS works differently.',
    '',
    '| Category | Before | After | Max |',
    '| --- | --- | --- | --- |',
    ...CATS.map((c) => `| ${CATEGORY_LABELS[c]} | ${Math.round(b.breakdown[c].score)} | ${Math.round(a.breakdown[c].score)} | ${a.breakdown[c].max} |`),
    '',
    `## Matched keywords (${a.matchedKeywords.length})`,
    '',
    a.matchedKeywords.join(', ') || 'None',
    '',
    `## Still missing (${a.missingKeywords.length})`,
    '',
    ...(a.missingKeywords.length
      ? a.missingKeywords.map((m) => `- ${m.term} (+${m.points}) ${m.evidenceInResume ? '— your resume supports it in meaning; state it plainly' : '— add only if you really have it'}`)
      : ['None']),
    '',
    '## Requirements',
    '',
    ...(a.requirements.length
      ? a.requirements.map((r) => `- ${r.status === 'met' ? '✔' : r.status === 'partial' ? '◐' : '✘'} ${r.requirement}${r.evidence ? ` — "${r.evidence}"` : ''}`)
      : ['The job description lists no explicit must-haves.']),
  ]
  const gaps = i.gaps.filter((g, n) => i.gaps.findIndex((x) => x.term.toLowerCase() === g.term.toLowerCase()) === n)
  if (gaps.length) L.push('', '## Honest gaps', '', ...gaps.map((g) => `- **${g.term}:** ${g.reason}`))
  if (a.topFixes.length) L.push('', '## Top fixes', '', ...a.topFixes.map((f) => `- ${f}`))
  return L.join('\n') + '\n'
}

function changesDoc(i: RolePackInput): string {
  const diff = diffLines(resumeToText(i.original), resumeToText(i.tailored)).filter((l) => l.kind !== 'same')
  const L = ['# What changed', '']
  if (!diff.length) L.push('No changes: the original resume was kept.')
  else L.push('```diff', ...diff.map((l) => `${l.kind === 'added' ? '+' : '-'} ${l.text}`), '```')
  if (i.changes.length) L.push('', '## Why', '', ...i.changes.map((c) => `- **${c.field}:** ${c.reason}`))
  L.push('', '## Fabrication check', '')
  L.push(i.guardViolations?.length
    ? `The AI rewrite was blocked and your original was kept: ${i.guardViolations.join('; ')}`
    : 'Passed: no new employers, titles, dates, numbers, certifications or unconfirmed skills.')
  return L.join('\n') + '\n'
}

function estimateDoc(e: ChanceEstimate, jd: JD): string {
  const r = (x: { low: number; high: number; band: string }) => `${x.low}–${x.high}% (${x.band})`
  return [
    `# Shortlist and OA chance: ${jd.title || 'role'}`,
    '',
    `> ${e.label}`,
    '',
    '| | Cold application | With a referral |',
    '| --- | --- | --- |',
    `| Shortlisted | ${r(e.shortlist)} | ${r(e.withReferral.shortlist)} |`,
    `| Online assessment (OA) | ${r(e.oa)} | ${r(e.withReferral.oa)} |`,
    '',
    `Fit index: ${e.fitIndex} (45% ATS score, 30% must-haves met, 15% years, 10% parse health).`,
    '',
    '## What helps',
    '',
    ...(e.helps.length ? e.helps.map((x) => `- ${x}`) : ['- Nothing stands out yet.']),
    '',
    '## What hurts',
    '',
    ...(e.hurts.length ? e.hurts.map((x) => `- ${x}`) : ['- Nothing stands out.']),
    '',
    '## Next steps',
    '',
    ...e.nextSteps.map((x) => `- ${x}`),
    '',
  ].join('\n')
}

export function buildRolePack(i: RolePackInput): RolePack {
  const when = i.generatedAt ?? new Date()
  const folder = packFolder(i.jd, i.company, when)
  const estimate = estimateChances(i.after, i.jd)
  const o = i.outreach
  const f = (name: string, data: string): ZipEntry => ({ name: `${folder}/${name}`, data })
  const draftNote = 'DRAFT. Review and edit before you send it yourself. This app never sends anything.\n\n'
  const files: ZipEntry[] = [
    f('README.md', [
      `# Role pack: ${i.jd.title || 'Role'}${i.company || i.jd.company ? ` at ${i.company || i.jd.company}` : ''}`,
      '',
      `Generated ${when.toISOString().slice(0, 16).replace('T', ' ')} UTC by ats-score-builder.`,
      i.jobUrl ? `Job link: ${i.jobUrl}` : '',
      '',
      `- ATS score: ${i.before.total} → ${i.after.total} / 100 (estimate)`,
      `- Shortlist chance: ${estimate.shortlist.low}–${estimate.shortlist.high}% cold, ${estimate.withReferral.shortlist.low}–${estimate.withReferral.shortlist.high}% with a referral (estimate)`,
      `- OA chance: ${estimate.oa.low}–${estimate.oa.high}% cold (estimate)`,
      '',
      '| File | What it is |',
      '| --- | --- |',
      '| resume_tailored.md / .txt | Your resume tailored to this job description, with no invented facts |',
      '| resume_original.txt | The resume you uploaded, as parsed |',
      '| changes.md | Line-by-line diff and the reason for each change |',
      '| ats_report.md | ATS score before and after, keywords, requirements, gaps |',
      '| oa_estimate.md | Shortlist and OA chance estimate with reasons |',
      '| referral_email.txt | Draft referral request email |',
      '| linkedin_note.txt | Draft LinkedIn connection note (300 characters or fewer) |',
      '| linkedin_message.txt | Draft LinkedIn message for after you connect |',
      '| pack.json | All of the above as data |',
      '',
    ].filter((x, n, a) => x !== '' || a[n - 1] !== '').join('\n')),
    f('resume_tailored.md', resumeToMarkdown(i.tailored)),
    f('resume_tailored.txt', resumeToText(i.tailored) + '\n'),
    f('resume_original.txt', resumeToText(i.original) + '\n'),
    f('changes.md', changesDoc(i)),
    f('ats_report.md', atsReport(i)),
    f('oa_estimate.md', estimateDoc(estimate, i.jd)),
  ]
  if (o) {
    files.push(
      f('referral_email.txt', `${draftNote}Subject: ${o.referralEmail.subject}\n\n${o.referralEmail.body}\n`),
      f('linkedin_note.txt', `${draftNote}${o.linkedinNote}\n\n(${o.linkedinNote.length} of 300 characters)\n`),
      f('linkedin_message.txt', `${draftNote}${o.linkedinMessage}\n`),
    )
  }
  files.push(f('pack.json', JSON.stringify({
    role: { title: i.jd.title, company: i.company || i.jd.company || null, jobUrl: i.jobUrl || null },
    generatedAt: when.toISOString(),
    score: { before: i.before.total, after: i.after.total },
    estimate,
    outreach: o ? { referralEmail: o.referralEmail, linkedinNote: o.linkedinNote, linkedinMessage: o.linkedinMessage, source: o.source } : null,
    tailoredResume: i.tailored,
    changes: i.changes,
    gaps: i.gaps,
  }, null, 2) + '\n'))
  return { folder, fileName: `${folder}.zip`, files, estimate, bytes: createZip(files, when) }
}
