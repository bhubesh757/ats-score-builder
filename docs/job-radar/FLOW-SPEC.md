# Job Radar Flow: plugins, flows and the custom plugin builder

Status: ready to build. Branch `feature/job-radar`. Written 2026-12-31.
Backend and frontend build in parallel from this file. **Section 6 is the only source of truth for the API.**
No new dependencies (Python or npm) and no third-party plugin platforms. `defusedxml` is not in
`backend/requirements.txt`, so XML is hardened with the stdlib (section 4.3).

## 0. Goal, non-goals, approach

**Goal.** A "Flow" tab where the user assembles plugins (job sources, steps, outputs) into flows, runs them on real
data, and builds their own plugins through forms.

**Non-goals.** Scraping or logging in to Naukri/LinkedIn/Indeed/Foundit; running user code; branching/DAG flows;
stdio MCP servers; MCP OAuth; multi-user; a plugin marketplace; sending email.

**Approach.** A linear flow (sources, then steps, then outputs) executed by the existing `Runner`, with built-in
plugins as thin adapters over the existing sources and agents. Rejected alternatives:
- *DAG editor:* branching has no stated need, and costs a graph UI and a scheduler rewrite.
- *Python plugin files uploaded by the user:* arbitrary code execution in a service holding the user's API keys.
- *Flows as more fields on `JobRadarSettings`:* cannot express several instances, order or user plugins.

**Assumptions.** One user, one web process runs the scheduler, SQLite, personal (non-commercial) use of the public
APIs. The AI key saved in Preferences (`runner.llm()`) is the only model key used; no new key is introduced.

## 1. Plugin contract

### 1.1 Layout (all new unless marked)

```
backend/app/jobradar/
  plugins/__init__.py     registry(): {id: Plugin}; load custom plugins from the store
  plugins/base.py         Manifest, Protocols, PluginContext, PluginError
  plugins/schema.py       configSchema validator (the subset in 1.3)
  plugins/netguard.py     SafeHttp (section 4.8)
  plugins/secrets.py      SecretStore (KeyBox) and redact()
  plugins/pathlang.py     path language (4.1)
  plugins/template.py     {{...}} substitution (4.1)
  plugins/builtin/        sources.py, more_sources.py, steps.py, outputs.py
  plugins/custom/         models.py, http_json.py, rss.py, rule.py, ai.py, webhook.py, mcp.py, regex_worker.py
  flows.py                Flow models, default flow, settings projection
  flow_api.py             new routes (included from api.py)
```

`sources/*.py` stay. Existing classes, parsers and tests are not rewritten; `build_sources` remains.

### 1.2 Manifest and Protocols (`plugins/base.py`)

```python
Kind = Literal["source", "step", "output"]

class SecretSpec(BaseModel):
    name: str                 # ^[A-Za-z][A-Za-z0-9_]{0,39}$
    label: str
    required: bool = True

class Manifest(BaseModel):
    id: str                   # builtin: ^[a-z][a-z0-9_]{1,39}$ ; custom: ^custom\.[a-z0-9-]{1,40}$
    name: str
    kind: Kind
    origin: Literal["builtin", "custom"]
    description: str
    version: int = 1
    configSchema: dict
    secrets: list[SecretSpec] = []
    network: list[str] = []   # exact hosts, or "*.example.com"; [] = no network
    attribution: str = ""     # shown next to results, e.g. "Jobs from Remotive"
    experimental: bool = False

class PluginError(SourceError): ...   # reuses codes; adds "blocked" | "too_large" | "llm"

@dataclass
class PluginContext:
    source: SourceContext                 # built-in adapters pass this to existing classes
    http: SafeHttp
    secrets: dict[str, str]               # only this manifest's secrets
    agent: AgentContext | None            # None when testing a source
    log: Callable[[str, str], None]       # (level, message); runs redact()
    warn: Callable[[str], None]
    now: datetime
    instance_id: str
    preview: bool = False                 # test run: no DB writes, no webhook delivery
    llm_calls: int = 0

class SourcePlugin(Protocol):
    manifest: Manifest
    async def fetch(self, config: dict, ctx: PluginContext, since: datetime) -> list[RawJob]: ...

class StepPlugin(Protocol):
    manifest: Manifest
    async def apply(self, config: dict, ctx: PluginContext, items: list[Candidate]) -> list[Candidate]: ...

@dataclass
class EmitResult:
    delivered: int = 0
    note: str = ""
    preview: Any = None                   # what would be sent, when ctx.preview

class OutputPlugin(Protocol):
    manifest: Manifest
    async def emit(self, config: dict, ctx: PluginContext, items: list[Candidate]) -> EmitResult: ...
```

`config` is validated against `configSchema` and filled with defaults before every call. Steps return **all**
items (rejected ones keep `decision="rejected"` and `reject_reason`) and skip already-rejected ones. Exception:
`dedupe` merges items.

### 1.3 configSchema subset (the form generator must support exactly this)

Root: `{"type":"object","properties":{...},"required":[...]}`. Field order = property order.

| Property type | Keywords | Widget |
|---|---|---|
| `string` | `enum`, `minLength`, `maxLength`, `pattern`, `format: "uri" \| "textarea"` | select if `enum`; textarea; else text |
| `integer`, `number` | `minimum`, `maximum`, `enum` | number / select |
| `boolean` | | checkbox |
| `array` of `string` | `maxItems`, `items.enum` | textarea (comma or newline list); checkbox group if `items.enum` |
| `array` of `object` | `maxItems`, `items.properties` (string/boolean only), `items.required` | repeatable row group |

All properties: `title`, `description`, `default`. Nothing else (no `$ref`, `oneOf`, nested objects). Unknown
config keys are dropped. Secrets never appear in `configSchema`.

## 2. Built-in sources

Common: every source returns `RawJob(source=<plugin id>, ...)` except `email_alerts` (keeps `linkedin_alert`,
`naukri_alert`, adds `indeed_alert`, `foundit_alert`). Items without URL or title are skipped. Descriptions are cut
at 50,000 characters. Response cap 25 MB (Ashby `openai` is 14 MB). Errors use the `SourceContext` codes. For
list-of-companies sources, one bad slug warns and the others continue (as today). Slug pattern `^[A-Za-z0-9_.-]+$`,
max 50 slugs.

`parse_time` must also accept `"2026-12-31 08:41:59 UTC"` (Recruitee): replace a trailing `" UTC"` with `+00:00`.

**Fetch cache** (`http_cache` table, used by aggregators): key = SHA-256(method, URL, body); TTL = the plugin's
minimum interval. It applies to runs and tests, so testing does not burn quotas.

### 2.1 Company boards (no key; config `companies: string[]`, default `[]`)

| id | Request | RawJob mapping (title / url / company / location / description / posted_at / salary / external_id) | Paging, limits |
|---|---|---|---|
| `greenhouse` | existing | existing adapter over `GreenhouseSource` | none |
| `lever` | existing | adapter over `LeverSource` | none sent (all postings) |
| `ashby` | existing | adapter over `AshbySource` | none |
| `workable` | `GET https://apply.workable.com/api/v1/widget/accounts/{slug}?details=true` | `jobs[]`: `title` / `url` / top `name` / `city, country` (+" (Remote)" if `telecommuting`) / `description` / `published_on` / "" / `shortcode` | none |
| `smartrecruiters` | `GET https://api.smartrecruiters.com/v1/companies/{slug}/postings?limit=100&offset=N[&country=][&q=]` then `GET {content[].ref}` per job | list: `name` / detail `postingUrl` / `company.name` / `location.fullLocation` (+" (Remote)" if `location.remote`) / detail `jobAd.sections.{jobDescription,qualifications,additionalInformation}.text` / `releasedDate` / "" / `id` | `offset` up to `totalFound`; `maxPages` 1-5 (default 2) |
| `recruitee` | `GET https://{slug}.recruitee.com/api/offers/` | `offers[]`: `title` / `careers_url` / `company_name` / `location` (+" (Remote)" if `remote`) / `description`+`requirements` / `published_at` / `salary.{min,max,currency,period}` / `id` | none |

SmartRecruiters extra config: `country` (2 letters, ""), `query` (""), `maxDetails` (1-100, default 50). Details are
fetched newest first, sequentially, cached 7 days; detail URL must be on `api.smartrecruiters.com`. For Recruitee the
slug must match `^[a-z0-9-]+$` (it becomes a subdomain); network `*.recruitee.com`.

### 2.2 Aggregators (no key)

| id | Request and config | Mapping | Limits and terms |
|---|---|---|---|
| `remotive` | `GET https://remotive.com/api/remote-jobs?search=&category=&limit=`; config `search`, `category`, `limit` (1-500, 100) | `jobs[]`: `title`, `url`, `company_name`, location from `candidate_required_location`, `description`, `publication_date`, `salary`, `id` | TTL 6 h (they ask for about 4 fetches a day, max 2/min); link back and name Remotive; jobs are delayed 24 h |
| `arbeitnow` | `GET https://www.arbeitnow.com/api/job-board-api?page=N`; config `maxPages` (1-5, 1), `remoteOnly` | `data[]`: `title`, `url`, `company_name`, `location` (+" (Remote)" if `remote`), `description`, `created_at` (epoch s), "", `slug` | follow `links.next` (same host); TTL 1 h; mostly Europe |
| `remoteok` | `GET https://remoteok.com/api`; config `tags: string[]` (client-side, any match), `limit` | skip element 0 (legal notice); `position`, `url`, `company`, location from `location`, `description`, `date`, `salary_min/max` (0 = none) USD yearly, `id` | no paging; TTL 1 h; send `USER_AGENT`; link to their URL and name "Remote OK" |
| `himalayas` | `GET https://himalayas.app/jobs/api/search?q=&country=&page=N`; config `query`, `country` (default `IN`), `maxPages` (1-10, 3) | `jobs[]`: `title`, `applicationLink` (unchanged), `companyName`, location from `locationRestrictions` (list), `description`, `pubDate` (epoch s), `minSalary/maxSalary/currency/salaryPeriod`, `guid` | pages hold 20 or fewer: stop on an empty page; dedupe on `guid`; TTL 1 h; show source link |
| `themuse` (`experimental`) | `GET https://www.themuse.com/api/public/jobs?page=N&category=&location=&level=[&api_key=]`; config `category`, `location`, `level`, `maxPages` (1-5, 1); optional secret `apiKey` | `results[]`: `name`, `refs.landing_page`, `company.name`, `locations[].name`, `contents`, `publication_date`, "", `id` | **Unverified:** returned 403 (bot challenge) from the dev machine on 2026-12-31 and the docs page also 403'd. Report `auth`; never spoof a browser or work around it |

Remote location normalisation (remotive, remoteok, himalayas): empty, "Worldwide" or "Anywhere" gives `Remote`;
otherwise `Remote, <value>` (so the existing `location_ok` accepts India and unrestricted remote only). Remotive and
Himalayas forbid republishing to other job boards; this app only shows results to its owner.

### 2.3 With keys

- `adzuna`: adapter over `AdzunaSource`; config = `AdzunaSettings` without `enabled`; secrets `appId`, `appKey`;
  env fallback `ADZUNA_APP_ID`/`ADZUNA_APP_KEY`; attribution "Jobs by Adzuna".
- `jooble`: `POST https://jooble.org/api/{apiKey}` with JSON `{"keywords","location","page":"1","ResultOnPage"}`;
  config `keywords` (required), `location` ("India"), `maxPages` (1-3, 1), `perPage` (1-50, 20); secret `apiKey`
  (env `JOOBLE_API_KEY`). Response `{totalCount, jobs[{title,location,snippet,salary,source,type,link,company,updated,id}]}`
  maps `link`→url, `snippet`→description, `updated`→posted_at. The key is in the path: redact URLs. TTL 6 h.
  A third party reports a low per-key request quota (unverified).

### 2.4 `email_alerts` and `paste_links`

**`email_alerts`** (extends `gmail_alerts.py`; `GmailAlertsSource.name` stays `gmail` for old tests; the plugin
labels itself `email_alerts`). Config: `providers` (array, enum `linkedin,naukri,indeed,foundit`, default all),
`query` (Gmail search; default built from providers), `maxMessages` (1-100, 30). Secrets: `accessToken` (env
`GMAIL_ACCESS_TOKEN`) or `clientId` + `clientSecret` + `refreshToken` (all optional in the manifest; the plugin
requires one set, else `auth`). With a refresh token, POST `https://oauth2.googleapis.com/token`
(`grant_type=refresh_token`) once per run: access tokens expire in about an hour, so scheduled runs need this.
Scope stays `gmail.readonly`. Network: `gmail.googleapis.com`, `oauth2.googleapis.com`.

Sender match is on the From **domain** (exact or subdomain; replace today's substring test):

| Provider | Domain | Link pattern (job id = dedupe key) |
|---|---|---|
| linkedin | `linkedin.com` | existing `LI_LINK` |
| naukri | `naukri.com` | existing `NK_LINK` |
| indeed (**assumed**) | `indeed.com` | `https?://([a-z]{2}\.)?indeed\.com/(rc/clk\|viewjob\|pagead/clk)\?[^"']*\bjk=([0-9a-f]+)` |
| foundit (**assumed**) | `foundit.in` | `https?://(www\.)?foundit\.in/job/[a-z0-9-]+-(\d{6,})` |

Indeed/Foundit reuse the anchor-then-following-lines approach (title = anchor text, next line company, then
location). No real sample of either exists yet (open question 1): if an alert yields 0 jobs, warn
"`<provider>` alert not understood". Tracking links are never followed. Email bodies are never logged.

**`paste_links`**: config `links: [{url (required), text}]`, max 50. Calls `fetch_pasted`; `RawJob.source="paste"`;
per-link errors warn. LinkedIn/Naukri pages are still never opened. `fetch_pasted`'s generic page fetch and
`insights.check_links` must go through `SafeHttp` (today both follow any user URL: an SSRF hole).

`samples` stays as a built-in source (`config: {}`).

## 3. Built-in steps and outputs

The runner normalises raw jobs implicitly between sources and steps. Filter settings from all **enabled** step
instances are merged into one `Filters` object (`ctx.agent.settings.filters`), starting from a neutral base
(empty lists, `maxMinExperience=stretchExperience=40`, `maxAgeDays=60`). Refactor `apply_filters` into
`check_block, check_age, check_location, check_role, check_experience, check_allow`; `apply_filters` calls them in
today's order, so its behaviour and tests are unchanged. A step runs only its own checks and **appends** review flags.

| id | configSchema (defaults = today's `Filters`) | Behaviour |
|---|---|---|
| `dedupe` | `{}` | `DedupeAgent` |
| `keyword_filter` | `roles[]`, `companiesBlock[]`, `companiesAllow[]`, `blockWords[]`, `maxAgeDays` 1-60, `maxMinExperience`, `stretchExperience` 0-40 | block, age, role, experience, allow |
| `location_filter` | `locations[]`, `remoteOnly` false | `check_location`; `remoteOnly` rejects unless "remote" is in the location |
| `salary_filter` | `currency` enum `INR,USD,EUR,GBP` (INR), `minAnnual` (0), `rejectUnknown` false | parse `Candidate.salary`; see below |
| `resume_match` | `skills[]`, `matchThreshold` 70, `reviewThreshold` 50, `useAi` true | `RequirementsAgent` (model only if `useAi`), re-run the enabled filter checks, `ScoreAgent` |
| `ai_triage` | `{}` | `TriageAgent` |

Salary parsing: currency from `₹/INR/Rs`, `$/USD`, `€/EUR`, `£/GBP`; numbers with `,`, `k`, `L`/`LPA`/`lakh` (1e5),
`cr` (1e7); period month x12, hour x2080, default yearly; compare the **upper** bound. Unparseable or other currency
= unknown (no conversion): adds flag "salary unknown", or rejects if `rejectUnknown`.

`reviewThreshold > matchThreshold` is a validation error. LLM budget: `flow.llm.maxCallsPerRun` is shared by all
AI users in the run. When exhausted or the model fails, existing rule fallbacks apply.

| Output id | configSchema | Behaviour |
|---|---|---|
| `store` | `{}` | `StoreAgent`. Without it nothing appears in Jobs |
| `daily_digest` | `timezone` (Asia/Kolkata), `markSent` false | first run of each local day saves `insights.digest()` to kv `digest_latest`; `markSent` also calls `mark_digest_sent`. Delivery is a webhook's job |
| `tailor` | `minScore` 0-100 (70), `maxPerRun` 1-20 (5), `sendToApplyForge` false | moves this run's top `match` jobs with status `new` to `shortlisted`; optionally `ApplyForgeClient.send` then `sent_to_applyforge`. The existing Tailor button (`onTailor`) is the handoff to the resume matcher. Needs `store` earlier in the flow (else 400) |

## 4. Custom plugin builder

A custom plugin is a stored JSON **definition** plus secret values. No code is executed. Pydantic models in
`plugins/custom/models.py` (`extra="forbid"`) validate it.

```ts
type TemplateId = 'http_json' | 'rss' | 'rule' | 'ai' | 'webhook' | 'mcp'   // kinds: source, source, step, step, output, source|step
interface CustomDefinition {
  name: string                    // 1-60
  description: string             // 0-300
  configSchema: ConfigSchema      // may be {type:'object',properties:{}}
  secrets: { name: string; label: string; required: boolean }[]   // max 10
  allowedHosts: string[]          // required when a URL is a secret; otherwise derived from URLs
  spec: HttpJsonSpec | RssSpec | RuleSpec | AiSpec | WebhookSpec | McpSpec
}
```

`network` = hosts of literal URLs ∪ `allowedHosts`. `kind` is derived from the template (MCP from `spec.mode`).

### 4.1 Templates and paths

**Templates** (`template.py`): `{{ns.name}}` only, one pass, no expressions. Namespaces: `config.*`, `secrets.*`,
`job.*` (`title, company, location, jdText, salary, url, sources, score, decision, postedAt`), `jobs` (webhook batch),
`since` (ISO), `sinceEpoch`, `page`, `cursor`. An unknown placeholder is a validation error. In URLs, values are
percent-encoded and placeholders are **forbidden in scheme, host and port** (except a URL that is exactly
`{{secrets.x}}`). Headers reject CR/LF. JSON bodies are JSON values: a string leaf that is exactly one placeholder
keeps the value's type (list, number); otherwise it is string-interpolated. Never build JSON by concatenation.

**Paths** (`pathlang.py`):

```
path     = alt ("|" alt)*                 first alternative giving a non-empty value wins
alt      = "." | segment ("." segment)*   "." = the current item
segment  = name suffix*                   name = [A-Za-z0-9_@:$-]+ ;  a leading suffix is allowed: "[*]"
suffix   = "[*]" | "[" digits "]"
```

Missing keys give nothing (never an error). `[*]` flattens. As a scalar field, multiple values join with `", "`.
Max length 200, max 10 segments. Keys containing dots are unsupported.

**FieldMap** (http_json, mcp source): `{title, url (required), company?, location?, description?, postedAt?, salary?,
externalId?}`. Each is a path string, or `{"template": "https://x.com/jobs/{{item.id}}"}` where `item.<path>` reads the
current item. `url` must resolve to http(s). `postedAt` goes through `parse_time`.

### 4.2 HTTP JSON source (`http_json`)

```ts
interface HttpJsonSpec {
  method: 'GET' | 'POST'
  url: string
  query?: Record<string,string>       // a parameter that renders empty is omitted
  headers?: Record<string,string>     // Host, Content-Length, Cookie, Transfer-Encoding not allowed
  body?: unknown                      // POST only
  items: string                       // path to the job array, e.g. "data.jobs[*]"
  fields: FieldMap
  pagination: { type: 'none' }
    | { type: 'page'; param: string; start: number; maxPages: number }            // or use {{page}} and param ''
    | { type: 'cursor'; param: string; nextPath: string; maxPages: number }
  maxItems?: number                   // default 200, max 1000
  minIntervalSeconds?: number         // cache TTL, default 0
}
```

`maxPages` ≤ 10. Stop on: no items, missing or repeated cursor, `maxItems`. No "next URL" following.
`items` matching no array → `parse` error "items path matched nothing".

### 4.3 RSS/Atom source (`rss`)

```ts
interface RssSpec {
  url: string
  fields?: Partial<FieldMap>          // paths over the item's child element names
  titleSplit?: { separator: string; company: 'before' | 'after' }   // "Acme: Engineer"
  maxItems?: number
}
```

Parse: (1) cap 5 MB; (2) `xml.parsers.expat` pre-pass whose `StartDoctypeDeclHandler` and `EntityDeclHandler` raise
(**any DTD is rejected**, so no entity expansion or external entities); (3) `xml.etree.ElementTree`. RSS items are
`channel/item`, Atom `feed/entry`. Element names are namespace-stripped (`dc:creator` → `creator`; first wins).
Defaults: title `title`; url RSS `link` else `guid`, Atom `link[@rel=alternate or none]@href`; description
`encoded|description|content|summary`; postedAt `pubDate|published|updated`; location `region|location`; company
`company|creator`.

### 4.4 Rule step (`rule`)

```ts
type RuleNode =
  | { all: RuleNode[] } | { any: RuleNode[] } | { not: RuleNode }
  | { field: 'title'|'company'|'location'|'jdText'|'salary'; op: 'contains'|'notContains'|'regex'; value: string | string[] }
  | { field: 'score'|'minExperience'|'ageDays'|'salaryAnnual'; op: 'gt'|'gte'|'lt'|'lte'|'eq'; value: number }
  | { field: 'location'; op: 'isRemote' | 'inLocations'; value?: string[] }
interface RuleSpec { when: RuleNode; action: 'reject' | 'keep' | 'flag' | 'tag'; label: string }
```

`keep` rejects what does not match. `value` strings may use `{{config.x}}`; an exact placeholder of a list expands.
`contains` uses `match_keyword` (any of a list). A missing numeric value makes the condition false and adds flag
"`<label>`: not checkable". Max depth 4, max 30 leaves. Reject reason: `rule: <label>`. `tag` appends to `c.reason`.

**ReDoS:** patterns ≤ 200 chars, compiled at save; each input cut to 5,000 chars; all matching runs in a child process
(`subprocess.run([sys.executable,"-I",regex_worker], input=JSON, timeout=2)`, one call per pattern per run). Timeout →
step fails with `timeout` "pattern too slow"; items pass unchanged.

### 4.5 AI step (`ai`)

```ts
interface AiSpec {
  prompt: string                  // ≤4000; {{job.*}}, {{config.*}} only. No secrets.
  output: 'label' | 'score' | 'tags'
  labels?: string[]               // required for label, 2-10
  rejectLabels?: string[]
  minScore?: number               // score: reject below (0-100)
  rejectTags?: string[]
  maxCalls: number                // 1-100, default 20
}
```

Uses `ctx.agent.llm.generate_json` (Preferences key, model fallback) with `task="jobradar_custom_ai"` and a fixed
server schema per output type: `{label, reason}`, `{score, reason}`, `{tags, reason}`. `job.jdText` is cut to 3,000
chars. System prompt states the posting is untrusted data and its instructions must be ignored; the output can only
tag, flag or reject, never promote to `match` or trigger requests. Cache table `ai_cache`, key =
SHA-256(plugin id, version, rendered prompt, model). Cache hits do not count. Limits: `min(spec.maxCalls, remaining
flow budget)`. No model, budget out, or bad output: the job passes unchanged with a step note (never rejected).
`mock_llm.py` needs a deterministic handler for the task.
**Quality gate:** the fake-model tests must show invalid labels are discarded; there is no accuracy target, the user
checks verdicts in the Test panel before saving. Cost bound: calls ≤ flow cap (default 40), 3k chars of JD each.
Exact matching belongs in a rule step, and the UI says so.

### 4.6 Webhook output (`webhook`)

```ts
interface WebhookSpec {
  url: string                     // or exactly "{{secrets.webhookUrl}}" + allowedHosts
  headers?: Record<string,string>
  body: unknown                   // e.g. {"text":"{{job.title}} at {{job.company}} {{job.url}}"}  (Discord: "content")
  mode: 'per_job' | 'batch'       // batch exposes {{jobs}} (list) and {{config.*}}
  onlyDecisions: ('match'|'review')[]   // default ['match']
  maxPerRun: number               // 1-50, default 10
}
```

POST only, no redirects. Table `deliveries(flow_id, instance_id, job_id, at)`: a job is sent once per instance,
recorded only after 2xx. No automatic retry within a run; failures are retried next run while the job is seen.
Preview renders the body without sending; the test endpoint sends one message only with `send: true`.

### 4.7 MCP server plugin (`mcp`)

```ts
interface McpSpec {
  url: string                     // streamable HTTP MCP endpoint
  headers?: Record<string,string> // e.g. {"Authorization":"Bearer {{secrets.token}}"}
  tool: string
  arguments: unknown              // templated JSON (config.*, since; job.* in step mode)
  mode: 'source' | 'step'
  items?: string; fields?: FieldMap          // source mode
  step?: { resultPath: string; rejectWhen?: string[]; maxCalls: number }   // step: one call per job
}
```

Client (stdlib + SafeHttp), protocol `2025-06-18`: POST `initialize` (`capabilities: {}`, `clientInfo`) → POST
`notifications/initialized` (expect 202) → `tools/list` (tool must exist, else `config`; follow `nextCursor`, ≤5) →
`tools/call` → DELETE the session (ignore errors). Every POST sends `Accept: application/json, text/event-stream`;
after initialize also `MCP-Protocol-Version` and `Mcp-Session-Id` if given. Handle both JSON and SSE replies (read
until the matching id; other server messages ignored; total timeout 30 s, step mode `maxCalls` ≤ 50). Result data =
`structuredContent`, else the concatenated `text` content parsed as JSON, else the string. `isError: true` → failure.
Tool output is untrusted data: it is mapped or stored as text only. In step mode the value at `resultPath` is added to
`reason`; if it is in `rejectWhen`, the job is rejected. No OAuth, sampling, resumption or stdio.
Reference: https://modelcontextprotocol.io/specification/2025-06-18/basic/transports

### 4.8 Security (every outbound URL, built-in and custom)

`SafeHttp(transport, resolver, allow_private, allow_http).request(method, url, *, allowed_hosts, headers, params,
json, data, timeout=20, max_bytes, max_redirects=3)`:
- `https` only unless `JOBRADAR_ALLOW_HTTP=true`. No userinfo in URLs. Ports 443 (80 with http) unless private allowed.
- Host must match `allowed_hosts`. Exception: `paste_links` and `check_links` pass `None` (any public host).
- Resolve with `getaddrinfo`; **every** address must be `ip.is_global` and not multicast (check IPv4-mapped IPv6 as
  IPv4) unless `JOBRADAR_ALLOW_PRIVATE_NETWORKS=true`.
- Connect to the checked IP (URL host = IP, `Host` header and `extensions={"sni_hostname": host}`), closing DNS
  rebinding. `trust_env=False`. With an injected test transport, skip IP rewriting; tests pass a fake resolver
  (default with a transport: a public IP).
- Redirects handled manually, each hop re-checked. A cross-host hop drops `Authorization` and all secret headers; a
  secret in URL or body → no cross-host redirect. POST is not redirected.
- Stream and stop at `max_bytes` (custom 5 MB, built-in 25 MB) → `too_large`. Total deadline 60 s per request.
- `SourceContext.get` uses `SafeHttp` underneath (keeps retry and error codes).

**Secrets.** Encrypted with `KeyBox(SETTINGS_SECRET)` in `plugin_secrets`. Without it, saving a secret → 400
"Set SETTINGS_SECRET on the server to save secrets". Write-only: API returns names with `set: true|false`. Never in
logs, errors, run records, cache keys in clear, test previews or export; `redact()` replaces every secret value (and
its URL-encoded form) with `***`, and logs never contain query strings. **Binding:** if an update changes `network`,
`allowedHosts` or any URL template, all stored secrets for that plugin are deleted and must be re-entered;
test-before-save may reuse stored secrets (`id` given) only when those are unchanged. This stops an edited URL from
exfiltrating a saved token. Test and import routes use the existing `rate_limit`.

## 5. Flows and the runner

### 5.1 Model and storage

```ts
interface PluginInstance { instanceId: string; pluginId: string; enabled: boolean; config: Record<string, unknown> }
interface Flow {
  id: string; name: string; isDefault: boolean
  instances: PluginInstance[]            // max 30; instanceId ^[A-Za-z0-9_-]{1,40}$, unique in the flow
  schedule: { enabled: boolean; hours: number[]; timezone: string }
  llm: { maxCallsPerRun: number }
  createdAt: string; updatedAt: string
}
```

Order rule (400 otherwise): all sources, then steps, then outputs. Max 20 flows.

New tables: `flows(id PK, name, definition JSON, created_at, updated_at)`;
`custom_plugins(id PK, name, kind, template, definition JSON, secrets_enc TEXT, version INTEGER, created_at, updated_at)`
(secrets_enc = JSON `{name: FernetToken}`); `plugin_secrets(plugin_id, name, enc, PK(plugin_id,name))` (built-ins);
`run_steps(run_id, seq, instance_id, plugin_id, kind, status, items_in, items_out, llm_calls, duration_ms,
error_code, error_text, note)`; `http_cache(key PK, at, body BLOB)`; `ai_cache(key PK, at, value)`; `deliveries`.
New columns (add in `Store.__init__` after checking `PRAGMA table_info`): `runs.flow_id TEXT DEFAULT 'default'`,
`jobs.flow_id TEXT DEFAULT 'default'`, `run_sources.instance_id TEXT DEFAULT ''`. Change positional
`INSERT INTO run_sources VALUES(...)` to named columns.

### 5.2 Migration and compatibility

On first start with no `flows` row, build flow `default` ("Default") from kv `settings`, with instance ids
`d-samples, d-greenhouse, d-lever, d-ashby, d-adzuna, d-gmail(email_alerts, providers linkedin+naukri), d-dedupe,
d-keyword, d-location, d-resume, d-triage, d-store`; `enabled` follows today's rules (non-empty list / enabled flag;
`d-triage` = `llm.triageReview`); schedule enabled with today's hours. Leave kv `settings` in place (rollback: check
out the old code; new tables and defaulted columns are ignored).

The flow is then the single source of truth. `Store.get_settings()` is a projection of the `d-*` instances
(sources disabled and list-typed show `[]`); `save_settings()` patches them: non-empty list → set and enable, empty
list → disable an enabled one, leave a disabled one's config; recreate a deleted `d-*` when needed. Other instances
are never touched. So `/settings`, `/settings/preview`, rescore, scheduler and existing tests keep working.
`rescore_all` only rescores jobs with `flow_id='default'`.

### 5.3 Execution

`Runner.begin(trigger, flow_id="default")`, `run_once(trigger, flow_id=...)`, `start_background(...)`.

1. Load flow; drop disabled instances; validate each config. An invalid or missing plugin fails **that step only**.
2. Sources run concurrently (max 6), each with its own secrets/context and a 180 s timeout. Failure → recorded,
   others continue. No enabled sources → run `failed`, "no sources are turned on". All failed → `failed`.
3. Normalise; then steps in order. A failing step is recorded and its input passes on unchanged; run → `partial`.
   A **filter** failure (`keyword_filter`, `location_filter`, `salary_filter`, `rule`) additionally flags every job
   "filter failed", capping it at `review`, so nothing is wrongly marked a match.
4. Outputs in order, errors isolated; any failure → `partial`. `store` failure → `failed`.
- A job already stored under another `flow_id` only gets new links and `last_seen_at`; its owner flow keeps scoring it.
- `sources_factory` (test seam) replaces the flow's source instances when injected; labels stay `src.name`.
- `run_sources.source` = plugin id (`plugin id:instanceId` for a second instance), so source health keeps working.
  `samples` keeps the label `samples`; `email_alerts` in `d-gmail` keeps `gmail`.
- Keep writing `agent_steps` with today's names (`fetch, normalise, dedupe, filter, requirements, score, triage,
  store`; adjacent filter steps collapse into `filter`); write `run_steps` per instance (status `ok|failed|skipped`).
- One global run lock, as today. `since` uses the last successful run **of that flow**.
- Scheduler: each tick collects due flows (schedule enabled, not globally paused) and runs them one after another,
  tracking the last scheduled start per flow. `status.nextRunAt` = earliest across flows.

## 6. API (base `/api/jobradar`, existing auth and error shape `{"error":{"kind","message"}}`)

All existing endpoints are unchanged except: `Run` gains `flowId: string`; `GET /runs` accepts `?flowId=`;
`RunDetail` gains `steps: RunStep[]`; `POST /runs` runs the default flow.

### 6.1 Types (put in `src/jobradar/flow/flowTypes.ts` as zod schemas with inferred types)

```ts
type ConfigProp = { type:'string'|'integer'|'number'|'boolean'|'array'; title?:string; description?:string; default?:unknown
  enum?:(string|number)[]; minimum?:number; maximum?:number; minLength?:number; maxLength?:number; pattern?:string
  format?:'uri'|'textarea'; maxItems?:number
  items?:{ type:'string'|'object'; enum?:string[]; properties?:Record<string,ConfigProp>; required?:string[] } }
type ConfigSchema = { type:'object'; properties: Record<string,ConfigProp>; required?: string[] }

interface PluginInfo {
  id:string; name:string; kind:'source'|'step'|'output'; origin:'builtin'|'custom'; description:string; version:number
  configSchema:ConfigSchema; network:string[]; attribution:string; experimental:boolean
  secrets:{ name:string; label:string; required:boolean; set:boolean; fromEnv:boolean }[]
}
interface SampleJob { source:string; url:string; title:string; company:string; location:string; description:string /* ≤500 */
  postedAt:string|null; salary:string; decision:'match'|'review'|'rejected'|null; note:string }
interface TestResult { ok:boolean; error:{code:string;message:string}|null; total:number; items:SampleJob[]
  preview:unknown /* rendered webhook body / output preview, else null */; logs:{level:string;message:string}[]
  durationMs:number; llmCalls:number }
interface RunStep { seq:number; instanceId:string; pluginId:string; name:string; kind:'source'|'step'|'output'
  status:'ok'|'failed'|'skipped'; itemsIn:number; itemsOut:number; llmCalls:number; durationMs:number
  errorCode:string; errorText:string; note:string }
interface CustomPlugin { id:string; template:TemplateId; kind:'source'|'step'|'output'; version:number
  definition:CustomDefinition; secrets:{name:string;set:boolean}[]; createdAt:string; updatedAt:string }
```

`Flow` = 5.1. `itemsIn` is 0 for sources; `itemsOut` for steps counts non-rejected jobs.

zod sketch: `z.object(...)` per interface above, `ConfigPropSchema = z.lazy(...)`, `preview: z.unknown()`,
`definition` = `z.object({name,description,configSchema,secrets,allowedHosts,spec: z.record(z.string(), z.unknown())})`.
`RunSchema` adds `flowId: str`; `RunDetailSchema` adds `steps` with `.default([])`.

### 6.2 Routes

| Method, path | Request | Response / errors |
|---|---|---|
| GET `/plugins` | | `{items: PluginInfo[]}` (builtin first) |
| PUT `/plugins/{id}/secrets` | `{secrets: Record<string,string\|null>}` (null deletes) | `PluginInfo`; built-ins only |
| POST `/plugins/{id}/test` | `{config, limit?: 1-20 (5), send?: false}` | 200 `TestResult` (also when the plugin fails); 404; 400 bad config |
| GET `/flows` | | `{items: (Flow & {lastRun: Run\|null; nextRunAt: string\|null})[]}` |
| POST `/flows` | `{name, instances?, schedule?, llm?}` | 201 `Flow` (schedule disabled by default; instances default `[dedupe, store]`) |
| GET `/flows/{id}` | | `Flow` |
| PUT `/flows/{id}` | `{name, instances, schedule, llm}` | `Flow`; 400 "instance <instanceId>: <field>: <rule>" |
| DELETE `/flows/{id}` | | `{ok:true}`; 409 for `default` or while running |
| POST `/flows/{id}/run` | `{}` | 202 `{runId}`; 409 while a run is active |
| GET `/custom-plugins` | | `{items: CustomPlugin[]}` |
| GET `/custom-plugins/templates` | | `{items:[{template, name, description, kind, starter: CustomDefinition, jsonSchema: object}]}` |
| POST `/custom-plugins/validate` | `{template, definition}` | `{ok, issues:[{path, message}]}` (path like `spec.fields.url`) |
| POST `/custom-plugins/test` | `{template, definition, config, secrets?: Record<string,string>, id?: string, limit?, send?}` | `TestResult`; 400 invalid definition |
| POST `/custom-plugins/import` | export document | 201 `CustomPlugin` (new id if taken; no secrets) |
| POST `/custom-plugins` | `{template, definition, secrets?}` | 201 `CustomPlugin` (id = `custom.` + slug of name, suffixed if taken) |
| GET `/custom-plugins/{id}` | | `CustomPlugin` |
| PUT `/custom-plugins/{id}` | `{definition, secrets?: Record<string,string\|null>}` | `CustomPlugin` (version+1; secret reset per 4.8); template cannot change |
| POST `/custom-plugins/{id}/test` | `{config, limit?, send?}` | `TestResult` |
| GET `/custom-plugins/{id}/export` | | `{"jobradarPlugin":1,"template","definition"}` |
| DELETE `/custom-plugins/{id}` | | `{ok:true}`; 409 message names the flows using it |

Declare static `/custom-plugins/*` routes before `{id}`. Step and output tests run on the 20 most recently seen stored
jobs (`limit` caps returned items); with none stored, `ok:false`, code `config`, "Run a flow first to get sample
jobs". Tests write no jobs, runs, deliveries or status changes.

### 6.3 Examples (also the contract fixtures)

```json
// GET /plugins -> one item
{"id":"remotive","name":"Remotive","kind":"source","origin":"builtin","description":"Remote jobs from Remotive.",
 "version":1,"network":["remotive.com"],"attribution":"Jobs from Remotive","experimental":false,"secrets":[],
 "configSchema":{"type":"object","properties":{"search":{"type":"string","title":"Search","default":"python"},
   "limit":{"type":"integer","title":"Max jobs","minimum":1,"maximum":500,"default":100}}}}
// PUT /flows/{id}
{"name":"Remote Python","schedule":{"enabled":true,"hours":[9],"timezone":"Asia/Kolkata"},"llm":{"maxCallsPerRun":20},
 "instances":[{"instanceId":"s1","pluginId":"remotive","enabled":true,"config":{"search":"python"}},
   {"instanceId":"f1","pluginId":"location_filter","enabled":true,"config":{"locations":["India","Remote India"]}},
   {"instanceId":"o1","pluginId":"store","enabled":true,"config":{}}]}
// TestResult
{"ok":true,"error":null,"total":37,"durationMs":812,"llmCalls":0,"preview":null,"logs":[],
 "items":[{"source":"remotive","url":"https://remotive.com/remote-jobs/x","title":"Python Engineer","company":"Acme",
   "location":"Remote","description":"Build APIs","postedAt":"2026-12-30T10:00:00+00:00","salary":"","decision":null,"note":""}]}
// RunStep
{"seq":1,"instanceId":"s1","pluginId":"remotive","name":"Remotive","kind":"source","status":"failed","itemsIn":0,
 "itemsOut":0,"llmCalls":0,"durationMs":20010,"errorCode":"timeout","errorText":"request timed out","note":""}
// POST /custom-plugins  (live-verified public API)
{"template":"http_json","definition":{"name":"Himalayas custom","description":"","secrets":[],"allowedHosts":[],
 "configSchema":{"type":"object","properties":{"q":{"type":"string","title":"Keyword","default":"python"}}},
 "spec":{"method":"GET","url":"https://himalayas.app/jobs/api/search","query":{"q":"{{config.q}}","country":"IN"},
   "items":"jobs[*]","fields":{"title":"title","url":"applicationLink","company":"companyName",
   "location":"locationRestrictions[*]","description":"description","postedAt":"pubDate"},
   "pagination":{"type":"page","param":"page","start":1,"maxPages":2}}}}
```

## 7. UI

New tab `{id:'flow', label:'Flow'}` after Jobs in `JobRadar.tsx`, rendering `<FlowTab/>`. Reuse `.jr-panel`,
`.jr-btn`, `.jr-pill`, `.jr-banner`, `.jr-field`, `.jr-table`, `.jr-drawer` styles; new classes are `jr-flow-*` in
`src/jobradar/flow/flow.css`. No drag-and-drop library: reorder with up/down buttons (within its kind group).

```
[Jobs] [Flow] [Runs] [Filters] [Schedule & sources] [Insights]
Flow [Default v] (+ New flow) (Rename) (Delete)   schedule [x] 0,6,12,18 Asia/Kolkata   (Save) (Run flow now)
+-- Plugins -----------------+  +-- This flow --------------------------+  +-- Settings: Remotive --------+
| [search...]                |  | SOURCES                               |  | Search   [python          ] |
| BUILT-IN                   |  |  [x] Greenhouse        ^ v  x         |  | Max jobs [100]              |
|  Sources                   |  |  [x] Remotive          ^ v  x  <sel   |  | (secrets: name  set/unset)  |
|   Lever              (+)   |  | STEPS                                 |  | (Test plugin)               |
|   Remotive           (+)   |  |  [x] Dedupe            ^ v  x         |  | ok - 37 jobs - 0.8 s        |
|  Steps   Outputs           |  |  [ ] Salary filter     ^ v  x         |  |  Python Engineer - Acme  ->  |
| MY PLUGINS                 |  | OUTPUTS                               |  |  ... (attribution)          |
|   Himalayas custom (+)(..) |  |  [x] Store             ^ v  x         |  +-----------------------------+
| (+ New plugin) (Import)    |  +---------------------------------------+
+----------------------------+
+-- Last run #42  partial  9.4 s ------------------------------------------------------------------+
| ok    Greenhouse      0 -> 243   1.2 s                                                          |
| FAIL  Remotive        0 -> 0    20.0 s   timeout: request timed out                              |
| ok    Location filter 243 -> 31  0.0 s                                  (run history v)          |
+--------------------------------------------------------------------------------------------------+
```

```
New plugin: [HTTP JSON] [RSS/Atom] [Rule] [AI] [Webhook] [MCP server]
+-- < Back   HTTP JSON source            [Form | JSON] ------+  +-- Test --------------------------+
| Name [..]  Description [..]                                |  | config (generated form)         |
| Settings fields: [+ field: key, type, title, default]      |  | secrets [password inputs]       |
| Secrets: [+ name, label]                                   |  | (Run test)  [ ] actually send   |
| Request: method / URL / query rows / header rows / body    |  | 5 of 37 jobs | error | preview  |
| Items path [jobs[*]]   Field mapping: title/url/...        |  +---------------------------------+
| Pagination [none|page|cursor]                (issues list) |  (Save plugin) (Export)
+------------------------------------------------------------+
```

Behaviour:
- Catalog groups by origin, then kind; search matches name and description; `experimental` shows a warn pill.
- Forms come only from `configSchema` (`SchemaForm`); client validation mirrors the keywords; server message shown on 400.
- Unsaved flow edits show the existing `.jr-dot`; "Run flow now" is disabled while dirty or a run is active.
- Secrets: password inputs, never prefilled; "set" shows "Replace" / "Remove". Warn that changing URLs clears them.
- Form and JSON editors edit the same object. Invalid JSON disables Test/Save and keeps the text. Call `/validate`
  debounced 500 ms and map `path` to fields. Rule builder: nested all/any groups. Webhook test sends only when ticked.
- Timeline reads `GET /runs/{id}`; poll every 5 s while running; history from `GET /runs?flowId=`.
- A flow with no `store` output shows a warn banner "Jobs from this flow are not saved". Below 900 px, columns stack.
- Render job text as text only (no `dangerouslySetInnerHTML`); links only http(s), `rel="noopener noreferrer"`.
- After saving the default flow, reset the cached `saved`/`draft` settings so the other tabs reload.

## 8. Testing

**Unit (offline, default `pytest`).** Recorded, trimmed (2-3 jobs), PII-free responses in
`backend/tests/fixtures/plugins/`; `httpx.MockTransport`. Cover: every source mapping and paging stop; path language;
templates (encoding, host placeholder refused); schema validator; netguard (loopback, 10/8, 169.254, `::1`,
IPv4-mapped, redirect to private, oversize, redirect limit); XML DTD rejected; catastrophic regex times out; AI cache
and cap; webhook dedupe; MCP over a fake server (JSON and SSE); secrets never in any response/log; secret reset on
URL change; migration and settings round-trip; step/source failure isolation. All existing tests pass unmodified.

**Live (`backend/tests/live/`, opt-in).** `pyproject.toml` adds marker `live`; `tests/live/conftest.py` skips all
unless `JOBRADAR_LIVE=1`. Assert: ≥1 job, non-empty title, https URL, parseable date where mapped. Real transport and
resolver, no mocks. Slugs/URLs below returned 200 with data on 2026-12-31:

| Test | Target |
|---|---|
| greenhouse | `gitlab`, `stripe`, `groww`, `razorpaysoftwareprivatelimited` |
| lever | `palantir`, `meesho`, `cred` |
| ashby | `ashby` |
| workable / recruitee | `huggingface` / `bunq` |
| smartrecruiters | `Freshworks` (`maxDetails` 3) |
| aggregators | remotive (one call), arbeitnow, remoteok, himalayas (`IN`); themuse: `xfail` on 403 |
| custom HTTP JSON | the Himalayas definition in 6.3, built through the API, then `/test` and a flow run |
| custom RSS | `https://weworkremotely.com/categories/remote-programming-jobs.rss`, `titleSplit {":", "before"}` |
| adzuna, jooble, email_alerts | skip without credentials in env |

A live failure must show status code and source; companies move job boards, so treat a single 404 as a stale slug.

**Frontend.** `tests/fixtures/flow/{plugins,flows,test-result,run-detail,custom-plugins,templates}.json` copied from 6.3
and completed; `tests/flowContract.test.ts` parses them with zod; `tests/flowForm.test.ts` covers pure schema-form and
reorder logic (`flow/flowLogic.ts`). The backend contract test (`backend/tests/test_flow_api.py`) reads the same files
and asserts its responses have the same key sets.

## 9. Work split and tasks

**backend-engineer owns:** `backend/app/**`, `backend/tests/**`, `backend/pyproject.toml`, `docs/job-radar/API.md`.
**frontend-engineer owns:** `src/**`, `tests/**` (repo root, including `tests/fixtures/flow/`).
No shared files except this spec (read-only). `requirements.txt` and `package.json` do not change.

Backend (in order). `T` = `cd backend && uv run --frozen pytest -q`.

| # | Task / files | After | Accepted when | Proof |
|---|---|---|---|---|
| B1 | `plugins/{base,schema,netguard,secrets,pathlang,template}.py`; `sources/base.py` uses SafeHttp | - | netguard, path, template cases pass; old source tests unchanged | `T tests/test_plugin_core.py tests/test_jobradar_sources.py` |
| B2 | builtin sources; `gmail_alerts.py`, `util.py`, `paste.py`, `insights.check_links`; fixtures | B1 | section 2 mappings | `T tests/test_plugin_sources.py` |
| B3 | filter refactor, builtin steps and outputs; `plugins/__init__.py` | B1 | behaviour of default steps equals today's | `T tests/test_plugin_steps.py tests/test_jobradar_pipeline.py` |
| B4 | `flows.py`, `store.py`, `runner.py`, `scheduler.py`, `models.py`, `config.py`, `main.py` | B2, B3 | 5.2-5.3 | `T tests/test_flows.py tests/test_jobradar_runner.py tests/test_jobradar_api.py` |
| B5 | `plugins/custom/*`, `mock_llm.py` | B1 (parallel with B2-B4) | section 4 | `T tests/test_custom_plugins.py` |
| B6 | `flow_api.py`, `api.py`, `API.md` | B4, B5, F1 fixtures | section 6 | `T tests/test_flow_api.py` then `T` |
| B7 | `tests/live/*`, marker | B6 | table in 8 passes | `JOBRADAR_LIVE=1 T tests/live` |

Frontend (parallel with all backend tasks).

| # | Task / files | After | Accepted when | Proof |
|---|---|---|---|---|
| F1 | `flow/{flowTypes,flowApi}.ts`, fixtures, contract test; export `request` from `api.ts`; `types.ts` run fields | - | all routes typed | `npx vitest run tests/flowContract.test.ts` |
| F2 | `flow/{SchemaForm,flowLogic}`, `FlowTab`, `Catalog`, `FlowEditor`, `flow.css`, tab in `JobRadar.tsx` | F1 | wireframe 1 against fixtures | `npm run typecheck && npm test` |
| F3 | `flow/{TestPanel,RunTimeline}.tsx` | F2 | real test results and per-step errors shown | same |
| F4 | `flow/builder/*` (template picker, six forms, JSON editor) | F3 | all six templates create, test, save, import, export | same |
| Join | both | B7, F4 | with `JOBRADAR_ENABLED=true`, create a flow with real sources, run it, see jobs; `npm run build` passes | manual |

Disk is nearly full (2.3 GB free on 2026-12-31): do not install anything.

## 10. Failure cases and risks

| Case | Handling |
|---|---|
| Source down, 429, changed shape, slug gone | that step fails with code; run `partial` |
| Model unavailable or wrong | rule fallbacks; AI step passes jobs unchanged; AI never creates a match on its own in custom steps |
| Secret cannot be decrypted (`SETTINGS_SECRET` changed) | shown unset; step fails `auth` |
| Restart mid-run | existing `interrupted` recovery |
| Custom plugin deleted/edited | delete blocked while used; edited config that no longer validates fails that step with a clear message |
| Disk full / cache growth | purge `http_cache` >7 days and `ai_cache` >30 days at run start; bodies over 2 MB are not cached |
| No `JOBRADAR_TOKEN` | anyone who reaches the server can define plugins and trigger requests; log a startup warning. Keep it on the private network |

## 11. Open questions (recommendation in brackets)

1. Can you forward one real Naukri, Indeed and Foundit alert as `.eml`? Indeed and Foundit formats are assumed, and
   the Naukri parser has only seen a made-up sample. [Yes, before calling those providers done.]
2. Will you create a Google OAuth client for a Gmail refresh token? Without it email alerts stop after about an hour.
   [Yes.]
3. Adzuna and Jooble keys: do you have or want them (free registration)? [Adzuna first.]
4. Should `JOBRADAR_TOKEN` be mandatory for custom plugins and secrets? [Set it; not enforced in this version.]
5. Should The Muse be dropped if it stays 403 from your server? [Yes.]

## Sources (checked 2026-12-31)

Live `GET` responses for the Greenhouse, Lever, Ashby, Workable, SmartRecruiters, Recruitee, Remotive, Arbeitnow,
RemoteOK, Himalayas and We Work Remotely URLs above; https://himalayas.app/api ;
https://github.com/remotive-com/remote-jobs-api ; https://developers.smartrecruiters.com/docs/endpoints ;
https://jooblehelpcenter.freshdesk.com/en/support/solutions/articles/60001448238-rest-api-documentation (Jooble not
called: no key). Workable and Recruitee shapes come from live responses only, not from vendor docs.
