/**
 * pdfjs-dist 6 calls Uint8Array.prototype.toHex (ES2026), which older browsers and Node < 25 lack.
 * Guarded: only installed when missing. Imported by the main thread and by the pdf.js worker entry.
 */
const proto = Uint8Array.prototype as unknown as { toHex?: () => string }
if (typeof proto.toHex !== 'function') {
  Object.defineProperty(Uint8Array.prototype, 'toHex', {
    value(this: Uint8Array) { return Array.from(this, (b) => b.toString(16).padStart(2, '0')).join('') },
    configurable: true,
    writable: true,
  })
}
export {}
