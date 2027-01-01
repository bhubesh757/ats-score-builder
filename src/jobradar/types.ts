import { z } from 'zod'
import { AnalyzeResultSchema } from '../ai/schemas'

/* Job Radar types and response schemas, built from docs/job-radar/API.md.
   Every response is validated with zod before the page uses it (same approach as src/ai/schemas.ts). */

const str = z.string().nullish().transform((v) => v ?? '')
const strList = z.array(z.string()).nullish().transform((v) => v ?? [])
const optIso = z.string().nullish().transform((v) => v ?? null)
const optNum = z.number().nullish().transform((v) => v ?? null)
const num = z.number()

export const DECISIONS = ['match', 'review', 'rejected'] as const
export const JOB_STATUSES = [
  'new', 'shortlisted', 'dismissed', 'sent_to_applyforge', 'applied',
  'assessment', 'interview', 'offer', 'rejected',
] as const
export const RUN_STATUSES = ['queued', 'running', 'success', 'partial', 'failed', 'interrupted', 'skipped'] as const

export const DecisionSchema = z.enum(DECISIONS)
export const JobStatusSchema = z.enum(JOB_STATUSES)
export const RunStatusSchema = z.enum(RUN_STATUSES)
export type Decision = z.infer<typeof DecisionSchema>
export type JobStatus = z.infer<typeof JobStatusSchema>
export type RunStatus = z.infer<typeof RunStatusSchema>

export const JobLinkSchema = z.object({ source: str, url: z.string() })
export type JobLink = z.infer<typeof JobLinkSchema>

export const ValidityCheckSchema = z.object({
  status: z.enum(['ok', 'warn', 'error']),
  code: z.string(),
  label: z.string(),
})
export type ValidityCheck = z.infer<typeof ValidityCheckSchema>

export const JOB_BUCKETS = ['today', 'strong', 'good', 'stretch', 'low', 'needs_jd', 'invalid'] as const
export type JobBucket = (typeof JOB_BUCKETS)[number]
export type JobValidity = 'valid' | 'caution' | 'needs_jd' | 'invalid'
export type WorkMode = 'remote' | 'hybrid' | 'onsite' | 'unknown'

export const JobSummarySchema = z.object({
  id: z.string(),
  company: str,
  title: str,
  location: str,
  postedAt: optIso,
  score: num,
  decision: DecisionSchema,
  rejectReason: str,
  reason: str,
  status: JobStatusSchema,
  sources: strList,
  links: z.array(JobLinkSchema).nullish().transform((v) => v ?? []),
  matchedSkills: strList,
  missingSkills: strList,
  minExperience: optNum,
  salary: str,
  closed: z.boolean().nullish().transform((v) => v ?? false),
  applyforgeJobId: z.string().nullish().transform((v) => v ?? null),
  firstSeenAt: str,
  lastSeenAt: str,
  // v2 validation, bucketing & enrichment (optional for backward compatibility with older fixtures)
  validity: z.enum(['valid', 'caution', 'needs_jd', 'invalid']).optional(),
  validityReason: z.string().optional(),
  bucket: z.enum(['strong', 'good', 'stretch', 'low', 'needs_jd', 'invalid']).optional(),
  checks: z.array(ValidityCheckSchema).optional(),
  ghostScore: z.number().optional(),
  scamFlags: z.array(z.string()).optional(),
  isAgency: z.boolean().optional(),
  directApply: z.boolean().optional(),
  workMode: z.enum(['remote', 'hybrid', 'onsite', 'unknown']).optional(),
  salaryLpa: z.string().optional(),
  whyNotHigher: z.array(z.string()).optional(),
  dateGroup: z.string().optional(),
  ageDays: z.number().nullish(),
})
export type JobSummary = z.infer<typeof JobSummarySchema>

export const ScoreBreakdownSchema = z.object({
  skills: num, experience: num, title: num, domain: num, company: num,
})
export type ScoreBreakdown = z.infer<typeof ScoreBreakdownSchema>

export const RequirementsSchema = z.object({
  mustHave: strList, niceToHave: strList, matched: strList, gaps: strList, minExperience: optNum,
})
export type Requirements = z.infer<typeof RequirementsSchema>

export const JobEventSchema = z.object({ from: str, to: str, at: str })
export type JobEvent = z.infer<typeof JobEventSchema>

export const JobDetailSchema = JobSummarySchema.extend({
  jdText: str,
  requirements: RequirementsSchema,
  breakdown: ScoreBreakdownSchema,
  events: z.array(JobEventSchema).nullish().transform((v) => v ?? []),
})
export type JobDetail = z.infer<typeof JobDetailSchema>

export const RunSchema = z.object({
  id: num,
  trigger: z.enum(['schedule', 'manual']),
  status: RunStatusSchema,
  startedAt: str,
  finishedAt: optIso,
  durationMs: optNum,
  fetched: num,
  newJobs: num,
  matched: num,
  error: str,
  flowId: z.string().optional(),
})
export type Run = z.infer<typeof RunSchema>

export const RunSourceSchema = z.object({
  source: z.string(),
  status: z.enum(['ok', 'failed', 'skipped']),
  fetched: num,
  durationMs: num,
  errorCode: str,
  errorText: str,
})
export type RunSource = z.infer<typeof RunSourceSchema>

export const LOG_LEVELS = ['debug', 'info', 'warning', 'error'] as const
export const RunLogSchema = z.object({
  at: str, level: z.enum(LOG_LEVELS), stage: str, source: str, message: str,
})
export type RunLog = z.infer<typeof RunLogSchema>
export type LogLevel = RunLog['level']

export const AgentStepSchema = z.object({
  agent: z.string(),
  model: str,
  status: z.enum(['ok', 'failed', 'skipped']),
  itemsIn: num,
  itemsOut: num,
  llmCalls: num,
  durationMs: num,
  note: str,
})
export type AgentStep = z.infer<typeof AgentStepSchema>

/** One plugin instance's part in a run (FLOW-SPEC 6.1). */
export const RunStepSchema = z.object({
  seq: num,
  instanceId: z.string(),
  pluginId: z.string(),
  name: z.string(),
  kind: z.enum(['source', 'step', 'output']),
  status: z.enum(['ok', 'failed', 'skipped']),
  itemsIn: num,
  itemsOut: num,
  llmCalls: num,
  durationMs: num,
  errorCode: str,
  errorText: str,
  note: str,
})
export type RunStep = z.infer<typeof RunStepSchema>

export const RunDetailSchema = RunSchema.extend({
  steps: z.array(RunStepSchema).default([]),
  sources: z.array(RunSourceSchema).nullish().transform((v) => v ?? []),
  logs: z.array(RunLogSchema).nullish().transform((v) => v ?? []),
  agents: z.array(AgentStepSchema).nullish().transform((v) => v ?? []),
})
export type RunDetail = z.infer<typeof RunDetailSchema>

export const TotalsSchema = z.object({
  runs: num, success: num, partial: num, failed: num, interrupted: num, skipped: num,
})
export type Totals = z.infer<typeof TotalsSchema>

export const AlertSchema = z.object({
  kind: z.enum(['missed_run', 'source_unhealthy', 'auth_needed']),
  message: z.string(),
  source: z.string().nullish().transform((v) => v ?? undefined),
})
export type Alert = z.infer<typeof AlertSchema>

export const ScheduleSchema = z.object({ hours: z.array(num), timezone: z.string() })
export type Schedule = z.infer<typeof ScheduleSchema>

export const StatusSchema = z.object({
  enabled: z.boolean(),
  paused: z.boolean(),
  schedulerRunning: z.boolean(),
  schedule: ScheduleSchema,
  lastRun: RunSchema.nullish().transform((v) => v ?? null),
  lastSuccessAt: optIso,
  nextRunAt: optIso,
  activeRunId: optNum,
  alerts: z.array(AlertSchema).nullish().transform((v) => v ?? []),
  totals: TotalsSchema,
  llm: z.object({ provider: str, model: str }),
})
export type Status = z.infer<typeof StatusSchema>

export const FiltersSchema = z.object({
  roles: z.array(z.string()),
  maxMinExperience: num,
  stretchExperience: num,
  locations: z.array(z.string()),
  companiesAllow: z.array(z.string()),
  companiesBlock: z.array(z.string()),
  blockWords: z.array(z.string()),
  maxAgeDays: num,
  skills: z.array(z.string()),
  thresholds: z.object({ match: num, review: num }),
})
export type Filters = z.infer<typeof FiltersSchema>

export const SourcesSchema = z.object({
  samples: z.object({ enabled: z.boolean() }),
  greenhouse: z.array(z.string()),
  lever: z.array(z.string()),
  ashby: z.array(z.string()),
  adzuna: z.object({
    enabled: z.boolean(), country: z.string(), what: z.string(), where: z.string(), maxDaysOld: num, pages: num,
  }),
  gmail: z.object({ enabled: z.boolean(), query: z.string() }),
})
export type Sources = z.infer<typeof SourcesSchema>

export const SettingsSchema = z.object({
  filters: FiltersSchema,
  sources: SourcesSchema,
  schedule: ScheduleSchema,
  llm: z.object({ maxCallsPerRun: num, triageReview: z.boolean() }),
})
export type Settings = z.infer<typeof SettingsSchema>

/* ---------- endpoint response envelopes ---------- */

export const JobFacetsSchema = z.object({
  totalAll: num,
  decisions: z.object({ match: num, review: num, rejected: num }),
  statuses: z.record(z.string(), num).default({}),
  sources: z.record(z.string(), num).default({}),
  remote: num,
  closed: num,
  fresh24h: num,
  fresh7d: num,
  // v2 optional facets
  buckets: z.object({
    strong: num, good: num, stretch: num, low: num, needs_jd: num, invalid: num, today: num,
  }).optional(),
  workModes: z.object({
    remote: num, hybrid: num, onsite: num, unknown: num,
  }).optional(),
  directApply: num.optional(),
  scamFlagged: num.optional(),
  ghostFlagged: num.optional(),
  todayIso: z.string().optional(),
})
export type JobFacets = z.infer<typeof JobFacetsSchema>

export const JobListSchema = z.object({
  items: z.array(JobSummarySchema), total: num, page: num, pageSize: num,
  facets: JobFacetsSchema.optional(),
})
export type JobList = z.infer<typeof JobListSchema>

export const BulkStatusResultSchema = z.object({ updated: num, skipped: num })
export type BulkStatusResult = z.infer<typeof BulkStatusResultSchema>

export const ExpandedRolesSchema = z.object({
  roles: z.array(z.string()),
  keywords: z.array(z.string()),
  queries: z.array(z.string()),
  fromAi: z.boolean(),
})
export type ExpandedRoles = z.infer<typeof ExpandedRolesSchema>

export const SourceCoverageItemSchema = z.object({
  id: z.string(),
  label: z.string(),
  kind: z.string(),
  enabled: z.boolean(),
  needsKey: z.boolean(),
  configured: z.boolean(),
  hasKey: z.boolean(),
  jobs: num,
  note: str,
})
export type SourceCoverageItem = z.infer<typeof SourceCoverageItemSchema>

export const SourceCoverageSchema = z.object({
  items: z.array(SourceCoverageItemSchema),
  hasJsearchKey: z.boolean(),
  hasGmailKey: z.boolean(),
  missingFree: z.array(z.string()),
  totalJobs: num,
})
export type SourceCoverage = z.infer<typeof SourceCoverageSchema>

export const EnableFreeResultSchema = z.object({
  ok: z.boolean(),
  added: z.array(z.string()),
  enabled: z.array(z.string()),
})
export type EnableFreeResult = z.infer<typeof EnableFreeResultSchema>

export const ApplyForgeResultSchema = z.object({
  ok: z.literal(true), applyforgeJobId: z.string(), alreadySent: z.boolean(),
})
export type ApplyForgeResult = z.infer<typeof ApplyForgeResultSchema>

export const CheckLinksResultSchema = z.object({ checked: num, closed: num })
export type CheckLinksResult = z.infer<typeof CheckLinksResultSchema>

export const RunListSchema = z.object({ items: z.array(RunSchema), total: num, totals: TotalsSchema })
export type RunList = z.infer<typeof RunListSchema>

export const StartRunResultSchema = z.object({ runId: num })
export type StartRunResult = z.infer<typeof StartRunResultSchema>

export const PreviewResultSchema = z.object({
  total: num, match: num, review: num, rejected: num,
  changed: z.array(z.object({
    id: z.string(), title: str, company: str, from: DecisionSchema, to: DecisionSchema,
  })),
})
export type PreviewResult = z.infer<typeof PreviewResultSchema>

export const SkillGapsSchema = z.object({
  items: z.array(z.object({ skill: z.string(), count: num })), basedOn: num,
})
export type SkillGaps = z.infer<typeof SkillGapsSchema>

export const SourceHealthSchema = z.object({
  items: z.array(z.object({
    source: z.string(),
    lastStatus: str,
    consecutiveFailures: num,
    consecutiveZero: num,
    healthy: z.boolean(),
    message: str,
  })),
})
export type SourceHealth = z.infer<typeof SourceHealthSchema>
export type SourceHealthItem = SourceHealth['items'][number]

export const DigestSchema = z.object({
  since: optIso, count: num, subject: str, text: str, html: str,
})
export type Digest = z.infer<typeof DigestSchema>

export const MarkSentResultSchema = z.object({ sentAt: z.string() })
export type MarkSentResult = z.infer<typeof MarkSentResultSchema>

export const ProfileSuggestionSchema = z.object({ skills: z.array(z.string()), years: optNum })
export type ProfileSuggestion = z.infer<typeof ProfileSuggestionSchema>

export const PeopleSchema = z.object({
  company: str,
  fromAi: z.boolean(),
  targets: z.array(z.object({ title: z.string(), why: str, linkedin: str, google: str })),
  note: str,
  companyPeople: str,
})
export type People = z.infer<typeof PeopleSchema>

/** POST /jobs/{id}/fit: the same analysis as POST /api/analyze, plus the job's id and description. */
export const FitCheckSchema = AnalyzeResultSchema.extend({ jobId: z.string(), jdText: z.string() })
export type FitCheck = z.infer<typeof FitCheckSchema>

/* ---------- v2 website scan, search-all, watchlist, views, analytics ---------- */

export const DetectedAtsSchema = z.object({
  provider: z.string(),
  slug: z.string(),
})

export const ScanWebsiteResultSchema = z.object({
  url: z.string(),
  steps: z.array(z.string()).default([]),
  detectedAts: z.array(DetectedAtsSchema).default([]),
  warnings: z.array(z.string()).default([]),
  discovered: num,
  saved: num,
  buckets: z.record(z.string(), num).default({}),
  jobs: z.array(JobSummarySchema).default([]),
})
export type ScanWebsiteResult = z.infer<typeof ScanWebsiteResultSchema>

export const SearchAllSourceResultSchema = z.object({
  source: z.string(),
  label: z.string(),
  status: z.string(),
  fetched: num,
  message: str,
})

export const SearchAllResultSchema = z.object({
  title: str,
  expandedRoles: z.array(z.string()).default([]),
  fromAi: z.boolean(),
  results: z.array(SearchAllSourceResultSchema).default([]),
  fetched: num,
  saved: num,
  buckets: z.record(z.string(), num).default({}),
  portalLinks: z.array(z.object({ portal: z.string(), url: z.string() })).default([]),
})
export type SearchAllResult = z.infer<typeof SearchAllResultSchema>

export const WatchlistSiteSchema = z.object({
  id: num,
  url: z.string(),
  label: str,
  detectedAts: z.array(DetectedAtsSchema).default([]),
  lastScannedAt: optIso,
  lastJobCount: num,
  lastStatus: str,
  enabled: z.boolean(),
  createdAt: str,
})
export type WatchlistSite = z.infer<typeof WatchlistSiteSchema>

export const WatchlistListSchema = z.object({
  items: z.array(WatchlistSiteSchema),
})

export const SavedViewSchema = z.object({
  id: num,
  name: z.string(),
  query: z.record(z.string(), z.unknown()).default({}),
  createdAt: str,
})
export type SavedView = z.infer<typeof SavedViewSchema>

export const SavedViewListSchema = z.object({
  items: z.array(SavedViewSchema),
})

export const JobRadarAnalyticsSchema = z.object({
  totalJobs: num,
  funnel: z.array(z.object({ stage: z.string(), count: num })),
  daily: z.array(z.object({ date: z.string(), count: num })),
  sources: z.array(z.object({
    source: z.string(),
    total: num,
    avgScore: num,
    validPct: num,
    ghostPct: num,
    invalid: num,
    strong: num,
  })),
  facets: JobFacetsSchema,
})
export type JobRadarAnalytics = z.infer<typeof JobRadarAnalyticsSchema>

/* ---------- AI Copilot & SDK setup ---------- */

export const ParsedQuerySchema = z.object({
  q: str,
  searchTitle: str,
  location: str,
  bucket: z.enum(['', 'today', 'strong', 'good', 'stretch', 'low', 'needs_jd', 'invalid']).default(''),
  validity: z.enum(['', 'valid', 'caution', 'needs_jd', 'invalid']).default(''),
  workMode: z.enum(['', 'remote', 'hybrid', 'onsite']).default(''),
  maxAgeDays: optNum,
  minScore: optNum,
  directOnly: z.boolean().default(false),
  hideClosed: z.boolean().default(false),
  sort: z.enum(['newest', 'score', 'ghost', 'seen', 'company']).default('newest'),
  explanation: str,
  fromAi: z.boolean(),
})
export type ParsedQuery = z.infer<typeof ParsedQuerySchema>

export const AiAuditSchema = z.object({
  verdict: z.enum(['valid', 'caution', 'needs_jd', 'invalid']),
  confidence: num,
  ghostRisk: num,
  isScamRisk: z.boolean(),
  summary: str,
  redFlags: z.array(z.string()).default([]),
  greenFlags: z.array(z.string()).default([]),
  whyNotHigher: z.array(z.string()).default([]),
  tailorTips: z.array(z.string()).default([]),
  fromAi: z.boolean(),
})
export type AiAudit = z.infer<typeof AiAuditSchema>

export const AiPitchSchema = z.object({
  subject: str,
  recruiterNote: str,
  coverBlurb: str,
  interviewFocus: z.array(z.string()).default([]),
  fromAi: z.boolean(),
})
export type AiPitch = z.infer<typeof AiPitchSchema>

export const AiBriefSchema = z.object({
  headline: str,
  topPicks: z.array(z.object({
    id: z.string(),
    title: str,
    company: str,
    score: num,
    reason: str,
  })).default([]),
  skipOrCaution: z.array(z.string()).default([]),
  topSkillGap: str,
  actionPlan: z.array(z.string()).default([]),
  fromAi: z.boolean(),
})
export type AiBrief = z.infer<typeof AiBriefSchema>

export const SdkInfoSchema = z.object({
  sdkModule: z.string(),
  cliModule: z.string(),
  envVars: z.array(z.object({
    name: z.string(),
    configured: z.boolean(),
    purpose: str,
  })).default([]),
  freeSourcesAlwaysOn: z.array(z.string()).default([]),
  watchlistCount: num,
  pythonSnippet: str,
  cliCommands: z.array(z.string()).default([]),
})
export type SdkInfo = z.infer<typeof SdkInfoSchema>

export type JobSort = 'score' | 'newest' | 'seen' | 'company' | 'ghost'

/** Query for GET /jobs. Empty values are left out of the query string. */
export interface JobsQuery {
  status?: JobStatus | ''
  decision?: Decision | ''
  minScore?: number | null
  source?: string
  /** Drops jobs whose sources are all of this kind (e.g. "sample"); totals reflect it. */
  excludeSource?: string
  q?: string
  sort?: JobSort
  maxAgeDays?: number | null
  remoteOnly?: boolean
  hideClosed?: boolean
  hideRejected?: boolean
  bucket?: JobBucket | ''
  validity?: JobValidity | ''
  workMode?: WorkMode | ''
  directOnly?: boolean
  page?: number
  pageSize?: number
}
