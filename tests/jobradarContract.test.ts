import { describe, expect, it } from 'vitest'
import type { z } from 'zod'
import {
  ApplyForgeResultSchema, CheckLinksResultSchema, DigestSchema, JobDetailSchema, JobListSchema, MarkSentResultSchema,
  PreviewResultSchema, ProfileSuggestionSchema, RunDetailSchema, RunListSchema, SettingsSchema, SkillGapsSchema,
  SourceHealthSchema, StatusSchema,
} from '../src/jobradar/types'

const FIXTURES = import.meta.glob<unknown>('./fixtures/jobradar/*.json', { eager: true, import: 'default' })

// Real responses written by backend/scripts/jobradar_contract_fixtures.py (sample sources, mock model).
const load = (name: string): unknown =>
  FIXTURES[`./fixtures/jobradar/${name}.json`]

const cases: [string, z.ZodType][] = [
  ['status', StatusSchema], ['jobs', JobListSchema], ['job', JobDetailSchema], ['applyforge', ApplyForgeResultSchema],
  ['runs', RunListSchema], ['run', RunDetailSchema], ['settings', SettingsSchema], ['preview', PreviewResultSchema],
  ['skillGaps', SkillGapsSchema], ['sources', SourceHealthSchema], ['digest', DigestSchema],
  ['markSent', MarkSentResultSchema], ['profile', ProfileSuggestionSchema], ['checkLinks', CheckLinksResultSchema],
]

describe('Job Radar API contract (backend responses parse with the page schemas)', () => {
  it.each(cases)('%s', (name, schema) => {
    const r = schema.safeParse(load(name))
    expect(r.success, r.success ? '' : JSON.stringify(r.error.issues.slice(0, 3))).toBe(true)
  })

  it('a run lists all eight agents on one model', () => {
    const run = RunDetailSchema.parse(load('run'))
    expect(run.agents.map((a) => a.agent)).toEqual(['fetch', 'normalise', 'dedupe', 'filter', 'requirements', 'score', 'triage', 'store'])
    expect(new Set(run.agents.map((a) => a.model)).size).toBe(1)
  })

  it('settings saved by the page round-trip unchanged', () => {
    const s = SettingsSchema.parse(load('settings'))
    expect(s.filters.thresholds).toEqual({ match: 70, review: 50 })
    expect(s.schedule.hours).toEqual([0, 6, 12, 18])
  })
})
