export class ParseError extends Error {
  kind: 'no_text' | 'unsupported' | 'too_large' | 'failed'
  constructor(kind: ParseError['kind'], message: string) {
    super(message)
    this.name = 'ParseError'
    this.kind = kind
  }
}

export const MIN_TEXT_CHARS = 40
export const MAX_FILE_BYTES = 10 * 1024 * 1024

export function assertExtractable(text: string): string {
  if (text.replace(/\s+/g, '').length < MIN_TEXT_CHARS) {
    throw new ParseError('no_text', 'No extractable text found. This looks like a scanned or image-only file. Export a text-based PDF or DOCX, or paste the text.')
  }
  return text
}
