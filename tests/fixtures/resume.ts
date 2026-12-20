import type { JD, Resume } from '../../src/ai/schemas'

/** Fixed reference date so "Present" and computeYears are reproducible. */
export const NOW = new Date('2026-12-20T12:00:00Z')

/* ---------- strong backend resume (text + object, kept consistent) ---------- */

export const STRONG_RESUME_TEXT = `Priya Raman
Backend Software Engineer
priya.raman@example.com | +1 (415) 555-0142 | github.com/priyaraman

Summary
Backend engineer with 8 years building Python and Node.js services on AWS. Experienced with REST APIs, PostgreSQL and Docker.

Skills
Languages: Python, TypeScript, SQL
Cloud: AWS, Docker, Kubernetes, Terraform
Databases: PostgreSQL

Experience
Senior Software Engineer | Northwind Logistics | Austin, TX | Mar 2021 - Present
- Led migration of 14 monolith endpoints to Python microservices on AWS, cutting p95 latency by 35%
- Automated deployment pipelines with Docker and GitHub Actions, reducing release time from 3 hours to 25 minutes
- Mentored 4 engineers through code reviews and design docs

Software Engineer | Brightpath Systems | Remote | Jun 2018 - Feb 2021
- Built REST APIs in Node.js serving 2 million requests per day
- Designed PostgreSQL schemas and tuned slow queries, improving throughput by 20%

Projects
Streaming log parser (Go)
- Published an open-source streaming log parser with 300 GitHub stars

Education
B.Tech Computer Science | Anna University | 2014 - 2018 | CGPA 8.4

Certifications
- AWS Certified Developer - Associate
`

export const strongResume: Resume = {
  name: 'Priya Raman',
  email: 'priya.raman@example.com',
  phone: '+1 (415) 555-0142',
  links: [{ label: 'GitHub', url: 'github.com/priyaraman' }],
  headline: 'Backend Software Engineer',
  summary: 'Backend engineer with 8 years building Python and Node.js services on AWS. Experienced with REST APIs, PostgreSQL and Docker.',
  skills: [
    { group: 'Languages', items: ['Python', 'TypeScript', 'SQL'] },
    { group: 'Cloud', items: ['AWS', 'Docker', 'Kubernetes', 'Terraform'] },
    { group: 'Databases', items: ['PostgreSQL'] },
  ],
  experience: [
    {
      title: 'Senior Software Engineer', company: 'Northwind Logistics', location: 'Austin, TX',
      start: 'Mar 2021', end: 'Present',
      bullets: [
        'Led migration of 14 monolith endpoints to Python microservices on AWS, cutting p95 latency by 35%',
        'Automated deployment pipelines with Docker and GitHub Actions, reducing release time from 3 hours to 25 minutes',
        'Mentored 4 engineers through code reviews and design docs',
      ],
    },
    {
      title: 'Software Engineer', company: 'Brightpath Systems', location: 'Remote',
      start: 'Jun 2018', end: 'Feb 2021',
      bullets: [
        'Built REST APIs in Node.js serving 2 million requests per day',
        'Designed PostgreSQL schemas and tuned slow queries, improving throughput by 20%',
      ],
    },
  ],
  projects: [
    { name: 'Streaming log parser', stack: ['Go'], url: undefined, bullets: ['Published an open-source streaming log parser with 300 GitHub stars'] },
  ],
  education: [{ degree: 'B.Tech Computer Science', school: 'Anna University', start: '2014', end: '2018', cgpa: '8.4' }],
  certifications: ['AWS Certified Developer - Associate'],
}

/* ---------- weak marketing resume (no numbers, vague bullets, no backend skills) ---------- */

export const WEAK_RESUME_TEXT = `Jordan Lee
Marketing Coordinator
jordan.lee@example.com | (312) 555-0199

Summary
Enthusiastic team player who likes helping people and working on many projects.

Skills
Excel, Canva, Microsoft Office

Experience
Marketing Coordinator | Lakeside Retail | Chicago, IL | Jan 2022 - Present
- Helped with social media posts and newsletters
- Responsible for organizing events and meetings with vendors
- Used Excel to track budgets and sales reports

Marketing Assistant | Harbor Media | Chicago, IL | Jun 2020 - Dec 2021
- Answered customer emails and phone calls
- Updated the company website with new content

Education
BA Communications | Loyola University | 2016 - 2020
`

export const weakResume: Resume = {
  name: 'Jordan Lee',
  email: 'jordan.lee@example.com',
  phone: '(312) 555-0199',
  links: [],
  headline: 'Marketing Coordinator',
  summary: 'Enthusiastic team player who likes helping people and working on many projects.',
  skills: [{ group: 'Tools', items: ['Excel', 'Canva', 'Microsoft Office'] }],
  experience: [
    {
      title: 'Marketing Coordinator', company: 'Lakeside Retail', location: 'Chicago, IL',
      start: 'Jan 2022', end: 'Present',
      bullets: [
        'Helped with social media posts and newsletters',
        'Responsible for organizing events and meetings with vendors',
        'Used Excel to track budgets and sales reports',
      ],
    },
    {
      title: 'Marketing Assistant', company: 'Harbor Media', location: 'Chicago, IL',
      start: 'Jun 2020', end: 'Dec 2021',
      bullets: ['Answered customer emails and phone calls', 'Updated the company website with new content'],
    },
  ],
  projects: [],
  education: [{ degree: 'BA Communications', school: 'Loyola University', start: '2016', end: '2020', cgpa: undefined }],
  certifications: [],
}

/* ---------- job descriptions ---------- */

export const backendJd: JD = {
  title: 'Backend Engineer',
  company: 'Halcyon Cloud',
  seniority: 'Senior',
  yearsRequired: 5,
  mustHave: ['Python', 'AWS', 'Docker', 'REST APIs', 'PostgreSQL'],
  niceToHave: ['Kubernetes', 'Terraform', 'Generative AI'],
  responsibilities: ['Design and build scalable backend services', 'Own CI/CD pipelines'],
  keywordsWithSynonyms: [
    { term: 'Python', synonyms: [], weight: 3 },
    { term: 'AWS', synonyms: ['Amazon Web Services'], weight: 3 },
    { term: 'Docker', synonyms: ['containers'], weight: 2 },
    { term: 'REST APIs', synonyms: ['RESTful services'], weight: 2 },
    { term: 'PostgreSQL', synonyms: ['Postgres'], weight: 2 },
    { term: 'Kubernetes', synonyms: ['K8s'], weight: 2 },
    { term: 'Terraform', synonyms: ['infrastructure as code'], weight: 1 },
    { term: 'Generative AI', synonyms: ['GenAI'], weight: 1 },
    { term: 'CI/CD', synonyms: ['continuous integration'], weight: 1 },
  ],
}

export const marketingJd: JD = {
  title: 'Marketing Manager',
  company: undefined,
  seniority: 'Mid',
  yearsRequired: 3,
  mustHave: ['Social media', 'Event planning', 'Budget tracking', 'Google Analytics'],
  niceToHave: ['SEO', 'Email marketing'],
  responsibilities: ['Plan and run campaigns', 'Track the marketing budget'],
  keywordsWithSynonyms: [
    { term: 'Social media', synonyms: ['social'], weight: 3 },
    { term: 'Event planning', synonyms: ['event coordination'], weight: 3 },
    { term: 'Budget tracking', synonyms: ['budget management'], weight: 3 },
    { term: 'Google Analytics', synonyms: ['GA4'], weight: 2 },
    { term: 'Email marketing', synonyms: ['email campaigns', 'newsletters'], weight: 2 },
    { term: 'SEO', synonyms: ['search engine optimization'], weight: 1 },
  ],
}

/** Fit result a perfect candidate would get on the backend JD. */
export const ALL_MET_FIT = {
  items: backendJd.mustHave.map((r) => ({ requirement: r, status: 'met' as const, evidence: null })),
  titleDomainRelevance: 0.9,
  notes: '',
}
