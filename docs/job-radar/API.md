# Job Radar API contract

Base path: `/api/jobradar`. JSON in and out, camelCase field names (same convention as the rest of the ATS API).

Auth: when the server sets `JOBRADAR_TOKEN`, every Job Radar call needs `Authorization: Bearer <token>`.
Without it the call gets `401 {"error":{"kind":"auth","message":"..."}}`. When Job Radar is disabled
(`JOBRADAR_ENABLED=false`) every call gets `404 {"error":{"kind":"not_found",...}}`.

Errors always look like `{"error": {"kind": string, "message": string}}` (same as the existing API).

## Types

```ts
type Decision = 'match' | 'review' | 'rejected'
type JobStatus = 'new' | 'shortlisted' | 'dismissed' | 'sent_to_applyforge' | 'applied'
               | 'assessment' | 'interview' | 'offer' | 'rejected'
type RunStatus = 'queued' | 'running' | 'success' | 'partial' | 'failed' | 'interrupted' | 'skipped'

interface JobLink { source: string; url: string }

interface JobSummary {
  id: string; company: string; title: string; location: string
  postedAt: string | null          // ISO datetime
  score: number                    // 0-100
  decision: Decision
  rejectReason: string             // '' unless rejected; e.g. "blocked word: campus only"
  reason: string                   // match reason, e.g. "Matched Python, MCP; missing Kubernetes"
  status: JobStatus
  sources: string[]                // e.g. ['greenhouse', 'adzuna']
  links: JobLink[]
  matchedSkills: string[]; missingSkills: string[]
  minExperience: number | null
  salary: string                   // '' when unknown
  closed: boolean                  // link stopped working
  applyforgeJobId: string | null
  firstSeenAt: string; lastSeenAt: string
}

interface ScoreBreakdown { skills: number; experience: number; title: number; domain: number; company: number }
interface Requirements { mustHave: string[]; niceToHave: string[]; matched: string[]; gaps: string[]; minExperience: number | null }
interface JobEvent { from: string; to: string; at: string }

interface JobDetail extends JobSummary {
  jdText: string; requirements: Requirements; breakdown: ScoreBreakdown; events: JobEvent[]
}

interface Run {
  id: number; trigger: 'schedule' | 'manual'; status: RunStatus
  startedAt: string; finishedAt: string | null; durationMs: number | null
  fetched: number; newJobs: number; matched: number; error: string
}
interface RunSource { source: string; status: 'ok' | 'failed' | 'skipped'; fetched: number; durationMs: number; errorCode: string; errorText: string }
interface RunLog { at: string; level: 'debug' | 'info' | 'warning' | 'error'; stage: string; source: string; message: string }
interface AgentStep { agent: string; model: string; status: 'ok' | 'failed' | 'skipped'; itemsIn: number; itemsOut: number; llmCalls: number; durationMs: number; note: string }
interface RunDetail extends Run { sources: RunSource[]; logs: RunLog[]; agents: AgentStep[] }

interface Totals { runs: number; success: number; partial: number; failed: number; interrupted: number; skipped: number }
interface Alert { kind: 'missed_run' | 'source_unhealthy' | 'auth_needed'; message: string; source?: string }

interface Status {
  enabled: boolean; paused: boolean; schedulerRunning: boolean
  schedule: { hours: number[]; timezone: string }
  lastRun: Run | null; lastSuccessAt: string | null; nextRunAt: string | null; activeRunId: number | null
  alerts: Alert[]; totals: Totals
  llm: { provider: string; model: string }
}

interface Filters {
  roles: string[]; maxMinExperience: number; stretchExperience: number
  locations: string[]; companiesAllow: string[]; companiesBlock: string[]
  blockWords: string[]; maxAgeDays: number; skills: string[]
  thresholds: { match: number; review: number }
}
interface Sources {
  samples: { enabled: boolean }              // saved sample feeds, for demos and offline use
  greenhouse: string[]; lever: string[]; ashby: string[]   // board tokens / company slugs
  adzuna: { enabled: boolean; country: string; what: string; where: string; maxDaysOld: number; pages: number }
  gmail: { enabled: boolean; query: string }  // read-only LinkedIn / Naukri alert mails
}
interface Settings {
  filters: Filters; sources: Sources
  schedule: { hours: number[]; timezone: string }
  llm: { maxCallsPerRun: number; triageReview: boolean }
}
```

## Endpoints

| Method | Path | Body | Returns |
|---|---|---|---|
| GET | `/status` | | `Status` |
| POST | `/pause` | `{paused: boolean}` | `Status` |
| GET | `/jobs?status=&decision=&minScore=&source=&q=&page=1&pageSize=50` | | `{items: JobSummary[], total, page, pageSize}` (sorted by score desc, then lastSeenAt desc) |
| GET | `/jobs/{id}` | | `JobDetail` |
| PATCH | `/jobs/{id}` | `{status: JobStatus}` | `JobDetail`; `409` if the move is not allowed |
| POST | `/jobs/{id}/applyforge` | | `{ok: true, applyforgeJobId, alreadySent: boolean}`; `502 {kind:'network'}` if ApplyForge is unreachable (job stays shortlisted) |
| POST | `/jobs/paste` | `{url: string, text?: string}` | `JobDetail` (paste-a-link) |
| POST | `/jobs/check-links` | | `{checked: number, closed: number}` |
| GET | `/runs?page=1&pageSize=20` | | `{items: Run[], total, totals: Totals}` (newest first) |
| GET | `/runs/{id}` | | `RunDetail` |
| POST | `/runs` | | `202 {runId}`; `409 {kind:'conflict'}` while a run is active |
| GET | `/settings` | | `Settings` |
| PUT | `/settings` | `Settings` | `Settings` |
| POST | `/settings/preview` | `{filters: Filters}` | `{total, match, review, rejected, changed: {id, title, company, from: Decision, to: Decision}[]}` |
| GET | `/insights/skill-gaps?limit=10` | | `{items: {skill, count}[], basedOn: number}` |
| GET | `/insights/sources` | | `{items: {source, lastStatus, consecutiveFailures, consecutiveZero, healthy, message}[]}` |
| GET | `/digest` | | `{since: string \| null, count, subject, text, html}` (jobs new since the last digest) |
| POST | `/digest/mark-sent` | | `{sentAt}` |
| POST | `/profile/from-resume` | `{resumeText}` | `{skills: string[], years: number \| null}` (suggestion only; not saved) |

Job status moves allowed (`PATCH`):
`new → shortlisted | dismissed`, `dismissed → new`, `shortlisted → new | dismissed | sent_to_applyforge`,
`sent_to_applyforge → applied | shortlisted`, `applied → assessment | interview | rejected`,
`assessment → interview | rejected`, `interview → offer | rejected`.
