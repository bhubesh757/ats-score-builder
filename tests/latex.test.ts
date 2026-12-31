import { describe, expect, it } from 'vitest'
import type { Resume } from '../src/ai/schemas'
import { blocksToLatex, LATEX_PREAMBLE, resumeToLatex, texEscape, texUrl } from '../src/export/latex'
import { textToBlocks } from '../src/export/resumeDoc'
import { strongResume } from './fixtures/resume'

/** Unescaped { minus } must never go negative and must end at zero. */
function bracesBalanced(tex: string): boolean {
  const body = tex.split('\n').map((l) => l.replace(/(^|[^\\])%.*$/, '$1')).join('\n').replace(/\\[{}%\\]/g, '')
  let depth = 0
  for (const ch of body) {
    if (ch === '{') depth++
    if (ch === '}' && --depth < 0) return false
  }
  return depth === 0
}

describe('LaTeX escaping', () => {
  it('escapes every special character', () => {
    expect(texEscape('a & b % c $ d # e _ f { g } h ~ i ^ j \\ k < l > m | n')).toBe(
      'a \\& b \\% c \\$ d \\# e \\_ f \\{ g \\} h \\textasciitilde{} i \\textasciicircum{} j \\textbackslash{} k \\textless{} l \\textgreater{} m \\textbar{} n')
  })

  it('turns a hostile string into literal text, not a command', () => {
    const out = texEscape('\\input{/etc/passwd} \\write18{rm -rf /} $\\x$ ^^5c')
    expect(out).toBe('\\textbackslash{}input\\{/etc/passwd\\} \\textbackslash{}write18\\{rm -rf /\\} \\$\\textbackslash{}x\\$ \\textasciicircum{}\\textasciicircum{}5c')
    expect(out).not.toMatch(/(^|[^{])\\input/)
    expect(bracesBalanced(out)).toBe(true)
  })

  it('maps common Unicode to LaTeX-safe forms', () => {
    expect(texEscape('2019\u20132022 \u2014 \u2018a\u2019 \u201cb\u201d\u2026 \u2022 ~133 hours, Zo\u00eb \u{1F680}')).toBe(
      "2019--2022 --- `a' ``b''\\ldots{} \\textbullet{} $\\sim$133 hours, Zo\u00eb ")
  })

  it('makes URLs safe for \\href', () => {
    expect(texUrl('github.com/x/y')).toBe('https://github.com/x/y')
    expect(texUrl('https://a.io/p?q=1%20#top')).toBe('https://a.io/p?q=1\\%20\\#top')
    expect(texUrl('https://a.io/}\\input{x}')).toBe('https://a.io/\\%7D\\%5Cinput\\%7Bx\\%7D')
    expect(texUrl('javascript:alert(1)')).toBeNull()
    expect(texUrl('mailto:a_b@x.io')).toBe('mailto:a_b@x.io')
  })
})

describe('LaTeX document', () => {
  const tex = resumeToLatex(strongResume)

  it('has the template preamble, every macro and a balanced body', () => {
    expect(tex.startsWith(LATEX_PREAMBLE)).toBe(true)
    for (const s of ['\\documentclass[10pt,a4paper]{article}', '\\usepackage[bitstream-charter]{mathdesign}', 'left=1.45cm,right=1.45cm,top=1.2cm,bottom=1.2cm',
      '\\usepackage[hidelinks]{hyperref}', '\\input{glyphtounicode}', '\\definecolor{band}{gray}{0.92}',
      '\\newcommand{\\cvsection}[1]', '\\newcommand{\\role}[4]', '\\newcommand{\\project}[3]', '\\newcommand{\\projectnolink}[2]', '\\newcommand{\\projectlink}[4]'])
      expect(tex).toContain(s)
    expect(tex.indexOf('\\begin{document}')).toBeGreaterThan(tex.indexOf('\\newcommand{\\project}'))
    expect(tex.trimEnd().endsWith('\\end{document}')).toBe(true)
    expect(bracesBalanced(tex)).toBe(true)
    expect((tex.match(/\\begin\{itemize\}/g) ?? []).length).toBe((tex.match(/\\end\{itemize\}/g) ?? []).length)
  })

  it('lays out the header, sections, roles and education like the template', () => {
    expect(tex).toContain('{\\LARGE\\bfseries Priya Raman}\\hfill\\href{mailto:priya.raman@example.com}{priya.raman@example.com}\\par')
    expect(tex).toContain('{\\small Backend Software Engineer}\\hfill{\\small +1 (415) 555-0142}\\par')
    expect(tex).toContain('{\\small \\href{https://github.com/priyaraman}{GitHub}}\\par')
    const order = ['Summary', 'Technical Skills', 'Experience', 'Projects', 'Education', 'Certifications'].map((h) => tex.indexOf(`\\cvsection{${h}}`))
    expect(order.every((n) => n > 0)).toBe(true)
    expect([...order].sort((a, b) => a - b)).toEqual(order)
    expect(tex).toContain('{\\small\n\\textbf{Languages:} Python, TypeScript, SQL\\par')
    expect(tex).toContain('\\role{Senior Software Engineer}{Northwind Logistics, Austin, TX}{Mar 2021}{Present}\n\\begin{itemize}\n  \\item Led migration')
    expect(tex).toMatch(/\\role\{B\.Tech Computer Science\}\{Anna University \(CGPA 8\.4\)\}\{2014\}\{2018\}/)
  })

  it('renders projects with and without a url, and bold bullet lead-ins', () => {
    const r: Resume = {
      ...structuredClone(strongResume),
      projects: [
        { name: 'Log parser', stack: ['Go', 'Kafka'], url: 'https://github.com/x/log', bullets: ['Stream audit: parsed 1M lines/s'] },
        { name: 'Notes_app', stack: ['React'], url: undefined, bullets: [] },
        { name: 'Site', stack: ['Astro'], url: 'example.dev', bullets: [] },
      ],
    }
    const t = resumeToLatex(r)
    expect(t).toContain('\\project{Log parser}{Go, Kafka}{https://github.com/x/log}')
    expect(t).toContain('\\item \\textbf{Stream audit:} parsed 1M lines/s')
    expect(t).toContain('\\projectnolink{Notes\\_app}{React}')
    expect(t).toContain('\\projectlink{Site}{Astro}{https://example.dev}{Link}')
    expect(bracesBalanced(t)).toBe(true)
  })

  it('omits empty sections and never writes an empty list', () => {
    const r: Resume = { ...structuredClone(strongResume), summary: '', skills: [], projects: [], certifications: [], links: [], experience: [{ ...strongResume.experience[0], bullets: [] }] }
    const t = resumeToLatex(r)
    for (const h of ['Summary', 'Technical Skills', 'Projects', 'Certifications']) expect(t).not.toContain(`\\cvsection{${h}}`)
    expect(t).toContain('\\cvsection{Experience}')
    expect(t).not.toContain('\\begin{itemize}')
    expect(bracesBalanced(t)).toBe(true)
  })

  it('escapes hostile resume content everywhere', () => {
    const evil = '\\input{/etc/passwd}'
    const r: Resume = { ...structuredClone(strongResume), name: evil, summary: `${evil} 100% & #1`, links: [{ label: evil, url: 'https://x.io/#a%b' }], experience: [{ ...strongResume.experience[0], title: evil, bullets: [evil] }] }
    const t = resumeToLatex(r)
    expect(t.slice(t.indexOf('\\begin{document}'))).not.toMatch(/(^|[^{])\\input\{/m)
    expect(t).toContain('\\href{https://x.io/\\#a\\%b}')
    expect(t).toContain('100\\% \\& \\#1')
    expect(bracesBalanced(t)).toBe(true)
  })

  it('builds from edited plain text too', () => {
    const t = blocksToLatex(textToBlocks('Jane Doe\njane@x.io\n\nEXPERIENCE\nEngineer | Acme | 2020 - 2023\n- Did 50% more'))
    expect(t).toContain('{\\LARGE\\bfseries Jane Doe}\\par')
    expect(t).toContain('\\cvsection{EXPERIENCE}')
    expect(t).toContain('\\role{Engineer}{Acme}{2020}{2023}')
    expect(t).toContain('\\item Did 50\\% more')
    expect(bracesBalanced(t)).toBe(true)
  })
})
