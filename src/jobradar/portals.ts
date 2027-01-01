// Search links into job portals, built from a role, a place and years of experience.
// These only open the portal's own search page: nothing is scraped. Portals without a public API
// (LinkedIn, Naukri, Indeed, Foundit) reach the radar itself through the Google Jobs source or alert emails.

export interface PortalQuery { role: string; location: string; years: number | null; days: number }
export interface PortalLink { portal: string; url: string }

const enc = encodeURIComponent
// Naukri spells out the symbols in its paths: c++ -> c-plus-plus, c# -> c-sharp, .net -> dot-net.
const slug = (s: string) => s.toLowerCase().replace(/\+/g, ' plus ').replace(/#/g, ' sharp ').replace(/\.net\b/g, ' dot net ')
  .replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '')
const isRemote = (loc: string) => /^remote$/i.test(loc.trim())

// LinkedIn's experience levels: 1 internship, 2 entry, 3 associate, 4 mid-senior, 5 director.
export function linkedinLevels(years: number | null): string {
  if (years == null) return ''
  if (years < 1) return '1,2'
  if (years < 3) return '2,3'
  if (years < 7) return '3,4'
  return '4,5'
}

export function portalLinks({ role, location, years, days }: PortalQuery): PortalLink[] {
  const q = role.trim()
  if (!q) return []
  const loc = location.trim()
  const remote = isRemote(loc)
  const y = years == null || !Number.isFinite(years) ? null : Math.max(0, Math.round(years))
  const age = Number.isFinite(days) && days >= 1 ? Math.round(days) : null
  const params = (o: Record<string, string | number | null | undefined>) =>
    Object.entries(o).filter(([, v]) => v !== '' && v != null).map(([k, v]) => `${k}=${enc(String(v))}`).join('&')

  const naukriPath = `${slug(q) ? `${slug(q)}-` : ''}jobs${slug(loc) && !remote ? `-in-${slug(loc)}` : ''}`
  return [
    { portal: 'LinkedIn', url: `https://www.linkedin.com/jobs/search/?${params({
      keywords: q, location: remote ? '' : loc, f_WT: remote ? 2 : '', f_E: linkedinLevels(y), f_TPR: age == null ? '' : `r${age * 86400}` })}` },
    { portal: 'Naukri', url: `https://www.naukri.com/${naukriPath}?${params({
      k: q, l: remote ? '' : loc, experience: y, wfhType: remote ? 2 : '', jobAge: age })}` },
    { portal: 'Indeed', url: `https://in.indeed.com/jobs?${params({ q, l: loc, fromage: age })}` },
    { portal: 'Foundit', url: `https://www.foundit.in/srp/results?${params({
      query: q, locations: remote ? '' : loc, experienceRanges: y == null ? '' : `${y}~${y}` })}` },
    { portal: 'Glassdoor', url: `https://www.glassdoor.co.in/Job/jobs.htm?${params({ 'sc.keyword': q, locKeyword: loc, fromAge: age })}` },
    { portal: 'Google Jobs', url: `https://www.google.com/search?${params({ q: `${q} jobs${loc ? ` ${remote ? 'remote' : `in ${loc}`}` : ''}`, ibp: 'htl;jobs' })}` },
    { portal: 'Wellfound', url: `https://wellfound.com/jobs?${params({ query: q })}` },
    { portal: 'Instahyre', url: `https://www.instahyre.com/search-jobs/?${params({ q, l: remote ? 'Work From Home' : loc })}` },
    { portal: 'Cutshort', url: `https://cutshort.io/jobs/${slug(q) || 'software'}-jobs` },
  ]
}

const PORTAL_NAMES: Record<string, string> = {
  linkedin: 'LinkedIn', naukri: 'Naukri', indeed: 'Indeed', glassdoor: 'Glassdoor', foundit: 'Foundit',
  monster: 'Monster', linkedin_alert: 'LinkedIn alert', naukri_alert: 'Naukri alert',
  indeed_alert: 'Indeed alert', foundit_alert: 'Foundit alert',
  instahyre: 'Instahyre', wellfound: 'Wellfound', cutshort: 'Cutshort', jsearch: 'Google Jobs',
  ziprecruiter: 'ZipRecruiter', remoteok: 'Remote OK', workatastartup: 'YC Jobs',
  remotive: 'Remotive', arbeitnow: 'Arbeitnow', himalayas: 'Himalayas', smartrecruiters: 'SmartRecruiters',
}

/** A readable label for a job's source: 'naukri' -> 'Naukri', 'greenhouse' -> 'Greenhouse'. */
export function sourceLabel(source: string): string {
  const s = source.toLowerCase()
  if (s.startsWith('sample:')) return `Sample (${sourceLabel(s.slice(7))})`
  return PORTAL_NAMES[s] ?? (s ? s[0].toUpperCase() + s.slice(1) : s)
}

/** Only http(s) links are shown as clickable apply links. */
export function safeUrl(url: string): string | null {
  try {
    const u = new URL(url)
    return u.protocol === 'https:' || u.protocol === 'http:' ? u.toString() : null
  } catch { return null }
}
