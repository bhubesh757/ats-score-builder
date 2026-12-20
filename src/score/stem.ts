/** Small suffix stemmer: automate / automated / automation / automating -> "autom". */
const SUFFIXES = [
  'ational', 'ations', 'ation', 'ators', 'ator', 'ating', 'ated', 'ates', 'ate',
  'ments', 'ment', 'ings', 'ing', 'ied', 'ies', 'ers', 'er', 'ed', 'es', 's', 'ly',
]

export function stem(word: string): string {
  let w = word.toLowerCase()
  if (w.length <= 3 || /[+#\d]/.test(w)) return w
  // Two passes so "engineering" -> "engineer" -> "engin", matching "engineer" -> "engin".
  for (let pass = 0; pass < 2; pass++) {
    for (const suf of SUFFIXES) {
      if (!w.endsWith(suf) || w.length - suf.length < 3) continue
      if (suf === 's' && /(?:ss|us|is)$/.test(w)) continue
      w = suf === 'ies' || suf === 'ied' ? w.slice(0, -suf.length) + 'y' : w.slice(0, -suf.length)
      break
    }
  }
  if (w.length > 3 && w.endsWith('e')) w = w.slice(0, -1)
  return w
}
