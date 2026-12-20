import { defineConfig } from 'vite'

export default defineConfig({
  base: './',
  build: {
    outDir: '.demo-dist',
    emptyOutDir: true,
    assetsInlineLimit: 2_000_000,
    rollupOptions: {
      output: {
        inlineDynamicImports: true,
      },
    },
  },
})
