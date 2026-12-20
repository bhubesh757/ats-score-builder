export interface ParseHealth {
  score: number
  max: 10
  percent: number
  issues: string[]
  passed: string[]
  pages: number
  wordCount: number
}

const WORDS_PER_PAGE = 500

/** Real phone shapes only: +CC numbers, (415) 555-0142, 415-555-0142, 98765 43210, 10 plain digits. Not "2014 - 2018". */
const PHONE_RE = /(?:\+\d[\d\s().-]{8,}\d)|(?:\(\d{3}\)\s?\d{3}[\s.-]?\d{4})|(?:\b\d{3}[\s.-]\d{3}[\s.-]\d{4}\b)|(?:\b\d{5}[\s-]\d{5}\b)|(?:\b\d{10}\b)/

/** A table-ish line: bordered with pipes (| a | b |), a markdown separator row, or wide column gaps / tabs. */
function isTableLine(l: string): boolean {
  return /\S\s{4,}\S.*\s{4,}\S/.test(l) || /\t.*\t/.test(l) ||
    /^\s*\|.*\|\s*$/.test(l) && (l.match(/\|/g)?.length ?? 0) >= 3 || /\|\s*:?-{3,}:?\s*\|/.test(l)
}

function hasHeading(text: string, names: string[]): boolean {
  const re = new RegExp(`^\\s*(?:${names.join('|')})\\s*:?\\s*$`, 'im')
  return re.test(text)
}

/** Deterministic parse and format checks, scored out of 10. */
export function parseHealth(text: string): ParseHealth {
  const issues: string[] = []
  const passed: string[] = []
  let score = 0
  const check = (ok: boolean, pts: number, pass: string, fail: string) => {
    if (ok) { score += pts; passed.push(pass) } else issues.push(fail)
  }

  const words = text.split(/\s+/).filter(Boolean).length
  const pages = Math.max(1, Math.ceil(words / WORDS_PER_PAGE))

  check(hasHeading(text, ['experience', 'work experience', 'professional experience', 'employment( history)?', 'work history']),
    1.5, 'Experience section found', 'No standard "Experience" heading found.')
  check(hasHeading(text, ['education', 'academic background', 'education (and|&) training']),
    1, 'Education section found', 'No standard "Education" heading found.')
  check(hasHeading(text, ['skills', 'technical skills', 'core skills', 'key skills', 'skills (and|&) tools']),
    1.5, 'Skills section found', 'No standard "Skills" heading found.')
  check(/[\w.+-]+@[\w-]+(\.[\w-]+)+/.test(text), 2, 'Email found', 'No email address found.')
  check(PHONE_RE.test(text), 1, 'Phone number found', 'No phone number found.')
  check(words >= 150 && pages <= 2, 1.5, `About ${pages} page${pages > 1 ? 's' : ''}`,
    words < 150 ? 'Resume looks very short (under 150 words).' : `Resume looks like ${pages} pages; keep it to 1-2.`)

  const lines = text.split('\n')
  const columnish = lines.filter(isTableLine).length
  check(columnish <= Math.max(2, lines.length * 0.05), 1.5, 'Single column, no tables detected',
    'Possible columns or tables detected; ATS parsers may scramble the order.')

  score = Math.round(score * 10) / 10
  return { score, max: 10, percent: Math.round(score * 10), issues, passed, pages, wordCount: words }
}
