import { readFile, writeFile } from 'node:fs/promises'

const outputDir = process.argv[2] || 'dist'
const html = await readFile(new URL(`../${outputDir}/index.html`, import.meta.url), 'utf8')
const scriptPath = html.match(/<script[^>]+src="([^"]+)"[^>]*><\/script>/)?.[1]
const stylePath = html.match(/<link[^>]+href="([^"]+\.css)"[^>]*>/)?.[1]

if (!scriptPath || !stylePath) {
  throw new Error('Could not find the built app assets in dist/index.html')
}

const script = (await readFile(new URL(`../${outputDir}/${scriptPath.replace(/^\.\//, '')}`, import.meta.url), 'utf8'))
  .replaceAll('</script', '<\\/script')
const styles = await readFile(new URL(`../${outputDir}/${stylePath.replace(/^\.\//, '')}`, import.meta.url), 'utf8')

const standalone = html
  .replace(/<script[^>]+src="[^"]+"[^>]*><\/script>/, `<script>${script}</script>`)
  .replace(/<link[^>]+href="[^"]+\.css"[^>]*>/, `<style>${styles}</style>`)

await writeFile(new URL('../demo.html', import.meta.url), standalone)
console.log('Wrote standalone preview to demo.html')
