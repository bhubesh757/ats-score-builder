import './polyfills'
import workerUrl from './pdfWorker.ts?worker&url'
import { assertExtractable, ParseError } from './errors'
import { normalizeText } from './text'

export interface PdfItem { str: string; hasEOL?: boolean; transform?: number[] }

/** Joins pdf.js text items into lines using hasEOL and y-position changes. */
export function itemsToText(items: PdfItem[]): string {
  let out = ''
  let lastY: number | undefined
  for (const it of items) {
    const y = it.transform?.[5]
    if (lastY !== undefined && y !== undefined && Math.abs(y - lastY) > 2 && !out.endsWith('\n')) out += '\n'
    out += it.str
    if (y !== undefined) lastY = y
    if (it.hasEOL && !out.endsWith('\n')) out += '\n'
  }
  return out
}

export async function parsePdf(file: Blob): Promise<string> {
  try {
    const pdfjs = await import('pdfjs-dist')
    pdfjs.GlobalWorkerOptions.workerSrc = workerUrl
    const data = new Uint8Array(await file.arrayBuffer())
    const doc = await pdfjs.getDocument({ data }).promise
    const pages: string[] = []
    for (let i = 1; i <= doc.numPages; i++) {
      const page = await doc.getPage(i)
      const content = await page.getTextContent()
      pages.push(itemsToText(content.items.filter((x) => 'str' in x) as PdfItem[]))
    }
    return assertExtractable(normalizeText(pages.join('\n\n')))
  } catch (e) {
    if (e instanceof ParseError) throw e
    throw new ParseError('failed', 'Could not read this PDF. It may be encrypted or damaged.')
  }
}
