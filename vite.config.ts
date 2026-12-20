import { defineConfig } from 'vite'

export default defineConfig({
  base: './',
  worker: { format: 'es' },
  server: { proxy: { '/api': 'http://localhost:8000' } },
})
