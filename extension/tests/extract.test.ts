import { describe, expect, it } from 'vitest'
import { cleanText, extractJob, jdCueCount, MAX_JD_CHARS } from '../src/extract'
import { fakeDocument, parseHtml } from './fakeDom'

// All fixtures are invented: made-up companies, roles and markup shaped like each job board.
const JD = `<p>About the role</p><p>You will build data pipelines for our analytics platform.</p>
<ul><li>5+ years of experience with Python and SQL</li><li>Experience with Airflow</li></ul>
<p>Requirements: strong communication skills.</p>`

const page = (head: string, body: string) => `<html><head>${head}</head><body><nav>Home Jobs Sign in</nav>${body}<footer>© Example</footer><script>var x = "<p>not text</p>"</script></body></html>`

describe('fake DOM (test helper)', () => {
  it('parses nesting, attributes and selectors', () => {
    const root = parseHtml('<div class="a b" id="x"><span data-qa="t">Hi &amp; bye</span><img alt="logo"><p>two</p></div>')
    expect(root.querySelector('div.a.b#x span[data-qa="t"]')?.textContent).toBe('Hi & bye')
    expect(root.querySelector('[class*="b"]')?.tagName).toBe('DIV')
    expect(root.querySelector('img')?.getAttribute('alt')).toBe('logo')
    expect(root.querySelectorAll('span, p').length).toBe(2)
  })
})

describe('cleanText', () => {
  it('trims lines and collapses blank runs', () => {
    expect(cleanText('  a \t b \n\n\n\n c  ')).toBe('a b\n\nc')
  })
})

describe('extractJob: site extractors', () => {
  it('LinkedIn job view', () => {
    const doc = fakeDocument(page('<title>Data Engineer | Fernleaf Analytics | LinkedIn</title>', `
      <div class="job-details-jobs-unified-top-card__job-title"><h1>Data Engineer</h1></div>
      <div class="job-details-jobs-unified-top-card__company-name"><a href="/company/fernleaf">Fernleaf Analytics</a></div>
      <aside>People also viewed: 40 other jobs with experience requirements and skills</aside>
      <div class="jobs-description__content"><h2>About the job</h2>${JD}</div>`), 'https://www.linkedin.com/jobs/view/123456/')
    const r = extractJob(doc)
    expect(r.source).toBe('linkedin')
    expect(r.title).toBe('Data Engineer')
    expect(r.company).toBe('Fernleaf Analytics')
    expect(r.url).toBe('https://www.linkedin.com/jobs/view/123456/')
    expect(r.text).toContain('5+ years of experience with Python and SQL')
    expect(r.text).not.toContain('People also viewed')
    expect(r.text.split('\n')).toContain('Experience with Airflow')
  })

  it('Indeed', () => {
    const doc = fakeDocument(page('<title>Backend Developer - Bramble Labs - Pune</title>', `
      <h1 data-testid="jobsearch-JobInfoHeader-title"><span>Backend Developer</span></h1>
      <div data-testid="inlineHeader-companyName"><a href="/cmp/bramble">Bramble Labs</a></div>
      <div id="jobDescriptionText">${JD}</div>`), 'https://in.indeed.com/viewjob?jk=abc')
    const r = extractJob(doc)
    expect([r.source, r.title, r.company]).toEqual(['indeed', 'Backend Developer', 'Bramble Labs'])
    expect(r.text).toContain('You will build data pipelines')
  })

  it('Naukri (hashed class names)', () => {
    const doc = fakeDocument(page('<title>Naukri</title>', `
      <h1 class="styles_jd-header-title__rZwM1">Senior QA Engineer</h1>
      <div class="styles_jd-header-comp-name__MvqAI"><a href="/c">Quillmark Systems</a></div>
      <section class="styles_job-desc-container__txpYf"><div class="styles_JDC__dang-inner-html__h0K4t">${JD}</div></section>`),
    'https://www.naukri.com/job-listings-senior-qa-engineer-quillmark-1')
    const r = extractJob(doc)
    expect([r.source, r.title, r.company]).toEqual(['naukri', 'Senior QA Engineer', 'Quillmark Systems'])
    expect(r.text).toContain('Requirements: strong communication skills.')
  })

  it('Greenhouse (company from the page title)', () => {
    const doc = fakeDocument(page('<title>Job Application for Platform Engineer at Tidewater Robotics</title>', `
      <div class="job__title"><h1>Platform Engineer</h1></div>
      <div class="job__description">${JD}</div>
      <form id="application-form"><label>First name</label></form>`), 'https://job-boards.greenhouse.io/tidewater/jobs/42')
    const r = extractJob(doc)
    expect([r.source, r.title, r.company]).toEqual(['greenhouse', 'Platform Engineer', 'Tidewater Robotics'])
    expect(r.text).not.toContain('First name')
  })

  it('Lever (joins the description and the list sections)', () => {
    const doc = fakeDocument(page('<title>Northwind Health - Product Analyst</title>', `
      <div class="posting-headline"><h2>Product Analyst</h2></div>
      <div class="section-wrapper page-full-width">
        <div class="section page-centered" data-qa="job-description"><p>We are hiring a product analyst to own our dashboards and experiments.</p></div>
        <div class="section page-centered"><h3>What you will do</h3><ul><li>Define metrics with product managers</li></ul></div>
        <div class="section page-centered"><h3>Requirements</h3><ul><li>3+ years of SQL experience</li></ul></div>
      </div>`), 'https://jobs.lever.co/northwind/abc-123')
    const r = extractJob(doc)
    expect([r.source, r.title, r.company]).toEqual(['lever', 'Product Analyst', 'Northwind Health'])
    expect(r.text).toContain('own our dashboards')
    expect(r.text).toContain('3+ years of SQL experience')
    // the description section matches both selectors but appears once
    expect(r.text.match(/own our dashboards/g)).toHaveLength(1)
  })

  it('Workday (company from the host name)', () => {
    const doc = fakeDocument(page('<title>Workday</title>', `
      <h2 data-automation-id="jobPostingHeader">Site Reliability Engineer</h2>
      <div data-automation-id="jobPostingDescription">${JD}</div>`), 'https://cobaltway.wd5.myworkdayjobs.com/en-US/careers/job/SRE_R123')
    const r = extractJob(doc)
    expect([r.source, r.title, r.company]).toEqual(['workday', 'Site Reliability Engineer', 'Cobaltway'])
    expect(r.text).toContain('Experience with Airflow')
  })

  it('Wellfound', () => {
    const doc = fakeDocument(page('<title>Wellfound</title>', `
      <h1>Founding Frontend Engineer</h1>
      <a href="/company/pebblepath">Pebblepath</a>
      <div class="styles_jobDescription__x1"><p>We are a seed-stage team building scheduling tools.</p>${JD}</div>`),
    'https://wellfound.com/jobs/999-founding-frontend-engineer')
    const r = extractJob(doc)
    expect([r.source, r.title, r.company]).toEqual(['wellfound', 'Founding Frontend Engineer', 'Pebblepath'])
    expect(r.text).toContain('seed-stage team')
  })

  it('a known site whose layout changed falls back to the generic extractor', () => {
    const doc = fakeDocument(page('<title>Some role | LinkedIn</title>', `<h1>Some role</h1><main><p>Intro</p>${JD}<p>Benefits: remote work and learning budget for every engineer on the team.</p></main>`),
      'https://www.linkedin.com/jobs/view/1/')
    const r = extractJob(doc)
    expect(r.source).toBe('generic')
    expect(r.text).toContain('Experience with Airflow')
  })
})

describe('extractJob: selection and fallbacks', () => {
  it('uses the selection when there is one, but keeps the title, company and URL', () => {
    const doc = fakeDocument(page('<title>x</title>', `<h1 data-testid="jobsearch-JobInfoHeader-title">ML Engineer</h1><div id="jobDescriptionText">${JD}</div>`),
      'https://www.indeed.com/viewjob?jk=1', '  Must have: PyTorch, 3 years of experience.\n\n\n Nice to have: Rust  ')
    const r = extractJob(doc)
    expect(r.source).toBe('selection')
    expect(r.text).toBe('Must have: PyTorch, 3 years of experience.\n\nNice to have: Rust')
    expect(r.title).toBe('ML Engineer')
  })

  it('ignores a tiny accidental selection', () => {
    const doc = fakeDocument(page('<title>x</title>', `<div id="jobDescriptionText">${JD}</div>`), 'https://www.indeed.com/viewjob', 'Python')
    expect(extractJob(doc).source).toBe('indeed')
  })

  it('generic: picks the block that reads like a JD over longer unrelated text', () => {
    const filler = '<p>' + 'Our blog covers gardening, travel and food. '.repeat(30) + '</p>'
    const doc = fakeDocument(page('<title>Careers - Mosscroft</title><meta property="og:site_name" content="Mosscroft">', `
      <section class="blog">${filler}</section>
      <article><h1>Support Engineer</h1>${JD}<p>Benefits: health cover and a home office budget for all staff.</p></article>`),
    'https://careers.mosscroft.example/jobs/7')
    const r = extractJob(doc)
    expect(r.source).toBe('generic')
    expect(r.title).toBe('Support Engineer')
    expect(r.company).toBe('Mosscroft')
    expect(r.text).toContain('You will build data pipelines')
    expect(r.text).not.toContain('gardening')
  })

  it('generic: uses main or article even when it does not look like a JD', () => {
    const doc = fakeDocument(page('<title>Role</title>', '<main><p>Short page about a role.</p></main><div>Other</div>'), 'https://example.org/role')
    const r = extractJob(doc)
    expect(r.source).toBe('generic')
    expect(r.text).toBe('Short page about a role.')
    expect(r.title).toBe('Role')
  })

  it('body fallback: the trimmed body text, without scripts, capped in length', () => {
    const long = 'word '.repeat(6000)
    const doc = fakeDocument(page('<title>Plain</title>', `<div>${long}</div>`), 'https://example.org/plain')
    const r = extractJob(doc)
    expect(r.source).toBe('body')
    expect(r.text.startsWith('Home Jobs Sign in')).toBe(true)
    expect(r.text).not.toContain('not text')
    expect(r.text.length).toBeLessThanOrEqual(MAX_JD_CHARS)
  })

  it('counts JD cue phrases', () => {
    expect(jdCueCount('Responsibilities ... Requirements ... 3 years of experience')).toBe(4)
    expect(jdCueCount('A recipe for bread')).toBe(0)
  })
})
