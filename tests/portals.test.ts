import { describe, expect, it } from 'vitest'
import { linkedinLevels, portalLinks, safeUrl, sourceLabel } from '../src/jobradar/portals'

const links = (q: Partial<Parameters<typeof portalLinks>[0]> = {}) =>
  Object.fromEntries(portalLinks({ role: 'SRE', location: 'India', years: 2, days: 7, ...q }).map((l) => [l.portal, new URL(l.url)]))

describe('portalLinks', () => {
  it('builds one https link per portal with the role, place, experience and age', () => {
    const l = links()
    expect(Object.keys(l)).toEqual(['LinkedIn', 'Naukri', 'Indeed', 'Foundit', 'Glassdoor', 'Google Jobs', 'Wellfound', 'Instahyre', 'Cutshort'])
    expect(Object.values(l).every((u) => u.protocol === 'https:')).toBe(true)
    expect(l.LinkedIn.searchParams.get('keywords')).toBe('SRE')
    expect(l.LinkedIn.searchParams.get('f_E')).toBe('2,3')
    expect(l.LinkedIn.searchParams.get('f_TPR')).toBe('r604800')
    expect(l.Naukri.pathname).toBe('/sre-jobs-in-india')
    expect(l.Naukri.searchParams.get('experience')).toBe('2')
    expect(l.Indeed.searchParams.get('fromage')).toBe('7')
  })

  it('returns nothing without a role', () => {
    expect(portalLinks({ role: '  ', location: 'India', years: null, days: 7 })).toEqual([])
  })

  it('uses the remote filter instead of a place', () => {
    const l = links({ location: 'Remote' })
    expect(l.LinkedIn.searchParams.get('f_WT')).toBe('2')
    expect(l.LinkedIn.searchParams.has('location')).toBe(false)
    expect(l.Naukri.pathname).toBe('/sre-jobs')
  })

  it('leaves out experience and age when they are not usable numbers', () => {
    const l = links({ years: Number.NaN, days: 0 })
    expect(l.Naukri.searchParams.has('experience')).toBe(false)
    expect(l.LinkedIn.searchParams.has('f_E')).toBe(false)
    expect(l.LinkedIn.searchParams.has('f_TPR')).toBe(false)
    expect(Object.values(l).join(' ')).not.toContain('NaN')
  })

  it('spells out symbols in Naukri paths and encodes query text', () => {
    expect(links({ role: 'C++ Developer', location: '' }).Naukri.pathname).toBe('/c-plus-plus-developer-jobs')
    expect(links({ role: 'C#', location: '' }).Naukri.pathname).toBe('/c-sharp-jobs')
    expect(links({ role: '.NET & AI', location: '' }).Naukri.pathname).toBe('/dot-net-ai-jobs')
    expect(links({ role: 'R&D #1' }).LinkedIn.searchParams.get('keywords')).toBe('R&D #1')
  })

  it('maps years to LinkedIn levels', () => {
    expect([null, 0, 2, 5, 10].map(linkedinLevels)).toEqual(['', '1,2', '2,3', '3,4', '4,5'])
  })
})

describe('sourceLabel and safeUrl', () => {
  it('names portals and samples', () => {
    expect(sourceLabel('naukri')).toBe('Naukri')
    expect(sourceLabel('jsearch')).toBe('Google Jobs')
    expect(sourceLabel('greenhouse')).toBe('Greenhouse')
    expect(sourceLabel('sample:lever')).toBe('Sample (Lever)')
  })
  it('only allows http and https', () => {
    expect(safeUrl('javascript:alert(1)')).toBeNull()
    expect(safeUrl('not a url')).toBeNull()
    expect(safeUrl('https://a.example/x')).toBe('https://a.example/x')
  })
})
