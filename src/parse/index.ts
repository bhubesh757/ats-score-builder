import { MAX_FILE_BYTES, ParseError } from './errors'
import { parseDocx } from './docx'
import { parsePdf } from './pdf'
import { parseTxt } from './text'

export { ParseError } from './errors'
export { parseHealth } from './parseHealth'

export async function parseResumeFile(file: File): Promise<string> {
  if (file.size > MAX_FILE_BYTES) throw new ParseError('too_large', 'That file is over 10 MB.')
  const name = file.name.toLowerCase()
  if (name.endsWith('.pdf') || file.type === 'application/pdf') return parsePdf(file)
  if (name.endsWith('.docx')) return parseDocx(file)
  if (name.endsWith('.txt') || file.type === 'text/plain') return parseTxt(file)
  throw new ParseError('unsupported', 'Please upload a PDF, DOCX or TXT file.')
}
