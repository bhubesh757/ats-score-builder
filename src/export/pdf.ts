import { linkText, splitLeadIn, type Block } from './resumeDoc'

/**
 * Small dependency-free PDF writer for single-column, ATS-friendly CVs: real text in the built-in Helvetica,
 * Helvetica-Bold and Helvetica-Oblique fonts (WinAnsiEncoding), word wrap by measured width, automatic page breaks
 * and clickable links. The layout follows the user's Overleaf template: name and email on one line, grey section
 * bars, bold role titles with italic dates on the right, bold bullet lead-ins. A4, 1.45 cm sides, 1.2 cm top/bottom.
 */

export type PageSize = 'a4' | 'letter'
const SIZES: Record<PageSize, [number, number]> = { a4: [595.28, 841.89], letter: [612, 792] }
const CM = 72 / 2.54

/* Helvetica AFM advance widths (1/1000 em) for ASCII 32..126. Helvetica-Oblique has the same widths. */
const REG = [
  278, 278, 355, 556, 556, 889, 667, 191, 333, 333, 389, 584, 278, 333, 278, 278,
  556, 556, 556, 556, 556, 556, 556, 556, 556, 556, 278, 278, 584, 584, 584, 556,
  1015, 667, 667, 722, 722, 667, 611, 778, 722, 278, 500, 667, 556, 833, 722, 778,
  667, 778, 722, 667, 611, 722, 667, 944, 667, 667, 611, 278, 278, 278, 469, 556,
  333, 556, 556, 500, 556, 556, 278, 556, 556, 222, 222, 500, 222, 833, 556, 556,
  556, 556, 333, 500, 278, 556, 500, 722, 500, 500, 500, 334, 260, 334, 584,
]
const BOLD = [
  278, 333, 474, 556, 556, 889, 722, 238, 333, 333, 389, 584, 278, 333, 278, 278,
  556, 556, 556, 556, 556, 556, 556, 556, 556, 556, 333, 333, 584, 584, 584, 611,
  975, 722, 722, 722, 722, 667, 611, 778, 722, 278, 556, 722, 611, 833, 722, 778,
  667, 778, 722, 667, 611, 722, 667, 944, 667, 667, 611, 333, 278, 333, 584, 556,
  333, 556, 611, 556, 611, 556, 333, 611, 611, 278, 278, 556, 278, 889, 611, 611,
  611, 611, 389, 556, 333, 611, 556, 778, 556, 556, 500, 389, 280, 389, 584,
]
/* WinAnsi 0x80..0x9F extras we emit: bullet, en/em dash, quotes, ellipsis, euro, trademark. */
const EXTRA: Record<number, [number, number]> = {
  0x95: [350, 350], 0x96: [556, 556], 0x97: [1000, 1000], 0x91: [222, 278], 0x92: [222, 278],
  0x93: [333, 500], 0x94: [333, 500], 0x85: [1000, 1000], 0x80: [556, 556], 0x99: [1000, 1000],
}

/** Unicode -> WinAnsi code points. */
const WIN: Record<string, number> = {
  '\u2022': 0x95, '\u2013': 0x96, '\u2014': 0x97, '\u2018': 0x91, '\u2019': 0x92, '\u201c': 0x93, '\u201d': 0x94,
  '\u2026': 0x85, '\u20ac': 0x80, '\u2122': 0x99,
}
/** Characters WinAnsi lacks, replaced with safe equivalents. */
const SUBST: Record<string, string> = {
  '\u2010': '-', '\u2011': '-', '\u2012': '-', '\u2015': '-', '\u2212': '-', '\u00ad': '',
  '\u201a': ',', '\u201b': "'", '\u201e': '"', '\u2032': "'", '\u2033': '"',
  '\u25aa': '\u2022', '\u25cf': '\u2022', '\u2023': '\u2022', '\u2043': '-',
  '\u2192': '->', '\u2190': '<-', '\u2264': '<=', '\u2265': '>=', '\u2248': '~', '\u2713': 'v', '\u2714': 'v', '\u2715': 'x', '\u2717': 'x', '\u2718': 'x',
  '\u20b9': 'Rs.', '\u00a0': ' ', '\u2002': ' ', '\u2003': ' ', '\u2009': ' ', '\u200a': ' ', '\u202f': ' ', '\u200b': '', '\ufeff': '',
}

/** Maps text to a string of WinAnsi byte values (each char code 0..255). */
export function toWinAnsi(s: string): string {
  let out = ''
  for (const ch0 of s.replace(/[\r\n\t]+/g, ' ')) {
    const ch = SUBST[ch0] ?? ch0
    for (const ch2 of ch) {
      const code = ch2.codePointAt(0)!
      if (WIN[ch2] !== undefined) out += String.fromCharCode(WIN[ch2])
      else if ((code >= 32 && code <= 126) || (code >= 0xa0 && code <= 0xff)) out += ch2
      else {
        const base = ch2.normalize('NFKD').replace(/[\u0300-\u036f]/g, '')
        out += base && [...base].every((c) => c.charCodeAt(0) >= 32 && c.charCodeAt(0) <= 126) ? base : '?'
      }
    }
  }
  return out
}

function charWidth(code: number, bold: boolean): number {
  if (code >= 32 && code <= 126) return (bold ? BOLD : REG)[code - 32]
  const e = EXTRA[code]
  if (e) return bold ? e[1] : e[0]
  return bold ? 611 : 556 // Latin-1 letters: close enough for wrapping
}

/** Width in points of WinAnsi text at a font size. */
export function textWidth(win: string, size: number, bold = false): number {
  let w = 0
  for (let i = 0; i < win.length; i++) w += charWidth(win.charCodeAt(i), bold)
  return (w * size) / 1000
}

/** A piece of WinAnsi text in one style. `size` overrides the line's size; `link` makes it clickable. */
export interface Run { text: string; bold?: boolean; italic?: boolean; size?: number; gray?: boolean; link?: string }

const sameStyle = (a: Run, b: Run) => !!a.bold === !!b.bold && !!a.italic === !!b.italic && a.size === b.size && !!a.gray === !!b.gray && a.link === b.link
const runWidth = (r: Run, size: number) => textWidth(r.text, r.size ?? size, !!r.bold)

/**
 * Greedy word wrap over styled runs (text already WinAnsi). Long words are split.
 * `firstWidth` (default maxWidth) is the room on the first line, e.g. when dates sit on its right.
 */
export function wrapRuns(runs: Run[], size: number, maxWidth: number, firstWidth = maxWidth): Run[][] {
  const words: (Run & { space: boolean })[] = []
  for (const r of runs) {
    for (const p of r.text.split(/( +)/)) {
      if (!p) continue
      if (/^ +$/.test(p)) { if (words.length) words[words.length - 1].space = true; continue }
      words.push({ ...r, text: p, space: false })
    }
  }
  const lines: Run[][] = []
  let line: Run[] = []
  let width = 0
  const room = () => (lines.length ? maxWidth : firstWidth)
  const push = (w: Run, text: string) => {
    const last = line[line.length - 1]
    if (last && sameStyle(last, w)) last.text += text
    else line.push({ ...w, text })
  }
  const breakLine = () => { lines.push(line); line = []; width = 0 }
  let pendingSpace = false
  for (const w0 of words) {
    const { space, ...w } = w0
    let ww = runWidth(w, size)
    const sp = line.length && pendingSpace ? textWidth(' ', w.size ?? size, !!w.bold) : 0
    if (line.length && width + sp + ww > room()) breakLine()
    else if (sp) { push(w, ' '); width += sp }
    let text = w.text
    while (ww > room() && text.length > 1) {
      // split an over-long word (URLs) at the last character that fits
      let n = text.length - 1
      while (n > 1 && textWidth(text.slice(0, n), w.size ?? size, !!w.bold) + width > room()) n--
      push(w, text.slice(0, n))
      breakLine()
      text = text.slice(n)
      ww = textWidth(text, w.size ?? size, !!w.bold)
    }
    push(w, text)
    width += ww
    pendingSpace = space
  }
  if (line.length) lines.push(line)
  return lines.length ? lines : [[{ text: '' }]]
}

const pdfString = (win: string) => `(${win.replace(/\\/g, '\\\\').replace(/\(/g, '\\(').replace(/\)/g, '\\)')})`
const num = (n: number) => (Math.round(n * 100) / 100).toString()

/** Only http(s) and mailto links become clickable; bare "github.com/x" gets https://. ASCII only. */
function safeUri(raw: string): string | null {
  let u = raw.trim().replace(/\s+/g, '')
  if (!u) return null
  if (!/^(https?:\/\/|mailto:)/i.test(u)) {
    if (/^[a-z][a-z0-9+.-]*:/i.test(u) && !/^[^/]+\.[a-z]{2,}(:\d+)?(\/|$)/i.test(u)) return null
    u = `https://${u.replace(/^\/+/, '')}`
  }
  try { return encodeURI(decodeURI(u)) } catch { return encodeURI(u) }
}

export interface PdfOptions { pageSize?: PageSize; title?: string }

const INK = '0.1 0.1 0.1'
const GRAY = '0.45 0.45 0.45'

/** Renders blocks to a PDF file. */
export function buildPdf(blocks: Block[], opts: PdfOptions = {}): Uint8Array {
  const [W, H] = SIZES[opts.pageSize ?? 'a4']
  const MX = 1.45 * CM
  const MY = 1.2 * CM
  const textW = W - 2 * MX
  type Page = { ops: string[]; links: { rect: number[]; uri: string }[] }
  const pages: Page[] = [{ ops: [], links: [] }]
  let page = pages[0]
  let y = H - MY

  const newPage = () => { page = { ops: [], links: [] }; pages.push(page); y = H - MY }
  const ensure = (h: number) => { if (y - h < MY) newPage() }
  const R = (text: string, style: Omit<Run, 'text'> = {}): Run => ({ ...style, text: toWinAnsi(text) })

  const drawRuns = (runs: Run[], x: number, baseline: number, size: number) => {
    let cx = x
    for (const r of runs) {
      if (!r.text) continue
      const s = r.size ?? size
      const font = r.bold ? 'F2' : r.italic ? 'F3' : 'F1'
      page.ops.push(`BT ${r.gray ? GRAY : INK} rg /${font} ${num(s)} Tf ${num(cx)} ${num(baseline)} Td ${pdfString(r.text)} Tj ET`)
      const w = runWidth(r, size)
      const uri = r.link ? safeUri(r.link) : null
      if (uri) page.links.push({ rect: [cx, baseline - s * 0.22, cx + w, baseline + s * 0.78], uri })
      cx += w
    }
  }
  const widthOf = (runs: Run[], size: number) => runs.reduce((a, r) => a + runWidth(r, size), 0)

  /** Wrapped left runs, optional right-aligned runs on the first line; advances y and breaks pages per line. */
  const flow = (left: Run[], size: number, leading: number, opt: { x?: number; width?: number; right?: Run[]; prefix?: Run } = {}) => {
    const x = opt.x ?? MX
    const width = opt.width ?? textW
    const rw = opt.right?.length ? widthOf(opt.right, size) : 0
    const lines = wrapRuns(left, size, width, rw ? width - rw - 8 : width)
    lines.forEach((ln, i) => {
      ensure(leading)
      y -= leading
      if (i === 0 && opt.prefix) drawRuns([opt.prefix], MX + 1.5, y, size)
      drawRuns(ln, x, y, size)
      if (i === 0 && opt.right && rw) drawRuns(opt.right, MX + textW - rw, y, size)
    })
  }
  const leadRuns = (text: string, label?: string): Run[] => {
    if (label) return [R(`${label}: `, { bold: true }), R(text)]
    const lead = splitLeadIn(text)
    return lead ? [R(`${lead[0]}: `, { bold: true }), R(lead[1])] : [R(text)]
  }

  blocks.forEach((b, idx) => {
    const next = blocks[idx + 1]
    switch (b.kind) {
      case 'header': {
        flow([R(b.name, { bold: true })], 17, 19, { right: b.email ? [R(b.email, { size: 10, link: `mailto:${b.email}` })] : undefined })
        if (b.headline || b.phone) flow(b.headline ? [R(b.headline)] : [], 9, 12, { right: b.phone ? [R(b.phone)] : undefined })
        if (b.links.length) {
          const runs: Run[] = []
          b.links.forEach((l, i) => {
            if (i) runs.push(R(' | ', { gray: true }))
            runs.push(R(linkText(l), { link: l.url }))
          })
          flow(runs, 9, 12)
        }
        break
      }
      case 'title': flow([R(b.text, { bold: true })], 17, 19); break
      case 'subtitle': case 'contact': flow([R(b.text)], 9, 12); break
      case 'heading': {
        // grey bar; keep it with at least two following lines
        const barH = 13
        ensure(6 + barH + 2 + 26)
        y -= 6
        page.ops.push(`0.92 g ${num(MX)} ${num(y - barH)} ${num(textW)} ${num(barH)} re f`)
        drawRuns([R(b.text.toUpperCase(), { bold: true })], MX + 2.5, y - barH + 3.6, 8)
        y -= barH + 2
        break
      }
      case 'entry':
        ensure(next?.kind === 'bullet' ? 26 : 13)
        y -= 1
        flow([R(b.left, { bold: true }), ...(b.rest ? [R(`, ${b.rest}`)] : [])], 10, 12.5, { right: b.right ? [R(b.right, { italic: true })] : undefined })
        break
      case 'project': {
        ensure(next?.kind === 'bullet' ? 26 : 13)
        y -= 1
        const left = [R(b.name, { bold: true }), ...(b.stack ? [R(' | ', { gray: true }), R(b.stack, { italic: true, size: 8 })] : [])]
        const right = b.url ? [R(linkText({ label: '', url: b.url }), { size: 8.5, link: b.url })] : undefined
        flow(left, 10, 12.5, { right })
        break
      }
      case 'meta': flow([R(b.text, { gray: true })], 8.5, 11); break
      case 'para': flow(leadRuns(b.text, b.label), 10, 12.5); break
      case 'skill': flow(b.label ? [R(`${b.label}: `, { bold: true }), R(b.text)] : [R(b.text)], 9, 11.5); break
      case 'certs': flow(b.items.flatMap((c, i) => (i === 0 ? [R(c, { bold: true })] : [R(`; ${c}`)])), 10, 12.5); break
      case 'bullet': flow(leadRuns(b.text, b.label), 10, 12.5, { x: MX + 10, width: textW - 10, prefix: { text: '\u0095' } }); break
    }
  })

  // ---- serialise: 1 catalog, 2 pages, 3 info, 4-6 fonts, then per page: page, content, link annotations ----
  const objs: string[] = ['']
  const add = (body: string) => objs.push(body) - 1
  add('<< /Type /Catalog /Pages 2 0 R >>')
  add('') // pages, filled below
  add(`<< /Title ${pdfString(toWinAnsi(opts.title ?? 'Resume'))} /Producer (ats-score-builder) >>`)
  for (const font of ['Helvetica', 'Helvetica-Bold', 'Helvetica-Oblique']) add(`<< /Type /Font /Subtype /Type1 /BaseFont /${font} /Encoding /WinAnsiEncoding >>`)
  const pageIds: number[] = []
  for (const p of pages) {
    const content = p.ops.join('\n')
    const pageId = add('')
    const contentId = add(`<< /Length ${content.length} >>\nstream\n${content}\nendstream`)
    const annots = p.links.map((l) => add(`<< /Type /Annot /Subtype /Link /Rect [${l.rect.map(num).join(' ')}] /Border [0 0 0] /A << /S /URI /URI ${pdfString(l.uri)} >> >>`))
    objs[pageId] = `<< /Type /Page /Parent 2 0 R /MediaBox [0 0 ${num(W)} ${num(H)}] /Resources << /Font << /F1 4 0 R /F2 5 0 R /F3 6 0 R >> >> /Contents ${contentId} 0 R${annots.length ? ` /Annots [${annots.map((a) => `${a} 0 R`).join(' ')}]` : ''} >>`
    pageIds.push(pageId)
  }
  objs[2] = `<< /Type /Pages /Kids [${pageIds.map((id) => `${id} 0 R`).join(' ')}] /Count ${pages.length} >>`

  let out = '%PDF-1.4\n%\u00e2\u00e3\u00cf\u00d3\n'
  const offsets: number[] = []
  for (let id = 1; id < objs.length; id++) {
    offsets[id] = out.length
    out += `${id} 0 obj\n${objs[id]}\nendobj\n`
  }
  const xref = out.length
  out += `xref\n0 ${objs.length}\n0000000000 65535 f \n`
  for (let id = 1; id < objs.length; id++) out += `${String(offsets[id]).padStart(10, '0')} 00000 n \n`
  out += `trailer\n<< /Size ${objs.length} /Root 1 0 R /Info 3 0 R >>\nstartxref\n${xref}\n%%EOF\n`

  // every char is 0..255 (WinAnsi), so string offsets equal byte offsets
  const bytes = new Uint8Array(out.length)
  for (let i = 0; i < out.length; i++) bytes[i] = out.charCodeAt(i) & 0xff
  return bytes
}
