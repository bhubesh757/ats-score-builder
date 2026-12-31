import { describe, expect, it } from 'vitest'
import type { Resume } from '../src/ai/schemas'
import { buildDocx, xmlEscape } from '../src/export/docx'
import { buildPdf, textWidth, toWinAnsi, wrapRuns } from '../src/export/pdf'
import { tailoredFiles } from '../src/export/rolePack'
import { blocksToMarkdown, resumeToBlocks, tailoredFileName, textToBlocks } from '../src/export/resumeDoc'
import { readZip } from '../src/export/zip'
import { resumeToText } from '../src/lib/resumeText'
import { NOW, strongResume } from './fixtures/resume'

/** Byte-for-byte (TextDecoder('latin1') is really windows-1252). */
const latin1 = (b: Uint8Array) => Array.from(b, (x) => String.fromCharCode(x)).join('')

const tricky: Resume = {
  ...structuredClone(strongResume),
  name: 'Zoë O’Brien & <Sons>',
  summary: 'Builds “fast” APIs — R&D for <scale> • 99% uptime…',
}

describe('resume blocks', () => {
  it('turns the structured resume into title, contact, headings, entries and bullets', () => {
    const b = resumeToBlocks(strongResume)
    expect(b[0]).toEqual({ kind: 'title', text: 'Priya Raman' })
    const headings = b.flatMap((x) => (x.kind === 'heading' ? [x.text] : []))
    expect(headings.slice(0, 3)).toEqual(['Summary', 'Skills', 'Experience'])
    expect(b).toContainEqual({ kind: 'entry', left: 'Senior Software Engineer, Northwind Logistics (Austin, TX)', right: 'Mar 2021 \u2013 Present' })
    expect(b).toContainEqual({ kind: 'bullet', text: 'Python, TypeScript, SQL', label: 'Languages' })
  })

  it('parses edited plain text: ALL CAPS or trailing-colon headings, bullets, "a | b | dates" entries', () => {
    const b = textToBlocks('Jane Doe\nData Engineer\njane@x.com | 555 0100\n\nSUMMARY\nI build pipelines.\nExperience:\nEngineer | Acme | 2020 - 2023\n- Shipped things\n• More things')
    expect(b.map((x) => x.kind)).toEqual(['title', 'subtitle', 'contact', 'heading', 'para', 'heading', 'entry', 'bullet', 'bullet'])
    expect(b[5]).toEqual({ kind: 'heading', text: 'Experience' })
    expect(b[6]).toEqual({ kind: 'entry', left: 'Engineer, Acme', right: '2020 - 2023' })
    expect(b[8]).toEqual({ kind: 'bullet', text: 'More things' })
  })

  it('names files <Name>_<Company or Role>_Tailored.<ext>', () => {
    expect(tailoredFileName('Priya Raman', 'Acme Corp.', 'docx')).toBe('Priya_Raman_Acme_Corp_Tailored.docx')
    expect(tailoredFileName('Zoë', '', 'pdf')).toBe('Zoe_Tailored.pdf')
    expect(tailoredFileName('', 'Backend Engineer', 'md')).toBe('Resume_Backend_Engineer_Tailored.md')
  })
})

describe('Markdown and TXT', () => {
  it('markdown has every section and bullets', () => {
    const md = blocksToMarkdown(resumeToBlocks(strongResume))
    expect(md.startsWith('# Priya Raman\n**Backend Software Engineer**')).toBe(true)
    for (const s of ['## Summary', '## Skills', '- **Languages:** Python, TypeScript, SQL', '## Experience', '### Senior Software Engineer, Northwind Logistics (Austin, TX)', '- Mentored 4 engineers through code reviews and design docs'])
      expect(md).toContain(s)
  })

  it('TXT is the structured text, or the user edits when given; markdown follows the edits', () => {
    expect(tailoredFiles(strongResume).txt).toBe(resumeToText(strongResume) + '\n')
    const f = tailoredFiles(strongResume, 'Priya Raman\n\nSKILLS\n- Go\r\n')
    expect(f.txt).toBe('Priya Raman\n\nSKILLS\n- Go\n')
    expect(f.md).toBe('# Priya Raman\n\n## Skills\n\n- Go\n')
    expect(tailoredFiles(strongResume, '   ').txt).toBe(resumeToText(strongResume) + '\n')
  })
})

describe('DOCX', () => {
  const parts = readZip(buildDocx(resumeToBlocks(tricky), NOW))
  const get = (n: string) => parts.find((p) => p.name === n)?.text ?? ''

  it('contains the required package parts with valid CRCs, content types first', () => {
    expect(parts[0].name).toBe('[Content_Types].xml')
    for (const n of ['[Content_Types].xml', '_rels/.rels', 'word/document.xml', 'word/styles.xml', 'word/numbering.xml', 'word/_rels/document.xml.rels'])
      expect(parts.map((p) => p.name)).toContain(n)
    expect(parts.every((p) => p.crcOk)).toBe(true)
    expect(get('_rels/.rels')).toContain('Target="word/document.xml"')
    expect(get('[Content_Types].xml')).toContain('wordprocessingml.document.main+xml')
  })

  it('escapes text and keeps headings, entries and bullet lists', () => {
    const doc = get('word/document.xml')
    expect(doc).toContain('Zoë O’Brien &amp; &lt;Sons&gt;')
    expect(doc).not.toContain('<Sons>')
    expect(doc).toContain('R&amp;D for &lt;scale&gt;')
    expect(doc).toContain('<w:pStyle w:val="Heading1"/>')
    expect(doc).toContain('<w:numId w:val="1"/>')
    expect(doc).toContain('Northwind Logistics')
    expect((doc.match(/<w:p>/g) ?? []).length).toBe(resumeToBlocks(tricky).length)
    // well-formed enough: every opened paragraph closes
    expect((doc.match(/<w:p>/g) ?? []).length).toBe((doc.match(/<\/w:p>/g) ?? []).length)
  })

  it('xmlEscape drops control characters XML forbids', () => {
    expect(xmlEscape('a\u0001b"\'')).toBe('ab&quot;&apos;')
  })
})

describe('PDF', () => {
  function checkStructure(bytes: Uint8Array) {
    const s = latin1(bytes)
    expect(s.startsWith('%PDF-')).toBe(true)
    expect(s.trimEnd().endsWith('%%EOF')).toBe(true)
    const startxref = Number(/startxref\n(\d+)\n%%EOF\s*$/.exec(s)![1])
    expect(s.slice(startxref, startxref + 4)).toBe('xref')
    expect(s).toContain('trailer')
    // every xref entry points at its "n 0 obj"
    const xref = s.slice(startxref)
    const count = Number(/^xref\n0 (\d+)/.exec(xref)![1])
    const entries = xref.split('\n').slice(3, 2 + count)
    entries.forEach((line, i) => {
      const off = Number(line.slice(0, 10))
      expect(s.slice(off, off + `${i + 1} 0 obj`.length)).toBe(`${i + 1} 0 obj`)
    })
    // stream lengths are byte-exact
    for (const m of s.matchAll(/<< \/Length (\d+) >>\nstream\n/g)) {
      const start = m.index! + m[0].length
      expect(s.slice(start + Number(m[1]), start + Number(m[1]) + 10)).toBe('\nendstream')
    }
    return s
  }

  it('is a valid PDF with real text, the name and Helvetica fonts', () => {
    const s = checkStructure(buildPdf(resumeToBlocks(strongResume)))
    expect(s).toContain('(Priya Raman)')
    expect(s).toContain('/BaseFont /Helvetica-Bold')
    expect(s).toContain('/WinAnsiEncoding')
    expect(s).toContain('/Count 1')
    expect(s).toContain('(EXPERIENCE)')
  })

  it('maps smart punctuation to WinAnsi, escapes parentheses, never emits bytes above 255', () => {
    const bytes = buildPdf(resumeToBlocks({ ...tricky, summary: 'Cut cost (by 20%) \u2192 \u201cfast\u201d \u2014 done \u{1F680}' }))
    const s = checkStructure(bytes)
    expect(s).toContain('\\(by 20%\\)')
    expect(s).toContain('\u0093fast\u0094')
    expect(s).toContain('->')
    expect(toWinAnsi('a\u2022b\u2011c\u00e9')).toBe('a\u0095b-c\u00e9')
  })

  it('paginates long resumes', () => {
    const long: Resume = { ...structuredClone(strongResume), experience: Array.from({ length: 12 }, (_, i) => ({ ...strongResume.experience[0], company: `Company ${i}`, bullets: Array.from({ length: 6 }, (_, j) => `Bullet ${j} of role ${i}: ${'delivered measurable results across teams '.repeat(3)}`) })) }
    const s = checkStructure(buildPdf(resumeToBlocks(long), { pageSize: 'letter' }))
    const pages = Number(/\/Count (\d+)/.exec(s)![1])
    expect(pages).toBeGreaterThan(1)
    expect((s.match(/\/Type \/Page /g) ?? []).length).toBe(pages)
    expect(s).toContain('/MediaBox [0 0 612 792]')
    expect(s).toContain('Company 11 \\(Austin, TX\\)')
  })

  it('wraps by measured width and splits words that cannot fit', () => {
    expect(textWidth('i', 10)).toBeCloseTo(2.22)
    expect(textWidth('W', 10, true)).toBeCloseTo(9.44)
    const lines = wrapRuns([{ text: 'one two three four five six seven', bold: false }], 10, 60)
    expect(lines.length).toBeGreaterThan(1)
    for (const l of lines) expect(textWidth(l.map((r) => r.text).join(''), 10)).toBeLessThanOrEqual(60)
    const url = wrapRuns([{ text: 'x'.repeat(200), bold: false }], 10, 100)
    expect(url.length).toBeGreaterThan(5)
    expect(url.map((l) => l[0].text).join('')).toBe('x'.repeat(200))
  })
})
