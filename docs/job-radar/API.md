# Job Radar API contract

## Deviations from FLOW-SPEC

No route or response shape differs from section 6. These behaviours differ from, or are not said by, the spec:

1. **Storage:** `run_sources.instance_id` (5.1) was not added. The previous build inserts into `run_sources`
   positionally, so the extra column would break the rollback promised in 5.2. `run_steps` records the instance.
2. **The Muse** answered 404 (not the 403 in 2.2) on the live test, so it reports `not_found`.
3. **422, not 400,** when a request body is not a JSON object at all (the app's existing handler). Everything else
   these routes reject is 400, including `/custom-plugins/validate` with an unknown template or missing keys.
4. **Run steps:** disabled instances get no row (`skipped` is never sent). For outputs `itemsIn` counts every job
   that reached it, rejected ones included (Store saves them with the reason), and `itemsOut` is what was delivered.
5. **Logging:** the `httpx` and `httpcore` loggers are set to WARNING, because they print full URLs (keys included).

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
  flowId: string                                   // "default" for runs from before flows
}
interface RunSource { source: string; status: 'ok' | 'failed' | 'skipped'; fetched: number; durationMs: number; errorCode: string; errorText: string }
interface RunLog { at: string; level: 'debug' | 'info' | 'warning' | 'error'; stage: string; source: string; message: string }
interface AgentStep { agent: string; model: string; status: 'ok' | 'failed' | 'skipped'; itemsIn: number; itemsOut: number; llmCalls: number; durationMs: number; note: string }
interface RunStep {
  seq: number; instanceId: string; pluginId: string; name: string; kind: 'source' | 'step' | 'output'
  status: 'ok' | 'failed' | 'skipped'; itemsIn: number; itemsOut: number; llmCalls: number; durationMs: number
  errorCode: string; errorText: string; note: string
}
interface RunDetail extends Run { sources: RunSource[]; logs: RunLog[]; agents: AgentStep[]; steps: RunStep[] }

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
| GET | `/jobs?status=&decision=&minScore=&source=&q=&excludeSource=&page=1&pageSize=50` | | `{items: JobSummary[], total, page, pageSize}` (sorted by score desc, then lastSeenAt desc) |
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

`excludeSource=sample` leaves out jobs whose sources are all `sample` or `sample:*`; a job also seen on another
source stays. `total` and the pages reflect the filter.

Job status moves allowed (`PATCH`):
`new → shortlisted | dismissed`, `dismissed → new`, `shortlisted → new | dismissed | sent_to_applyforge`,
`sent_to_applyforge → applied | shortlisted`, `applied → assessment | interview | rejected`,
`assessment → interview | rejected`, `interview → offer | rejected`.

## Flow tab routes

Types (`PluginInfo`, `Flow`, `TestResult`, `CustomPlugin`, `CustomDefinition`) and examples: `FLOW-SPEC.md`
sections 4 and 6. `GET /runs` also accepts `?flowId=`; `POST /runs` runs the `default` flow. `/settings` reads and
writes the `d-*` instances of the `default` flow.

| Method, path | Request | Response / errors |
|---|---|---|
| GET `/plugins` | | `{items: PluginInfo[]}`, built-in first |
| PUT `/plugins/{id}/secrets` | `{secrets: {name: string \| null}}` | `PluginInfo`; `null` removes, names left out are kept; built-ins only (404 otherwise) |
| POST `/plugins/{id}/test` | `{config, limit?: 1-20, send?}` | `TestResult` (200 also when the plugin fails); 400 `config: <field>: <rule>` |
| GET / POST `/flows` | POST `{name, instances?, schedule?, llm?}` | `{items: (Flow & {lastRun, nextRunAt})[]}` / 201 `Flow` |
| GET / PUT / DELETE `/flows/{id}` | PUT `{name, instances, schedule, llm, baseUpdatedAt?}` | `Flow`; 409 `conflict` if `baseUpdatedAt` is stale; 400 `instance <instanceId>: <field>: <rule>`; DELETE 409 for `default` or while running |
| POST `/flows/{id}/run` | `{}` | 202 `{runId}`; 409 while any run is active |
| GET / POST `/custom-plugins` | POST `{template, definition, secrets?}` | `{items: CustomPlugin[]}` / 201 `CustomPlugin` |
| GET `/custom-plugins/templates` | | `{items: [{template, name, description, kind, starter, jsonSchema}]}` |
| POST `/custom-plugins/validate` | `{template, definition}` | 200 `{ok, issues: [{path, message}]}`; 400 only if malformed |
| POST `/custom-plugins/test` | `{template, definition, config, secrets?, id?, limit?, send?}` | `TestResult`; 400 invalid definition |
| POST `/custom-plugins/import` | export document | 201 `CustomPlugin`, new id if taken, no secrets |
| GET / PUT / DELETE `/custom-plugins/{id}` | PUT `{definition, secrets?}` | `CustomPlugin`; DELETE `{ok}`, 409 naming the flows that use it |
| POST `/custom-plugins/{id}/test` | `{config, limit?, send?}` | `TestResult` |
| GET `/custom-plugins/{id}/export` | | `{jobradarPlugin: 1, template, definition}` |

`baseUpdatedAt` is the flow's `updatedAt` as the editor loaded it. If it differs from the stored value the save
is refused with `409 {"error":{"kind":"conflict","message":"This flow changed elsewhere."}}`; without it the save
always goes through.

`/custom-plugins/validate` also reports what the network guard would refuse, judged from the text alone (no DNS):
plain http, other ports, private or local addresses and internal names, as issues on `spec.url` or
`allowedHosts.<n>`.

Model calls: in a flow with AI triage, a quarter of `maxCallsPerRun` (at most 10) is kept for triage; the run log
records the split.

Test and import routes are rate limited (`RATE_LIMIT_PER_MINUTE`). Secrets are never returned. Changing
`spec.url`, `spec.query` or `allowedHosts` of a custom plugin removes its saved secrets first, then stores any
sent in the same request.

## Server settings added for flows

| Variable | Use |
|---|---|
| `SETTINGS_SECRET` | needed to save any plugin secret |
| `JSEARCH_API_KEY` | fallback key for the LinkedIn, Naukri, Indeed (Google Jobs) source (RapidAPI JSearch) |
| `JOOBLE_API_KEY` | fallback for the Jooble source (`ADZUNA_*` and `GMAIL_ACCESS_TOKEN` also still work) |
| `JOBRADAR_ALLOW_HTTP` | allow plain http outbound (default off) |
| `JOBRADAR_ALLOW_PRIVATE_NETWORKS` | allow private, loopback and link-local addresses (default off) |

Outbound plugin, paste-a-link and check-links requests are https to public addresses only, so an `http://` link is
no longer fetched or checked unless `JOBRADAR_ALLOW_HTTP=true`.
