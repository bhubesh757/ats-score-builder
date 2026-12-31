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

/** pdfjs-dist 6 also calls Promise.try (ES2025), missing in Node < 23 and Safari < 18.2. */
const P = Promise as unknown as { try?: unknown }
if (typeof P.try !== 'function') {
  Object.defineProperty(Promise, 'try', {
    value<T>(fn: (...a: unknown[]) => T | PromiseLike<T>, ...args: unknown[]): Promise<T> {
      return new Promise<T>((resolve) => resolve(fn(...args)))
    },
    configurable: true,
    writable: true,
  })
}
export {}
