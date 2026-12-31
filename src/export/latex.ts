import type { Resume } from '../ai/schemas'
import { linkText, resumeToBlocks, splitLeadIn, type Block } from './resumeDoc'

/**
 * Overleaf (pdfLaTeX) source for the tailored CV. It follows the user's own Overleaf template: the preamble and the
 * \cvsection / \role / \project macros are copied from it verbatim (charter via mathdesign, A4 with 1.45 cm side and
 * 1.2 cm top/bottom margins, grey section bars); only the body is generated. \projectnolink and \projectlink are
 * small additions for projects without a GitHub link.
 *
 * Every piece of resume text goes through texEscape() and every URL through texUrl(), so nothing in a resume can
 * become a LaTeX command.
 */

export const LATEX_PREAMBLE = String.raw`% Compile with pdfLaTeX (Overleaf default).
\documentclass[10pt,a4paper]{article}

\usepackage[T1]{fontenc}
\usepackage[utf8]{inputenc}
\usepackage[bitstream-charter]{mathdesign}
\usepackage[a4paper,left=1.45cm,right=1.45cm,top=1.2cm,bottom=1.2cm]{geometry}
\usepackage{microtype}
\usepackage{xcolor}
\usepackage{enumitem}
\usepackage[hidelinks]{hyperref}
\input{glyphtounicode}
\pdfgentounicode=1

\pagestyle{empty}
\setlength{\parindent}{0pt}
\setlength{\parskip}{0pt}
\definecolor{band}{gray}{0.92}
\setlist[itemize]{label=\textbullet,leftmargin=1em,labelsep=0.45em,itemsep=0pt,parsep=0pt,topsep=0pt,partopsep=0pt}

% Grey section bar
\newcommand{\cvsection}[1]{%
  \par\vspace{4pt}%
  {\setlength{\fboxsep}{2.5pt}\noindent\colorbox{band}{\makebox[\dimexpr\linewidth-2\fboxsep\relax][l]{\footnotesize\bfseries\MakeUppercase{#1}}}}%
  \par\vspace{2pt}}
\newcommand{\role}[4]{\textbf{#1}, #2\hfill\textit{#3 -- #4}\par}
\newcommand{\project}[3]{\textbf{#1} {\color{gray}$|$} {\footnotesize\itshape #2}\hfill\href{#3}{GitHub}\par}
\newcommand{\projectlink}[4]{\textbf{#1} {\color{gray}$|$} {\footnotesize\itshape #2}\hfill\href{#3}{#4}\par}
\newcommand{\projectnolink}[2]{\textbf{#1} {\color{gray}$|$} {\footnotesize\itshape #2}\par}
`

const CHAR_MAP: Record<string, string> = {
  '\\': '\\textbackslash{}', '&': '\\&', '%': '\\%', $: '\\$', '#': '\\#', _: '\\_', '{': '\\{', '}': '\\}',
  '~': '\\textasciitilde{}', '^': '\\textasciicircum{}', '<': '\\textless{}', '>': '\\textgreater{}', '|': '\\textbar{}',
  '\u2013': '--', '\u2014': '---', '\u2012': '--', '\u2015': '---', '\u2010': '-', '\u2011': '-', '\u2212': '-',
  '\u2018': '`', '\u2019': "'", '\u201a': ',', '\u201b': '`', '\u201c': '``', '\u201d': "''", '\u201e': ',,',
  '\u2032': "'", '\u2033': "''", '\u2026': '\\ldots{}', '\u2022': '\\textbullet{}', '\u00b7': '\\textperiodcentered{}',
  '\u25aa': '\\textbullet{}', '\u25cf': '\\textbullet{}', '\u2192': '$\\rightarrow$', '\u2190': '$\\leftarrow$',
  '\u2264': '$\\leq$', '\u2265': '$\\geq$', '\u2248': '$\\approx$', '\u00d7': '$\\times$', '\u00b1': '$\\pm$',
  '\u00b0': '\\textdegree{}', '\u20ac': '\\texteuro{}', '\u00a3': '\\pounds{}', '\u20b9': 'Rs.', '\u2122': '\\texttrademark{}',
  '\u00a9': '\\textcopyright{}', '\u00ae': '\\textregistered{}', '\u00a0': '~', '\u202f': '~', '\u2009': ' ', '\u2002': ' ',
  '\u2003': ' ', '\u200b': '', '\ufeff': '', '\u00ad': '', '\u2713': '', '\u2714': '', '\u2717': 'x', '\u2718': 'x',
  '\u00a7': '\\S{}', '\u00b6': '\\P{}', '\u00ab': '\\guillemotleft{}', '\u00bb': '\\guillemotright{}',
}

/** Escapes resume text for LaTeX body text. Latin-1 letters pass through (utf8 inputenc + T1); other symbols are mapped or dropped. */
export function texEscape(s: string): string {
  let out = ''
  const chars = [...s.replace(/\r\n?/g, '\n').replace(/[\t\n]+/g, ' ')]
  chars.forEach((ch, i) => {
    if (ch === '~' && /\d/.test(chars[i + 1] ?? '')) { out += '$\\sim$'; return } // "~133 hours"
    const mapped = CHAR_MAP[ch]
    if (mapped !== undefined) { out += mapped; return }
    const code = ch.codePointAt(0)!
    if ((code >= 0x20 && code <= 0x7e) || (code >= 0xc0 && code <= 0xff)) { out += ch; return }
    const base = ch.normalize('NFKD').replace(/[\u0300-\u036f]/g, '')
    if (base && [...base].every((c) => c.charCodeAt(0) >= 0x20 && c.charCodeAt(0) <= 0x7e)) out += [...base].map((c) => CHAR_MAP[c] ?? c).join('')
    // anything else (emoji, CJK, …) would stop pdfLaTeX, so it is left out
  })
  return out
}

/**
 * A URL ready for \href{…}: only http(s) and mailto; scheme added for bare "github.com/x". Characters that would end
 * the argument or start a command are percent-encoded, and % and # are escaped as hyperref needs inside macros.
 * Returns null for anything that is not a safe link.
 */
export function texUrl(raw: string): string | null {
  let u = raw.trim().replace(/\s+/g, '')
  if (!u) return null
  if (/^mailto:/i.test(u)) { /* ok */ } else if (/^https?:\/\//i.test(u)) { /* ok */ } else if (/^[a-z][a-z0-9+.-]*:/i.test(u) && !/^[^/]+\.[a-z]{2,}(:\d+)?(\/|$)/i.test(u)) return null
  else u = `https://${u.replace(/^\/+/, '')}`
  let out = ''
  for (const ch of u) {
    const code = ch.codePointAt(0)!
    if (ch === '%') out += '\\%'
    else if (ch === '#') out += '\\#'
    else if ('\\{}^`"<>|'.includes(ch) || code < 0x21 || code > 0x7e) out += [...new TextEncoder().encode(ch)].map((b) => `\\%${b.toString(16).toUpperCase().padStart(2, '0')}`).join('')
    else out += ch
  }
  return out
}

const bulletTex = (b: { text: string; label?: string }) => {
  if (b.label) return `  \\item \\textbf{${texEscape(b.label)}:} ${texEscape(b.text)}`
  const lead = splitLeadIn(b.text)
  return lead ? `  \\item \\textbf{${texEscape(lead[0])}:} ${texEscape(lead[1])}` : `  \\item ${texEscape(b.text)}`
}

const href = (url: string, text: string) => {
  const u = texUrl(url)
  return u ? `\\href{${u}}{${texEscape(text)}}` : texEscape(text)
}

/** Blocks (structured or from edited text) -> a complete .tex document. */
export function blocksToLatex(blocks: Block[]): string {
  const L: string[] = []
  let inList = false
  let inSmall = false
  const close = () => {
    if (inList) { L.push('\\end{itemize}'); inList = false }
    if (inSmall) { L.push('}'); inSmall = false }
  }
  for (const b of blocks) {
    if (b.kind !== 'bullet' && inList) { L.push('\\end{itemize}'); inList = false }
    if (b.kind !== 'skill' && inSmall) { L.push('}'); inSmall = false }
    switch (b.kind) {
      case 'header': {
        const email = b.email ? `\\hfill${href(`mailto:${b.email}`, b.email)}` : ''
        L.push(`{\\LARGE\\bfseries ${texEscape(b.name)}}${email}\\par`)
        if (b.headline || b.phone) L.push(`${b.headline ? `{\\small ${texEscape(b.headline)}}` : '\\mbox{}'}${b.phone ? `\\hfill{\\small ${texEscape(b.phone)}}` : ''}\\par`)
        if (b.links.length) L.push(`{\\small ${b.links.map((l) => href(l.url, linkText(l))).join(' $|$ ')}}\\par`)
        break
      }
      case 'title': L.push(`{\\LARGE\\bfseries ${texEscape(b.text)}}\\par`); break
      case 'subtitle': case 'contact': L.push(`{\\small ${texEscape(b.text)}}\\par`); break
      case 'heading': L.push('', `\\cvsection{${texEscape(b.text)}}`); break
      case 'entry':
        if (b.rest && b.right) {
          const [s, e] = b.right.split(/\s+[\u2013\u2014-]+\s+/)
          if (e !== undefined) { L.push(`\\role{${texEscape(b.left)}}{${texEscape(b.rest)}}{${texEscape(s)}}{${texEscape(e)}}`); break }
        }
        L.push(`\\textbf{${texEscape(b.left)}}${b.rest ? `, ${texEscape(b.rest)}` : ''}${b.right ? `\\hfill\\textit{${texEscape(b.right)}}` : ''}\\par`)
        break
      case 'project': {
        const u = b.url ? texUrl(b.url) : null
        const name = texEscape(b.name)
        const stack = texEscape(b.stack ?? '')
        if (!b.stack) L.push(`\\textbf{${name}}${u ? `\\hfill\\href{${u}}{${/github\.com/i.test(b.url!) ? 'GitHub' : 'Link'}}` : ''}\\par`)
        else if (u && /github\.com/i.test(b.url!)) L.push(`\\project{${name}}{${stack}}{${u}}`)
        else if (u) L.push(`\\projectlink{${name}}{${stack}}{${u}}{Link}`)
        else L.push(`\\projectnolink{${name}}{${stack}}`)
        break
      }
      case 'meta': L.push(`{\\small ${texEscape(b.text)}}\\par`); break
      case 'para': L.push(`${b.label ? `\\textbf{${texEscape(b.label)}:} ` : ''}${texEscape(b.text)}\\par`); break
      case 'skill':
        if (!inSmall) { L.push('{\\small'); inSmall = true }
        L.push(`${b.label ? `\\textbf{${texEscape(b.label)}:} ` : ''}${texEscape(b.text)}\\par`)
        break
      case 'certs':
        L.push(b.items.map((c, i) => (i === 0 ? `\\textbf{${texEscape(c)}}` : texEscape(c))).join('; ') + '\\par')
        break
      case 'bullet':
        if (!inList) { L.push('\\begin{itemize}'); inList = true }
        L.push(bulletTex(b))
        break
    }
  }
  close()
  return `${LATEX_PREAMBLE}\n\\begin{document}\n\n${L.join('\n').replace(/^\n+/, '')}\n\n\\end{document}\n`
}

export const resumeToLatex = (r: Resume): string => blocksToLatex(resumeToBlocks(r))
