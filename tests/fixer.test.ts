import { describe, expect, it, vi } from 'vitest'
import type { FitResult, JD, Resume, RewriteResult } from '../src/ai/schemas'
import { runFixLoop, type FixerDeps } from '../src/fix/fixer'
import { scoreResume, type ScoreReport } from '../src/score/scorer'
import { ALL_MET_FIT, NOW, backendJd, strongResume, weakResume } from './fixtures/resume'

const noneMet: FitResult = { items: backendJd.mustHave.map((r) => ({ requirement: r, status: 'not_met', evidence: null })), titleDomainRelevance: 0, notes: '' }
const score = (resume: Resume, fit: FitResult, jd: JD = backendJd): ScoreReport =>
  scoreResume({ resume, jd, fit, now: NOW })

/** The weak resume plus the skills the user has confirmed; the only "honest" uplift available. */
const tickedSkills = ['Python', 'AWS', 'Docker']
const candidate = (): Resume => {
  const r = structuredClone(weakResume)
  r.skills = [{ group: 'Tools', items: ['Excel', 'Canva', 'Microsoft Office', 'Python', 'AWS', 'Docker'] }]
  return r
}
const out = (resume: Resume): RewriteResult => ({ resume, changes: [{ field: 'skills', before: 'Excel', after: 'Excel, Python', reason: 'confirmed' }], guard: { ok: true, violations: [] } })
const blocked = (original: Resume, violations: string[]): RewriteResult => ({ resume: original, changes: [], guard: { ok: false, violations } })

function setup(opts: { original?: Resume; fit?: FitResult; jd?: JD; rewrite?: FixerDeps['rewrite']; assess?: FixerDeps['assess'] } = {}) {
  const original = opts.original ?? weakResume
  const jd = opts.jd ?? backendJd
  const originalReport = score(original, opts.fit ?? noneMet, jd)
  const rewrite = vi.fn(opts.rewrite ?? (async () => out(candidate())))
  const assess = vi.fn(opts.assess ?? (async () => ALL_MET_FIT))
  return { original, jd, originalReport, rewrite, assess, deps: { rewrite, assess, now: NOW } as FixerDeps }
}

describe('runFixLoop - stop conditions', () => {
  it('returns already_at_target without any rewrite call when score >= target', async () => {
    const originalReport = score(strongResume, ALL_MET_FIT)
    expect(originalReport.total).toBeGreaterThanOrEqual(80)
    const rewrite = vi.fn(async () => out(strongResume))
    const assess = vi.fn(async () => ALL_MET_FIT)
    const r = await runFixLoop({ original: strongResume, originalReport, jd: backendJd, tickedSkills: [], target: 80 }, { rewrite, assess, now: NOW })
    expect(r.stopReason).toBe('already_at_target')
    expect(rewrite).not.toHaveBeenCalled()
    expect(assess).not.toHaveBeenCalled()
    expect(r.before).toBe(r.after)
    expect(r.iterations).toEqual([])
    expect(r.resume).toBe(strongResume)
  })

  it('runs the loop for a low score and stops at target_reached', async () => {
    const s = setup()
    const candTotal = score(candidate(), ALL_MET_FIT).total
    expect(candTotal).toBeGreaterThan(s.originalReport.total)
    const r = await runFixLoop({ original: s.original, originalReport: s.originalReport, jd: s.jd, tickedSkills, target: candTotal }, s.deps)
    expect(s.rewrite).toHaveBeenCalledTimes(1)
    expect(s.assess).toHaveBeenCalledTimes(1)
    expect(r.stopReason).toBe('target_reached')
    expect(r.before).toBe(s.originalReport.total)
    expect(r.after).toBe(candTotal)
    expect(r.iterations).toEqual([expect.objectContaining({ n: 1, accepted: true, scoreBefore: r.before, scoreAfter: r.after })])
    expect(r.changes.length).toBe(1)
    expect(r.error).toBeUndefined()
  })

  it('stops with min_gain when the accepted gain is under 2 points', async () => {
    // Find a requirements-fit value that moves the total by exactly 1 point, deterministically.
    const s = setup({ original: weakResume, rewrite: async () => out(weakResume) })
    let rel = -1
    for (let i = 0; i <= 100 && rel < 0; i++) {
      const r = i / 100
      const t = score(weakResume, { ...noneMet, titleDomainRelevance: r }).total
      if (t - s.originalReport.total === 1) rel = r
    }
    expect(rel, 'no 1-point step found; scorer granularity changed').toBeGreaterThanOrEqual(0)
    s.assess.mockImplementation(async () => ({ ...noneMet, titleDomainRelevance: rel }))
    const r = await runFixLoop({ original: s.original, originalReport: s.originalReport, jd: s.jd, tickedSkills: [], target: 100 }, s.deps)
    expect(r.stopReason).toBe('min_gain')
    expect(r.after - r.before).toBe(1)
    expect(s.rewrite).toHaveBeenCalledTimes(1)
  })

  it('never runs more than 3 iterations by default and reports max_iterations', async () => {
    let k = 0
    const s = setup({
      assess: async () => { k++; return { ...noneMet, titleDomainRelevance: Math.min(1, 0.3 * k) } },
    })
    const r = await runFixLoop({ original: s.original, originalReport: s.originalReport, jd: s.jd, tickedSkills, target: 100 }, s.deps)
    expect(s.rewrite).toHaveBeenCalledTimes(3)
    expect(r.iterations.length).toBe(3)
    expect(r.iterations.every((i) => i.accepted)).toBe(true)
    expect(r.stopReason).toBe('max_iterations')
    expect(r.after).toBeLessThan(100)
  })

  it('respects a custom maxIterations', async () => {
    let k = 0
    const s = setup({ assess: async () => { k++; return { ...noneMet, titleDomainRelevance: Math.min(1, 0.3 * k) } } })
    const r = await runFixLoop({ original: s.original, originalReport: s.originalReport, jd: s.jd, tickedSkills, target: 100, maxIterations: 1 }, s.deps)
    expect(s.rewrite).toHaveBeenCalledTimes(1)
    expect(r.stopReason).toBe('max_iterations')
  })

  it('stops with no_improvement and keeps the original when a rewrite does not raise the score', async () => {
    const s = setup({ rewrite: async () => out(weakResume), assess: async () => noneMet })
    const r = await runFixLoop({ original: s.original, originalReport: s.originalReport, jd: s.jd, tickedSkills: [], target: 80 }, s.deps)
    expect(r.stopReason).toBe('no_improvement')
    expect(r.resume).toBe(s.original)
    expect(r.after).toBe(r.before)
    expect(r.iterations[0].accepted).toBe(false)
  })

  it('reports progress messages through onProgress', async () => {
    const s = setup()
    const msgs: string[] = []
    await runFixLoop({ original: s.original, originalReport: s.originalReport, jd: s.jd, tickedSkills, target: 80 }, s.deps, (m) => msgs.push(m))
    expect(msgs[0]).toMatch(/Rewrite 1 of 3/)
  })
})

describe('runFixLoop - fabrication guard (the check itself runs on the server)', () => {
  it('passes the untouched original and the current resume to the server on every iteration', async () => {
    const s = setup()
    await runFixLoop({ original: s.original, originalReport: s.originalReport, jd: s.jd, tickedSkills, target: 100, maxIterations: 1 }, s.deps)
    const args = s.rewrite.mock.calls[0][0]
    expect(args.original).toBe(s.original)
    expect(args.resume).toBe(s.original)
    expect(args.tickedSkills).toEqual(tickedSkills)
  })

  it('when the server reports guard.ok=false, keeps the original with an error and stops with guard_failed', async () => {
    const s = setup({ rewrite: async () => blocked(weakResume, ['Skill not in the original resume or the confirmed list: "Rust"']) })
    const r = await runFixLoop({ original: s.original, originalReport: s.originalReport, jd: s.jd, tickedSkills, target: 100 }, s.deps)
    expect(s.rewrite).toHaveBeenCalledTimes(1)
    expect(s.assess).not.toHaveBeenCalled()
    expect(r.stopReason).toBe('guard_failed')
    expect(r.resume).toEqual(s.original)
    expect(r.after).toBe(r.before)
    expect(r.error).toMatch(/blocked/)
    expect(r.iterations.at(-1)?.guardViolations.join(' ')).toMatch(/Rust/)
    expect(r.changes).toEqual([])
  })

  it('keeps an earlier accepted rewrite when a later iteration is blocked', async () => {
    let k = 0
    const s = setup({
      rewrite: async () => (++k === 1 ? out(candidate()) : blocked(candidate(), ['New number not in the original resume: 40'])),
      assess: async () => ({ ...noneMet, titleDomainRelevance: 0.3 }),
    })
    const r = await runFixLoop({ original: s.original, originalReport: s.originalReport, jd: s.jd, tickedSkills, target: 100 }, s.deps)
    expect(r.stopReason).toBe('guard_failed')
    expect(r.iterations.map((i) => i.accepted)).toEqual([true, false])
    expect(r.after).toBeGreaterThan(r.before)
    expect(r.error).toMatch(/New number/)
  })

  it('propagates a server error (for example quota) to the caller', async () => {
    const s = setup({ rewrite: async () => { throw new Error('quota') } })
    await expect(runFixLoop({ original: s.original, originalReport: s.originalReport, jd: s.jd, tickedSkills, target: 100 }, s.deps)).rejects.toThrow('quota')
  })
})

describe('runFixLoop - gaps', () => {
  it('lists honest reasons for years, requirements and keywords', async () => {
    const jd: JD = { ...backendJd, yearsRequired: 10 }
    const fit: FitResult = {
      items: [
        { requirement: 'Python', status: 'met', evidence: null },
        { requirement: 'AWS', status: 'partial', evidence: 'Used Excel' },
        { requirement: 'Docker', status: 'not_met', evidence: null },
        { requirement: 'PostgreSQL', status: 'not_met', evidence: null },
        { requirement: 'REST APIs', status: 'not_met', evidence: null },
      ],
      titleDomainRelevance: 0, notes: '',
    }
    const s = setup({ jd, fit, rewrite: async () => out(weakResume), assess: async () => fit })
    const r = await runFixLoop({ original: s.original, originalReport: s.originalReport, jd, tickedSkills: ['Terraform'], target: 80 }, s.deps)
    const years = r.gaps.find((g) => g.kind === 'years')
    expect(years?.canTick).toBe(false)
    expect(years?.reason).toMatch(/cannot be changed honestly/)
    const aws = r.gaps.find((g) => g.kind === 'requirement' && g.term === 'AWS')
    expect(aws?.reason).toMatch(/partly/i)
    const docker = r.gaps.find((g) => g.kind === 'requirement' && g.term === 'Docker')
    expect(docker?.reason).toMatch(/No supporting evidence/)
    const genAi = r.gaps.find((g) => g.kind === 'keyword' && g.term === 'Generative AI')
    expect(genAi?.canTick).toBe(true)
    expect(genAi?.reason).toMatch(/only if you really have it/)
    expect(r.gaps.some((g) => g.kind === 'keyword' && g.term === 'Terraform')).toBe(false)
  })

  it('does not raise a years gap when the resume meets the requirement', async () => {
    const s = setup({ jd: { ...backendJd, yearsRequired: 5 } })
    const r = await runFixLoop({ original: s.original, originalReport: s.originalReport, jd: s.jd, tickedSkills: [], target: 80 }, s.deps)
    expect(r.gaps.some((g) => g.kind === 'years')).toBe(false)
  })
})
