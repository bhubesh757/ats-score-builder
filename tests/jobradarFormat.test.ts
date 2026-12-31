import { describe, expect, it } from 'vitest'
import {
  allowedNextStatuses, breakdownRows, BREAKDOWN_MAX, canSendToApplyForge, canTransition, decisionTone, DEFAULT_HOURS,
  filterLogs, formatClock, formatDateTime, formatDuration, formatHours, formatList, isRunActive, isSampleJob, jobSources,
  jobStatusTone, JOB_STATUS_LABEL, JOB_TRANSITIONS, logLevelTone, nextPollMs, parseList, POLL_ACTIVE_MS,
  POLL_IDLE_MS, primaryUrl, relativeTime, runJustFinished, runStatusTone, RUN_STATUS_LABEL, runSummary,
  safeUrl, sameList, scoreTone, sortJobs, sourceStatusTone, statusErrorMessage, toggleHour, validateFilters,
} from '../src/jobradar/format'
import { JOB_STATUSES, RUN_STATUSES, type Filters, type JobStatus, type JobSummary, type RunLog } from '../src/jobradar/types'

const NOW = Date.parse('2026-12-31T12:00:00Z')
const ago = (ms: number) => new Date(NOW - ms).toISOString()

describe('relativeTime', () => {
  it('handles seconds, minutes, hours and days', () => {
    expect(relativeTime(ago(10_000), NOW)).toBe('just now')
    expect(relativeTime(ago(5 * 60_000), NOW)).toBe('5 min ago')
    expect(relativeTime(ago(3 * 3_600_000), NOW)).toBe('3 h ago')
    expect(relativeTime(ago(2 * 86_400_000), NOW)).toBe('2 d ago')
  })
  it('handles future times', () => {
    expect(relativeTime(ago(-6 * 3_600_000), NOW)).toBe('in 6 h')
    expect(relativeTime(ago(-20 * 60_000), NOW)).toBe('in 20 min')
    expect(relativeTime(ago(-5_000), NOW)).toBe('in a moment')
  })
  it('never shows 0 min', () => {
    expect(relativeTime(ago(50_000), NOW)).toBe('1 min ago')
  })
  it('returns a dash for null or invalid input', () => {
    expect(relativeTime(null, NOW)).toBe('—')
    expect(relativeTime(undefined, NOW)).toBe('—')
    expect(relativeTime('not a date', NOW)).toBe('—')
  })
})

describe('formatDuration', () => {
  it('formats ms, seconds, minutes and hours', () => {
    expect(formatDuration(850)).toBe('850 ms')
    expect(formatDuration(3200)).toBe('3.2 s')
    expect(formatDuration(3000)).toBe('3 s')
    expect(formatDuration(42_400)).toBe('42 s')
    expect(formatDuration(125_000)).toBe('2 min 5 s')
    expect(formatDuration(120_000)).toBe('2 min')
    expect(formatDuration(3_780_000)).toBe('1 h 3 min')
    expect(formatDuration(7_200_000)).toBe('2 h')
  })
  it('returns a dash for null, negative or non-finite', () => {
    expect(formatDuration(null)).toBe('—')
    expect(formatDuration(undefined)).toBe('—')
    expect(formatDuration(-1)).toBe('—')
    expect(formatDuration(Number.NaN)).toBe('—')
  })
})

describe('formatClock and formatDateTime', () => {
  it('uses a 24-hour clock in the given zone', () => {
    expect(formatClock('2026-12-31T18:00:00Z', 'UTC')).toBe('18:00')
    expect(formatClock('2026-12-31T06:30:00Z', 'Asia/Kolkata')).toBe('12:00')
  })
  it('falls back to the local zone for a bad zone, and a dash for bad input', () => {
    expect(formatClock('2026-12-31T18:00:00Z', 'Not/AZone')).toMatch(/^\d{2}:\d{2}$/)
    expect(formatClock(null)).toBe('—')
    expect(formatClock('nope')).toBe('—')
  })
  it('formats date and time', () => {
    expect(formatDateTime('2026-12-31T18:05:00Z', 'UTC')).toBe('31 Dec, 18:05')
    expect(formatDateTime(null)).toBe('—')
  })
})

describe('status labels and tones', () => {
  it('has a label and tone for every run status', () => {
    for (const s of RUN_STATUSES) {
      expect(RUN_STATUS_LABEL[s]).toBeTruthy()
      expect(['good', 'warn', 'bad', 'info', 'muted']).toContain(runStatusTone(s))
    }
    expect(runStatusTone('success')).toBe('good')
    expect(runStatusTone('partial')).toBe('warn')
    expect(runStatusTone('failed')).toBe('bad')
    expect(runStatusTone('running')).toBe('info')
    expect(runStatusTone('skipped')).toBe('muted')
  })
  it('has a label and tone for every job status', () => {
    for (const s of JOB_STATUSES) {
      expect(JOB_STATUS_LABEL[s]).toBeTruthy()
      expect(jobStatusTone(s)).toBeTruthy()
    }
    expect(JOB_STATUS_LABEL.sent_to_applyforge).toBe('Sent to ApplyForge')
    expect(jobStatusTone('rejected')).toBe('bad')
    expect(jobStatusTone('dismissed')).toBe('muted')
  })
  it('tones decisions, log levels and source statuses', () => {
    expect(decisionTone('match')).toBe('good')
    expect(decisionTone('review')).toBe('warn')
    expect(decisionTone('rejected')).toBe('muted')
    expect(logLevelTone('error')).toBe('bad')
    expect(logLevelTone('warning')).toBe('warn')
    expect(logLevelTone('info')).toBe('info')
    expect(logLevelTone('debug')).toBe('muted')
    expect(sourceStatusTone('ok')).toBe('good')
    expect(sourceStatusTone('failed')).toBe('bad')
    expect(sourceStatusTone('skipped')).toBe('muted')
  })
  it('knows which runs are active', () => {
    expect(isRunActive('queued')).toBe(true)
    expect(isRunActive('running')).toBe(true)
    expect(isRunActive('success')).toBe(false)
    expect(isRunActive('interrupted')).toBe(false)
  })
  it('tones scores against thresholds', () => {
    expect(scoreTone(85)).toBe('good')
    expect(scoreTone(55)).toBe('warn')
    expect(scoreTone(20)).toBe('bad')
    expect(scoreTone(65, { match: 60, review: 40 })).toBe('good')
    expect(scoreTone(70, { match: 80, review: 70 })).toBe('warn')
  })
})

describe('job status transitions (API.md)', () => {
  const expected: Record<JobStatus, JobStatus[]> = {
    new: ['shortlisted', 'dismissed'],
    dismissed: ['new'],
    shortlisted: ['new', 'dismissed', 'sent_to_applyforge'],
    sent_to_applyforge: ['applied', 'shortlisted'],
    applied: ['assessment', 'interview', 'rejected'],
    assessment: ['interview', 'rejected'],
    interview: ['offer', 'rejected'],
    offer: [],
    rejected: [],
  }

  it('matches the contract table exactly', () => {
    expect(JOB_TRANSITIONS).toEqual(expected)
    for (const s of JOB_STATUSES) expect(allowedNextStatuses(s)).toEqual(expected[s])
  })

  it('canTransition agrees with the table for every pair', () => {
    for (const from of JOB_STATUSES) {
      for (const to of JOB_STATUSES) expect(canTransition(from, to)).toBe(expected[from].includes(to))
    }
  })

  it('never allows a status to move to itself', () => {
    for (const s of JOB_STATUSES) expect(canTransition(s, s)).toBe(false)
  })

  it('returns a copy that callers cannot use to change the table', () => {
    const list = allowedNextStatuses('new')
    list.push('offer')
    expect(allowedNextStatuses('new')).toEqual(['shortlisted', 'dismissed'])
  })

  it('offers ApplyForge only for shortlisted or already sent jobs', () => {
    const ok = JOB_STATUSES.filter(canSendToApplyForge)
    expect(ok).toEqual(['shortlisted', 'sent_to_applyforge'])
  })
})

describe('parseList, formatList, sameList', () => {
  it('splits on commas, newlines and semicolons and trims', () => {
    expect(parseList('a, b\nc')).toEqual(['a', 'b', 'c'])
    expect(parseList(' Python ;  MCP\r\n\nKubernetes , ')).toEqual(['Python', 'MCP', 'Kubernetes'])
  })
  it('drops blanks and case-insensitive duplicates, keeping the first spelling', () => {
    expect(parseList(',,\n ,')).toEqual([])
    expect(parseList('Python, python, PYTHON, Go')).toEqual(['Python', 'Go'])
  })
  it('keeps phrases with spaces', () => {
    expect(parseList('campus only, 5+ years')).toEqual(['campus only', '5+ years'])
  })
  it('round-trips through formatList', () => {
    const list = ['SRE', 'Platform Engineer', 'AI Engineer']
    expect(parseList(formatList(list))).toEqual(list)
    expect(formatList([])).toBe('')
  })
  it('compares lists in order', () => {
    expect(sameList(['a', 'b'], ['a', 'b'])).toBe(true)
    expect(sameList(['a', 'b'], ['b', 'a'])).toBe(false)
    expect(sameList(['a'], ['a', 'b'])).toBe(false)
  })
})

describe('runSummary', () => {
  it('summarises totals and the success rate', () => {
    const s = runSummary({ runs: 28, success: 24, partial: 3, failed: 1, interrupted: 0, skipped: 0 })
    expect(s).toEqual({ runs: 28, ok: 24, partial: 3, failed: 1, successRate: 86, label: '86% succeeded' })
  })
  it('leaves skipped runs out of the rate and counts interrupted as failed', () => {
    const s = runSummary({ runs: 10, success: 4, partial: 0, failed: 1, interrupted: 1, skipped: 4 })
    expect(s.successRate).toBe(67)
    expect(s.failed).toBe(2)
  })
  it('handles no runs', () => {
    expect(runSummary(null).successRate).toBeNull()
    expect(runSummary({ runs: 2, success: 0, partial: 0, failed: 0, interrupted: 0, skipped: 2 }).label).toBe('No runs yet')
  })
})

describe('polling helpers', () => {
  it('polls fast only while a run is active', () => {
    expect(nextPollMs({ activeRunId: 4 })).toBe(POLL_ACTIVE_MS)
    expect(nextPollMs({ activeRunId: 0 })).toBe(POLL_ACTIVE_MS)
    expect(nextPollMs({ activeRunId: null })).toBe(POLL_IDLE_MS)
    expect(nextPollMs(null)).toBe(POLL_IDLE_MS)
    expect(POLL_ACTIVE_MS).toBe(5000)
    expect(POLL_IDLE_MS).toBe(60000)
  })
  it('detects when a run finishes', () => {
    expect(runJustFinished({ activeRunId: 3 }, { activeRunId: null })).toBe(true)
    expect(runJustFinished({ activeRunId: 3 }, { activeRunId: 3 })).toBe(false)
    expect(runJustFinished({ activeRunId: null }, { activeRunId: null })).toBe(false)
    expect(runJustFinished(null, { activeRunId: null })).toBe(false)
  })
})

describe('breakdownRows', () => {
  it('uses the 40/20/15/15/10 maxima in order', () => {
    const rows = breakdownRows({ skills: 30, experience: 20, title: 7.5, domain: 0, company: 5 })
    expect(rows.map((r) => r.key)).toEqual(['skills', 'experience', 'title', 'domain', 'company'])
    expect(rows.map((r) => r.max)).toEqual([40, 20, 15, 15, 10])
    expect(rows.map((r) => r.pct)).toEqual([75, 100, 50, 0, 50])
    expect(Object.values(BREAKDOWN_MAX).reduce((a, b) => a + b, 0)).toBe(100)
  })
  it('clamps out-of-range values', () => {
    const rows = breakdownRows({ skills: 55, experience: -3, title: 15, domain: 15, company: 10 })
    expect(rows[0]).toMatchObject({ value: 40, pct: 100 })
    expect(rows[1]).toMatchObject({ value: 0, pct: 0 })
  })
})

function mk(p: Partial<JobSummary>): JobSummary {
  return {
    id: 'x', company: 'C', title: 'T', location: '', postedAt: null, score: 50, decision: 'review', rejectReason: '',
    reason: '', status: 'new', sources: [], links: [], matchedSkills: [], missingSkills: [], minExperience: null,
    salary: '', closed: false, applyforgeJobId: null, firstSeenAt: '', lastSeenAt: '2026-12-30T00:00:00Z', ...p,
  }
}

describe('sortJobs, jobSources, primaryUrl, safeUrl', () => {
  const jobs = [
    mk({ id: 'a', score: 60, title: 'beta', lastSeenAt: '2026-12-29T00:00:00Z' }),
    mk({ id: 'b', score: 90, title: 'Alpha', lastSeenAt: '2026-12-31T00:00:00Z' }),
    mk({ id: 'c', score: 60, title: 'gamma', lastSeenAt: '2026-12-30T00:00:00Z' }),
  ]
  it('sorts by score descending by default, stable on ties', () => {
    expect(sortJobs(jobs, 'score').map((j) => j.id)).toEqual(['b', 'a', 'c'])
    expect(sortJobs(jobs, 'score', 'asc').map((j) => j.id)).toEqual(['a', 'c', 'b'])
  })
  it('sorts text case-insensitively ascending and dates descending', () => {
    expect(sortJobs(jobs, 'title').map((j) => j.id)).toEqual(['b', 'a', 'c'])
    expect(sortJobs(jobs, 'lastSeenAt').map((j) => j.id)).toEqual(['b', 'c', 'a'])
  })
  it('does not mutate the input', () => {
    sortJobs(jobs, 'title')
    expect(jobs.map((j) => j.id)).toEqual(['a', 'b', 'c'])
  })
  it('collects unique sorted sources', () => {
    expect(jobSources([mk({ sources: ['lever', 'adzuna'] }), mk({ sources: ['adzuna', 'gmail'] })])).toEqual(['adzuna', 'gmail', 'lever'])
  })
  it('only accepts http(s) links', () => {
    expect(safeUrl('https://jobs.example.com/1')).toBe('https://jobs.example.com/1')
    expect(safeUrl('javascript:alert(1)')).toBe('')
    expect(safeUrl('not a url')).toBe('')
    expect(safeUrl(null)).toBe('')
    expect(primaryUrl(mk({ links: [{ source: 'x', url: 'javascript:void 0' }, { source: 'y', url: 'http://a.test/j' }] }))).toBe('http://a.test/j')
    expect(primaryUrl(mk({ links: [] }))).toBe('')
  })
})

describe('filterLogs', () => {
  const logs: RunLog[] = [
    { at: '', level: 'debug', stage: 'fetch', source: 'lever', message: '1' },
    { at: '', level: 'info', stage: 'fetch', source: 'greenhouse', message: '2' },
    { at: '', level: 'warning', stage: 'score', source: 'lever', message: '3' },
    { at: '', level: 'error', stage: 'fetch', source: 'lever', message: '4' },
  ]
  it('filters by source', () => {
    expect(filterLogs(logs, { source: 'lever' }).map((l) => l.message)).toEqual(['1', '3', '4'])
  })
  it('filters by minimum level', () => {
    expect(filterLogs(logs, { minLevel: 'warning' }).map((l) => l.message)).toEqual(['3', '4'])
  })
  it('combines both and returns everything with no filter', () => {
    expect(filterLogs(logs, { source: 'lever', minLevel: 'info' }).map((l) => l.message)).toEqual(['3', '4'])
    expect(filterLogs(logs)).toHaveLength(4)
  })
})

describe('schedule helpers', () => {
  it('toggles hours, keeping them sorted and in range', () => {
    expect(toggleHour(DEFAULT_HOURS, 9)).toEqual([0, 6, 9, 12, 18])
    expect(toggleHour([0, 6, 12, 18], 6)).toEqual([0, 12, 18])
    expect(toggleHour([], 24)).toEqual([])
    expect(toggleHour([], -1)).toEqual([])
  })
  it('formats hours', () => {
    expect(formatHours([18, 0, 6])).toBe('00:00, 06:00, 18:00')
    expect(formatHours([])).toBe('No runs scheduled')
  })
})

describe('validateFilters', () => {
  const base: Filters = {
    roles: [], maxMinExperience: 2, stretchExperience: 3, locations: [], companiesAllow: [], companiesBlock: [],
    blockWords: [], maxAgeDays: 14, skills: [], thresholds: { match: 70, review: 50 },
  }
  it('accepts sane filters', () => { expect(validateFilters(base)).toEqual([]) })
  it('rejects review above match and out-of-range thresholds', () => {
    expect(validateFilters({ ...base, thresholds: { match: 50, review: 70 } })[0]).toMatch(/review threshold/)
    expect(validateFilters({ ...base, thresholds: { match: 120, review: 50 } })[0]).toMatch(/0 and 100/)
  })
  it('rejects negative or empty numbers', () => {
    expect(validateFilters({ ...base, maxAgeDays: -1 })).toEqual(['Max age (days) must be zero or more.'])
    expect(validateFilters({ ...base, maxMinExperience: Number.NaN })).toHaveLength(1)
  })
})

describe('statusErrorMessage', () => {
  it('explains a disabled server', () => {
    expect(statusErrorMessage({ kind: 'not_found' })).toBe('Job Radar is turned off on this server (set JOBRADAR_ENABLED=true).')
  })
  it('explains auth and network problems', () => {
    expect(statusErrorMessage({ kind: 'auth' })).toMatch(/token/)
    expect(statusErrorMessage({ kind: 'network' })).toMatch(/reach/)
    expect(statusErrorMessage({ kind: 'server' })).toMatch(/could not load/)
  })
})

describe('isSampleJob', () => {
  it('is true only when every source is the sample feed', () => {
    expect(isSampleJob(['sample:greenhouse', 'sample:lever'])).toBe(true)
    expect(isSampleJob(['samples'])).toBe(true)
    expect(isSampleJob(['sample:greenhouse', 'greenhouse'])).toBe(false)
    expect(isSampleJob([])).toBe(false)
  })
})
