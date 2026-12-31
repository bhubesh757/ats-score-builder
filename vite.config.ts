import { defineConfig } from 'vitest/config'

export default defineConfig({
  base: './',
  worker: { format: 'es' },
  server: { proxy: { '/api': 'http://localhost:8000' } },
  // Local scratch copies (e.g. ats-score-builder/) are not part of the app.
  test: { exclude: ['**/node_modules/**', 'ats-score-builder/**', 'extension-dist/**'] },
})
