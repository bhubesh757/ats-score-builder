// Worker entry: polyfill first (the real pdf.js worker runs in its own realm), then load pdf.js's worker.
import './polyfills'
import 'pdfjs-dist/build/pdf.worker.min.mjs'
