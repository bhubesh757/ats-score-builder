import { describe, expect, it } from 'vitest'
import { stem } from '../src/score/stem'

const family = (...words: string[]) => new Set(words.map(stem)).size

describe('stem', () => {
  it('maps the automation family to one stem', () => {
    expect(family('automate', 'automated', 'automation', 'automating')).toBe(1)
  })

  it('maps deploy inflections to one stem', () => {
    expect(family('deploy', 'deploys', 'deployed', 'deploying', 'deployment')).toBe(1)
  })

  it('maps design inflections to one stem', () => {
    expect(family('design', 'designs', 'designed', 'designing', 'designer')).toBe(1)
  })

  it('maps test inflections to one stem', () => {
    expect(family('test', 'tests', 'tested', 'testing')).toBe(1)
  })

  it('maps plural analytics/languages to a stem that matches the singular form', () => {
    expect(stem('languages')).toBe(stem('language'))
    expect(stem('analytics')).toBe(stem('analytic'))
  })

  it('is case-insensitive', () => {
    expect(stem('Automated')).toBe(stem('automated'))
    expect(stem('AUTOMATION')).toBe(stem('automation'))
  })

  it('leaves short words, numbers and tech tokens alone', () => {
    expect(stem('sql')).toBe('sql')
    expect(stem('c++')).toBe('c++')
    expect(stem('k8s')).toBe('k8s')
  })

  it('does not merge unrelated words', () => {
    expect(stem('python')).not.toBe(stem('java'))
    expect(stem('analysis')).not.toBe(stem('analy'))
  })

  it('maps engineer / engineering / engineers to one stem', () => {
    expect(family('engineer', 'engineers', 'engineering')).toBe(1)
  })
})
