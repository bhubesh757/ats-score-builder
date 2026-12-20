import { assertExtractable } from './errors'

export function normalizeText(s: string): string {
  return s.replace(/\r\n?/g, '\n').replace(/[ \t]+\n/g, '\n').replace(/\n{3,}/g, '\n\n').trim()
}

export async function parseTxt(file: Blob): Promise<string> {
  return assertExtractable(normalizeText(await file.text()))
}
