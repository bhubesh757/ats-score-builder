import type { Change, JD, Outreach, Resume } from '../ai/schemas'
import { estimateChances, type ChanceEstimate } from '../estimate/oa'
import type { Gap } from '../fix/fixer'
import { resumeToText } from '../lib/resumeText'
import type { ScoreReport } from '../score/scorer'
import { buildDocx } from './docx'
import { blocksToLatex } from './latex'
import { buildPdf } from './pdf'
import { blocksToMarkdown, fileSafe, outreachToBlocks, resumeToBlocks, textToBlocks } from './resumeDoc'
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
  /** The tailored resume as the user edited it (plain text); used for the tailored files when set. */
  editedText?: string
}

export interface RolePack { folder: string; fileName: string; files: ZipEntry[]; estimate: ChanceEstimate; bytes: Uint8Array }

export function slug(s: string): string {
  return s.normalize('NFKD').replace(/[^\w\s-]/g, '').trim().replace(/[\s_]+/g, '-').replace(/-+/g, '-').slice(0, 40) || 'role'
}

const companyOrRole = (jd: JD, company?: string) => company?.trim() || jd.company?.trim() || jd.title?.trim() || 'Role'

/** `<Name>_<Company or Role>_<date>` */
export function packFolder(name: string, jd: JD, company: string | undefined, when: Date): string {
  return `${fileSafe(name) || 'Resume'}_${fileSafe(companyOrRole(jd, company)) || 'Role'}_${when.toISOString().slice(0, 10)}`
}

export const cvFileName = (name: string, ext: string) => `CV_${fileSafe(name) || 'Resume'}_Tailored.${ext}`
export const outreachFileName = (company: string, ext: string) => `Outreach_${fileSafe(company) || 'Role'}.${ext}`

export function resumeToMarkdown(r: Resume): string {
  return blocksToMarkdown(resumeToBlocks(r))
}

/** The tailored resume in every download format; `editedText` (the user's own edits) wins over the structured resume. */
export function tailoredFiles(r: Resume, editedText?: string | null, when: Date = new Date()) {
  const edited = editedText?.trim() ? editedText.replace(/\r\n?/g, '\n').trim() : null
  const blocks = edited ? textToBlocks(edited) : resumeToBlocks(r)
  const title = r.name?.trim() || (blocks[0]?.kind === 'title' ? blocks[0].text : 'Resume')
  return {
    txt: (edited ?? resumeToText(r)) + '\n',
    md: blocksToMarkdown(blocks),
    tex: blocksToLatex(blocks),
    docx: () => buildDocx(blocks, when),
    pdf: () => buildPdf(blocks, { title: `${title} - CV` }),
  }
}

/** The referral email and both LinkedIn drafts as one document (three headed sections). */
export function outreachFiles(o: Outreach, company: string, when: Date = new Date()) {
  const blocks = outreachToBlocks(o, company)
  return {
    docx: () => buildDocx(blocks, when),
    pdf: () => buildPdf(blocks, { title: `Outreach drafts${company ? ` - ${company}` : ''}` }),
  }
}

function readme(i: RolePackInput, e: ChanceEstimate, names: { cv: string; tex: string; outreach: string[] }, when: Date): string {
  const company = i.company?.trim() || i.jd.company?.trim()
  const r = (x: { low: number; high: number; band: string }) => `${x.low}-${x.high}% (${x.band})`
  const gaps = i.gaps.filter((g, n) => i.gaps.findIndex((x) => x.term.toLowerCase() === g.term.toLowerCase()) === n)
  const L = [
    `Role pack: ${i.jd.title || 'Role'}${company ? ` at ${company}` : ''}`,
    `Generated ${when.toISOString().slice(0, 16).replace('T', ' ')} UTC by ats-score-builder.`,
    ...(i.jobUrl ? [`Job link: ${i.jobUrl}`] : []),
    '',
    `ATS score: ${i.before.total} -> ${i.after.total} / 100 (estimate; every employer's ATS works differently)`,
    `OA chance: ${r(e.oa)} cold, ${r(e.withReferral.oa)} with a referral (estimate)`,
    `Shortlist chance: ${r(e.shortlist)} cold, ${r(e.withReferral.shortlist)} with a referral (estimate)`,
    '',
    'FILES',
    `- ${names.cv}: your tailored CV, ready to upload`,
    `- ${names.tex}: the same CV as Overleaf LaTeX`,
    ...(names.outreach.length
      ? [`- ${names.outreach.join(' / ')}: referral email, LinkedIn connection note and LinkedIn message (drafts; edit, then send them yourself)`]
      : ['- Outreach drafts are not included: draft them in the app first, then download the pack again.']),
    '',
    'CHANGES MADE',
    ...(i.changes.length ? i.changes.map((c) => `- ${c.field}: ${c.reason}`) : ['- None: your original resume was kept.']),
    ...(i.guardViolations?.length ? [`- The AI rewrite was blocked and your original was kept: ${i.guardViolations.join('; ')}`] : []),
    '',
    'HONEST GAPS (add only what you really have)',
    ...(gaps.length ? gaps.map((g) => `- ${g.term}: ${g.reason}`) : ['- None found.']),
    '',
    'Open the .tex in Overleaf: New Project → Upload Project, or paste into main.tex; compile with pdfLaTeX.',
    '',
  ]
  return L.join('\n')
}

/**
 * One flat folder per role: the tailored CV (PDF + LaTeX), the outreach drafts (DOCX + PDF, when drafted) and a
 * short README.txt.
 */
export function buildRolePack(i: RolePackInput): RolePack {
  const when = i.generatedAt ?? new Date()
  const name = i.tailored.name || i.original.name
  const folder = packFolder(name, i.jd, i.company, when)
  const estimate = estimateChances(i.after, i.jd)
  const f = (file: string, data: string | Uint8Array): ZipEntry => ({ name: `${folder}/${file}`, data })
  const cv = tailoredFiles(i.tailored, i.editedText, when)
  const names = { cv: cvFileName(name, 'pdf'), tex: cvFileName(name, 'tex'), outreach: [] as string[] }
  const files: ZipEntry[] = [f(names.cv, cv.pdf()), f(names.tex, cv.tex)]
  if (i.outreach) {
    const company = companyOrRole(i.jd, i.company)
    const o = outreachFiles(i.outreach, company, when)
    names.outreach = [outreachFileName(company, 'docx'), outreachFileName(company, 'pdf')]
    files.push(f(names.outreach[0], o.docx()), f(names.outreach[1], o.pdf()))
  }
  files.push(f('README.txt', readme(i, estimate, names, when)))
  return { folder, fileName: `${folder}.zip`, files, estimate, bytes: createZip(files, when) }
}
