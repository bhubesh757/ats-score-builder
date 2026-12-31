import type { Block } from './resumeDoc'

/**
 * Small dependency-free PDF writer for single-column, ATS-friendly resumes: real text in the built-in
 * Helvetica / Helvetica-Bold fonts (WinAnsiEncoding), word wrap by measured width, automatic page breaks.
 */

export type PageSize = 'a4' | 'letter'
const SIZES: Record<PageSize, [number, number]> = { a4: [595.28, 841.89], letter: [612, 792] }

/* Helvetica AFM advance widths (1/1000 em) for ASCII 32..126. */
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
  '\u00a0': ' ', '\u2002': ' ', '\u2003': ' ', '\u2009': ' ', '\u200a': ' ', '\u202f': ' ', '\u200b': '', '\ufeff': '',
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

interface Run { text: string; bold: boolean }

/** Greedy word wrap over mixed bold/regular runs (text already WinAnsi). Long words are split. */
export function wrapRuns(runs: Run[], size: number, maxWidth: number): Run[][] {
  const words: { text: string; bold: boolean; space: boolean }[] = []
  for (const r of runs) {
    const parts = r.text.split(/( +)/)
    for (const p of parts) {
      if (!p) continue
      if (/^ +$/.test(p)) { if (words.length) words[words.length - 1].space = true; continue }
      words.push({ text: p, bold: r.bold, space: false })
    }
  }
  const lines: Run[][] = []
  let line: Run[] = []
  let width = 0
  const spaceW = (b: boolean) => textWidth(' ', size, b)
  const push = (text: string, bold: boolean) => {
    const last = line[line.length - 1]
    if (last && last.bold === bold) last.text += text
    else line.push({ text, bold })
  }
  let pendingSpace = false
  for (const w of words) {
    let ww = textWidth(w.text, size, w.bold)
    const sp = line.length && pendingSpace ? spaceW(w.bold) : 0
    if (line.length && width + sp + ww > maxWidth) { lines.push(line); line = []; width = 0 }
    else if (sp) { push(' ', w.bold); width += sp }
    let text = w.text
    while (ww > maxWidth && text.length > 1) {
      // split an over-long word (URLs) at the last character that fits
      let n = text.length - 1
      while (n > 1 && textWidth(text.slice(0, n), size, w.bold) + width > maxWidth) n--
      push(text.slice(0, n), w.bold)
      lines.push(line); line = []; width = 0
      text = text.slice(n)
      ww = textWidth(text, size, w.bold)
    }
    push(text, w.bold)
    width += ww
    pendingSpace = w.space
  }
  if (line.length) lines.push(line)
  return lines.length ? lines : [[{ text: '', bold: false }]]
}

const pdfString = (win: string) => `(${win.replace(/\\/g, '\\\\').replace(/\(/g, '\\(').replace(/\)/g, '\\)')})`
const num = (n: number) => (Math.round(n * 100) / 100).toString()

export interface PdfOptions { pageSize?: PageSize; title?: string }

/** Renders blocks to a PDF file. */
export function buildPdf(blocks: Block[], opts: PdfOptions = {}): Uint8Array {
  const [W, H] = SIZES[opts.pageSize ?? 'a4']
  const M = 50
  const textW = W - 2 * M
  const pages: string[][] = [[]]
  let y = H - M
  let ops = pages[0]

  const newPage = () => { ops = []; pages.push(ops); y = H - M }
  const ensure = (h: number) => { if (y - h < M) newPage() }
  const color = (g: [number, number, number]) => ops.push(`${g.map(num).join(' ')} rg`)
  const drawRuns = (runs: Run[], x: number, baseline: number, size: number) => {
    let cx = x
    for (const r of runs) {
      if (!r.text) continue
      ops.push(`BT /${r.bold ? 'F2' : 'F1'} ${num(size)} Tf ${num(cx)} ${num(baseline)} Td ${pdfString(r.text)} Tj ET`)
      cx += textWidth(r.text, size, r.bold)
    }
  }
  /** Wrapped paragraph; returns nothing, advances y, breaks pages per line. */
  const flow = (runs: Run[], size: number, leading: number, x: number, width: number, firstPrefix?: string) => {
    const lines = wrapRuns(runs, size, width)
    lines.forEach((line, i) => {
      ensure(leading)
      y -= leading
      if (i === 0 && firstPrefix) drawRuns([{ text: firstPrefix, bold: false }], x - 10, y, size)
      drawRuns(line, x, y, size)
    })
  }
  const ink: [number, number, number] = [0.12, 0.15, 0.13]
  const soft: [number, number, number] = [0.3, 0.35, 0.32]
  const accent: [number, number, number] = [0.18, 0.35, 0.26]

  blocks.forEach((b, idx) => {
    const R = (text: string, bold = false): Run => ({ text: toWinAnsi(text), bold })
    switch (b.kind) {
      case 'title': color(ink); flow([R(b.text, true)], 20, 24, M, textW); y -= 2; break
      case 'subtitle': color(soft); flow([R(b.text)], 11.5, 15, M, textW); break
      case 'contact': color(soft); flow([R(b.text)], 9.5, 13, M, textW); break
      case 'heading': {
        // keep a heading with at least its next two lines
        ensure(14 + 18 + 28)
        y -= 14
        color(accent)
        flow([R(b.text.toUpperCase(), true)], 11, 14, M, textW)
        y -= 3
        ops.push(`0.6 0.65 0.62 RG 0.6 w ${num(M)} ${num(y)} m ${num(W - M)} ${num(y)} l S`)
        y -= 3
        break
      }
      case 'entry': {
        const next = blocks[idx + 1]
        ensure(next?.kind === 'bullet' ? 30 : 16)
        y -= 4
        color(ink)
        const right = b.right ? toWinAnsi(b.right) : ''
        const rw = right ? textWidth(right, 10, false) : 0
        const left = wrapRuns([R(b.left, true)], 10.5, right ? textW - rw - 12 : textW)
        left.forEach((line, i) => {
          ensure(14)
          y -= 14
          drawRuns(line, M, y, 10.5)
          if (i === 0 && right) { color(soft); drawRuns([{ text: right, bold: false }], W - M - rw, y, 10); color(ink) }
        })
        break
      }
      case 'meta': color(soft); flow([R(b.text)], 9.5, 12.5, M, textW); break
      case 'para':
        color(ink)
        y -= 2
        flow(b.label ? [R(`${b.label}: `, true), R(b.text)] : [R(b.text)], 10, 13.5, M, textW)
        break
      case 'bullet':
        color(ink)
        y -= 1
        flow(b.label ? [R(`${b.label}: `, true), R(b.text)] : [R(b.text)], 10, 13.5, M + 12, textW - 12, '\u0095')
        break
    }
  })

  // ---- serialise: 1 catalog, 2 pages, 3 info, 4 Helvetica, 5 Helvetica-Bold, then page + content pairs ----
  const objs: string[] = []
  const pageIds = pages.map((_, i) => 6 + i * 2)
  objs[1] = '<< /Type /Catalog /Pages 2 0 R >>'
  objs[2] = `<< /Type /Pages /Kids [${pageIds.map((id) => `${id} 0 R`).join(' ')}] /Count ${pages.length} >>`
  objs[3] = `<< /Title ${pdfString(toWinAnsi(opts.title ?? 'Resume'))} /Producer (ats-score-builder) >>`
  objs[4] = '<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>'
  objs[5] = '<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>'
  pages.forEach((p, i) => {
    const content = p.join('\n')
    objs[pageIds[i]] = `<< /Type /Page /Parent 2 0 R /MediaBox [0 0 ${num(W)} ${num(H)}] /Resources << /Font << /F1 4 0 R /F2 5 0 R >> >> /Contents ${pageIds[i] + 1} 0 R >>`
    objs[pageIds[i] + 1] = `<< /Length ${content.length} >>\nstream\n${content}\nendstream`
  })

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
