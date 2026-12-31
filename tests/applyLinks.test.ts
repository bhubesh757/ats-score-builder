import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import { ApplyBlock, ApplyChips, applyLinks } from '../src/jobradar/ApplyLinks'

const links = [
  { source: 'linkedin', url: 'https://www.linkedin.com/jobs/view/1' },
  { source: 'naukri', url: 'https://www.naukri.com/job/2' },
  { source: 'indeed', url: 'javascript:alert(1)' },
  { source: 'naukri', url: 'https://www.naukri.com/job/2' },
]

describe('apply links', () => {
  it('keeps safe links only, once each', () => {
    expect(applyLinks(links).map((l) => l.label)).toEqual(['LinkedIn', 'Naukri'])
  })

  it('renders chips that open in a new tab', () => {
    const html = renderToStaticMarkup(createElement(ApplyChips, { links, title: 'SRE' }))
    expect(html.match(/<a /g)).toHaveLength(2)
    expect(html.match(/target="_blank" rel="noopener noreferrer"/g)).toHaveLength(2)
    expect(html).not.toContain('javascript:')
    expect(renderToStaticMarkup(createElement(ApplyChips, { links: [], title: 'SRE' }))).toContain('No link')
  })

  it('renders one primary button per portal', () => {
    const html = renderToStaticMarkup(createElement(ApplyBlock, { links, closed: true }))
    expect(html).toContain('Apply on LinkedIn')
    expect(html).toContain('Apply on Naukri')
    expect(html.match(/jr-btn primary/g)).toHaveLength(2)
    expect(html).toContain('looks closed')
    expect(renderToStaticMarkup(createElement(ApplyBlock, { links: [] }))).toContain('No apply link')
  })
})
