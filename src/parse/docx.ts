import mammoth from 'mammoth/mammoth.browser'
import { assertExtractable, ParseError } from './errors'
import { normalizeText } from './text'

export async function parseDocx(file: Blob): Promise<string> {
  let value: string
  try {
    value = (await mammoth.extractRawText({ arrayBuffer: await file.arrayBuffer() })).value
  } catch {
    throw new ParseError('failed', 'Could not read this DOCX file. Re-save it as .docx and try again.')
  }
  return assertExtractable(normalizeText(value))
}
