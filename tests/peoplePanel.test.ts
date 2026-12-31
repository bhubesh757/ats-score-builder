import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it, vi } from 'vitest'
import { createJobRadarClient } from '../src/jobradar/api'
import { fillNote, PeoplePanel, PeopleResult } from '../src/jobradar/PeoplePanel'
import { PortalsTab, portalDefaults } from '../src/jobradar/PortalsTab'
import type { People } from '../src/jobradar/types'

const people: People = {
  company: 'Acme', fromAi: true, note: 'Hi {name}, I saw the SRE role.',
  targets: [{ title: 'Technical Recruiter', why: 'Screens applicants.', linkedin: 'https://www.linkedin.com/search/results/people/?keywords=x', google: 'javascript:alert(1)' }],
  companyPeople: 'https://www.linkedin.com/search/results/people/?keywords=Acme',
}

describe('suggestPeople', () => {
  it('POSTs without a body and validates the reply', async () => {
    const fetch = vi.fn(async (_url: RequestInfo | URL, _init?: RequestInit) => new Response(JSON.stringify(people)))
    const r = await createJobRadarClient({ fetch, baseUrl: 'http://x' }).suggestPeople('a/1')
    expect(r).toEqual(people)
    expect(fetch.mock.calls[0][0]).toBe('http://x/api/jobradar/jobs/a%2F1/people')
    expect(fetch.mock.calls[0][1]).toMatchObject({ method: 'POST', body: undefined })
  })
})

describe('people panel', () => {
  it('fills the first name, with a fallback so {name} is never copied', () => {
    expect(fillNote('Hi {name}, {name}', ' Priya ')).toBe('Hi Priya, Priya')
    expect(fillNote('Hi {name}', '')).toBe('Hi there')
    expect(fillNote('Hi {name}', '$&')).toBe('Hi $&')
  })

  it('shows targets, the AI badge, the note with its length, and no unsafe link', () => {
    const html = renderToStaticMarkup(createElement(PeopleResult, { people }))
    expect(html).toContain('>AI<')
    expect(html).toContain('Technical Recruiter')
    expect(html).toContain('Search LinkedIn')
    expect(html).not.toContain('javascript:')
    expect(html).toContain('Everyone at Acme on LinkedIn')
    expect(html).toContain('Hi there, I saw the SRE role.')
    expect(html).toContain('/ 300 characters')
    expect(renderToStaticMarkup(createElement(PeopleResult, { people: { ...people, fromAi: false } }))).toContain('Suggested titles')
  })

  it('says nothing is sent, and cannot search without a company', () => {
    const client = createJobRadarClient()
    const html = renderToStaticMarkup(createElement(PeoplePanel, { jobId: '1', company: 'Acme', client, onError: () => {} }))
    expect(html).toContain('People at Acme')
    expect(html).toContain('Nothing is sent')
    expect(renderToStaticMarkup(createElement(PeoplePanel, { jobId: '1', company: '', client, onError: () => {} }))).toContain('disabled=""')
  })
})

describe('portals tab', () => {
  it('pre-fills from the saved filters', () => {
    expect(portalDefaults(null)).toEqual({ roles: '', location: 'India', years: '', days: 7 })
    const v = portalDefaults({ roles: ['SRE', 'AI Engineer'], locations: ['Chennai'], maxMinExperience: 2 } as Parameters<typeof portalDefaults>[0])
    expect(v).toEqual({ roles: 'SRE, AI Engineer', location: 'Chennai', years: '2', days: 7 })
    const html = renderToStaticMarkup(createElement(PortalsTab, { value: v, onChange: () => {}, onOpenFlow: () => {} }))
    for (const p of ['LinkedIn', 'Naukri', 'Indeed', 'Foundit', 'Glassdoor', 'Google Jobs']) expect(html).toContain(`Search AI Engineer on ${p}`)
    expect(html).toContain('JSearch')
  })
})
