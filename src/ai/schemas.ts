import { z } from 'zod'

/* ---------- zod schemas: every backend response is validated before the app uses it ---------- */

const str = z.string().default('')
const optStr = z.string().nullish().transform((v) => v ?? undefined)
const strList = z.array(z.string()).default([])

export const ResumeSchema = z.object({
  name: str,
  email: str,
  phone: str,
  links: z.array(z.object({ label: str, url: str })).default([]),
  headline: str,
  summary: str,
  skills: z.array(z.object({ group: str, items: strList })).default([]),
  experience: z.array(z.object({
    title: str, company: str, location: optStr, start: str, end: str, bullets: strList,
  })).default([]),
  projects: z.array(z.object({ name: str, stack: strList, url: optStr, bullets: strList })).default([]),
  education: z.array(z.object({ degree: str, school: str, start: str, end: str, cgpa: optStr })).default([]),
  certifications: strList,
})
export type Resume = z.infer<typeof ResumeSchema>

const clampWeight = z.coerce.number().transform((n) => (n >= 2.5 ? 3 : n >= 1.5 ? 2 : 1))

export const JDSchema = z.object({
  title: str,
  company: optStr,
  seniority: str,
  yearsRequired: z.number().nullish().transform((v) => v ?? undefined),
  mustHave: strList,
  niceToHave: strList,
  responsibilities: strList,
  keywordsWithSynonyms: z.array(z.object({
    term: z.string(), synonyms: strList, weight: clampWeight,
  })).default([]),
})
export type JD = z.infer<typeof JDSchema>

export const FitStatus = z.enum(['met', 'partial', 'not_met'])
export type FitStatusT = z.infer<typeof FitStatus>

export const FitSchema = z.object({
  items: z.array(z.object({
    requirement: z.string(),
    status: FitStatus,
    evidence: z.string().nullish().transform((v) => v ?? null),
  })).default([]),
  titleDomainRelevance: z.coerce.number().transform((n) => Math.min(1, Math.max(0, n))).default(0),
  notes: str,
})
export type FitResult = z.infer<typeof FitSchema>

export const ChangeSchema = z.object({ field: str, before: str, after: str, reason: str })
export type Change = z.infer<typeof ChangeSchema>

export const GuardSchema = z.object({ ok: z.boolean(), violations: z.array(z.string()).default([]) })
export type Guard = z.infer<typeof GuardSchema>

/** Response of POST /api/fix/rewrite (the server already ran the fabrication guard and its one retry). */
export const RewriteResultSchema = z.object({
  resume: ResumeSchema,
  changes: z.array(ChangeSchema).default([]),
  guard: GuardSchema,
})
export type RewriteResult = z.infer<typeof RewriteResultSchema>

export const AnalyzeResultSchema = z.object({ resume: ResumeSchema, jd: JDSchema, fit: FitSchema })
export type AnalyzeResult = z.infer<typeof AnalyzeResultSchema>

/** Response of POST /api/outreach: drafts only, the app never sends them. */
export const OutreachSchema = z.object({
  referralEmail: z.object({ subject: str, body: str }),
  linkedinNote: str,
  linkedinMessage: str,
  guard: GuardSchema,
  source: z.enum(['ai', 'template']),
})
export type Outreach = z.infer<typeof OutreachSchema>
