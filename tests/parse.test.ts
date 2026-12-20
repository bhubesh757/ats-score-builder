import { describe, expect, it, vi } from 'vitest'
import { assertExtractable, MAX_FILE_BYTES, MIN_TEXT_CHARS, ParseError } from '../src/parse/errors'
import { normalizeText, parseTxt } from '../src/parse/text'
import { parseResumeFile } from '../src/parse'
import { itemsToText } from '../src/parse/pdf'
import { parseDocx } from '../src/parse/docx'
import { parsePdf } from '../src/parse/pdf'
import { STRONG_RESUME_TEXT } from './fixtures/resume'

// pdf.ts imports the worker entry with Vite's `?worker&url` suffix; Node cannot resolve that, so point it at the real file.
// (The toHex polyfill that pdf.ts installs from src/parse/polyfills.ts covers Node 24 here.)
vi.mock('../src/parse/pdfWorker.ts?worker&url', () => ({
  default: new URL('../node_modules/pdfjs-dist/build/pdf.worker.min.mjs', import.meta.url).href,
}))

const bytes = (s: string): ArrayBuffer => new TextEncoder().encode(s).buffer as ArrayBuffer

const txtFile = (text: string, name = 'resume.txt') => new File([text], name, { type: 'text/plain' })

/** Minimal one-page PDF whose content stream draws the given lines. Built in code: no binary fixtures. */
function makePdf(lines: string[]): ArrayBuffer {
  const esc = (s: string) => s.replace(/[\\()]/g, (c) => '\\' + c)
  const ops = lines.map((l, i) => `BT /F1 11 Tf 40 ${760 - i * 14} Td (${esc(l)}) Tj ET`).join('\n')
  const objs = [
    '<< /Type /Catalog /Pages 2 0 R >>',
    '<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
    '<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>',
    `<< /Length ${ops.length} >>\nstream\n${ops}\nendstream`,
    '<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>',
  ]
  let pdf = '%PDF-1.4\n'
  const offsets: number[] = []
  objs.forEach((o, i) => { offsets.push(pdf.length); pdf += `${i + 1} 0 obj\n${o}\nendobj\n` })
  const xref = pdf.length
  pdf += `xref\n0 ${objs.length + 1}\n0000000000 65535 f \n` + offsets.map((o) => String(o).padStart(10, '0') + ' 00000 n \n').join('')
  pdf += `trailer\n<< /Size ${objs.length + 1} /Root 1 0 R >>\nstartxref\n${xref}\n%%EOF\n`
  return bytes(pdf)
}

describe('normalizeText and parseTxt', () => {
  it('normalises CRLF, trailing spaces and runs of blank lines', () => {
    expect(normalizeText('Line one  \r\nLine two\r\n\r\n\r\n\r\nLine three  ')).toBe('Line one\nLine two\n\nLine three')
  })

  it('returns the resume text unchanged in content', async () => {
    const out = await parseTxt(txtFile(STRONG_RESUME_TEXT))
    expect(out).toContain('priya.raman@example.com')
    expect(out).toContain('Senior Software Engineer | Northwind Logistics')
  })

  it('rejects an empty file with the "no extractable text" error', async () => {
    const err = await parseTxt(txtFile('')).catch((e) => e)
    expect(err).toBeInstanceOf(ParseError)
    expect(err.kind).toBe('no_text')
    expect(err.message).toMatch(/No extractable text found/)
  })

  it('rejects whitespace-only text', async () => {
    const err = await parseTxt(txtFile(' \n\t \n   ')).catch((e) => e)
    expect(err.kind).toBe('no_text')
  })

  it('rejects near-empty text (a stray name only)', async () => {
    const err = await parseTxt(txtFile('Priya Raman\n')).catch((e) => e)
    expect(err.kind).toBe('no_text')
  })
})

describe('assertExtractable', () => {
  it('passes at exactly the minimum number of non-space characters', () => {
    const text = 'a'.repeat(MIN_TEXT_CHARS)
    expect(assertExtractable(text)).toBe(text)
  })

  it('fails one character below the minimum', () => {
    expect(() => assertExtractable('a'.repeat(MIN_TEXT_CHARS - 1))).toThrow(ParseError)
  })

  it('ignores whitespace when counting', () => {
    expect(() => assertExtractable(' '.repeat(500) + 'x')).toThrow(/No extractable text/)
  })
})

describe('parseResumeFile routing', () => {
  it('reads a .txt file', async () => {
    expect(await parseResumeFile(txtFile(STRONG_RESUME_TEXT))).toContain('Priya Raman')
  })

  it('rejects an unsupported extension', async () => {
    const err = await parseResumeFile(new File(['hello world, this is not a resume at all'], 'resume.png', { type: 'image/png' })).catch((e) => e)
    expect(err).toBeInstanceOf(ParseError)
    expect(err.kind).toBe('unsupported')
  })

  it('rejects a file over 10 MB before reading it', async () => {
    const big = new File([new Uint8Array(MAX_FILE_BYTES + 1)], 'resume.pdf', { type: 'application/pdf' })
    const err = await parseResumeFile(big).catch((e) => e)
    expect(err.kind).toBe('too_large')
  })

  it('reports a scanned-style empty .txt as no_text', async () => {
    const err = await parseResumeFile(txtFile('   \n  \n')).catch((e) => e)
    expect(err.kind).toBe('no_text')
  })
})

describe('itemsToText (PDF text item joining, pure)', () => {
  it('starts a new line when the y position changes and keeps same-line items together', () => {
    const out = itemsToText([
      { str: 'Priya', transform: [1, 0, 0, 1, 40, 700] },
      { str: ' Raman', transform: [1, 0, 0, 1, 90, 700], hasEOL: true },
      { str: 'Experience', transform: [1, 0, 0, 1, 40, 680] },
    ])
    expect(out).toBe('Priya Raman\nExperience')
  })
})

describe('PDF and DOCX (node)', () => {
  it('extracts text from a text-based PDF', async () => {
    const pdf = makePdf(['Priya Raman', 'Experience', 'Senior Software Engineer at Northwind Logistics', 'Skills: Python, AWS'])
    const text = await parsePdf(new Blob([pdf], { type: 'application/pdf' }))
    expect(text).toContain('Priya Raman')
    expect(text).toContain('Northwind Logistics')
  })

  it('reports an image-only (no text operators) PDF as no_text', async () => {
    const pdf = makePdf([])
    const err = await parsePdf(new Blob([pdf], { type: 'application/pdf' })).catch((e) => e)
    expect(err).toBeInstanceOf(ParseError)
    expect(err.kind).toBe('no_text')
  })

  it('reports a damaged PDF as failed rather than crashing', async () => {
    const err = await parsePdf(new Blob([bytes('this is not a pdf')])).catch((e) => e)
    expect(err).toBeInstanceOf(ParseError)
    expect(err.kind).toBe('failed')
  })

  it('reports a damaged DOCX as failed', async () => {
    const err = await parseDocx(new Blob([bytes('not a zip file')])).catch((e) => e)
    expect(err).toBeInstanceOf(ParseError)
    expect(err.kind).toBe('failed')
  })

  // Not covered: a real .docx is a zip archive. Generating one needs a zip writer that is not a
  // project dependency, so the success path of parseDocx is only verified manually in the browser.
})
