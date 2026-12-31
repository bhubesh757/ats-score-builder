/**
 * Toolbar and store icons, drawn at build time: a green rounded square with a white "k" (the app's brand mark).
 * Pure TypeScript; the caller passes a zlib deflate (node:zlib in the Vite config) so this file needs no Node types.
 */
import { crc32 } from '../../src/export/zip'

export const ICON_SIZES = [16, 32, 48, 128] as const
const GREEN = [0x44, 0x7a, 0x61] as const
const WHITE = [0xff, 0xff, 0xff] as const

function segDist(px: number, py: number, ax: number, ay: number, bx: number, by: number): number {
  const dx = bx - ax, dy = by - ay
  const t = Math.max(0, Math.min(1, ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy)))
  return Math.hypot(px - (ax + t * dx), py - (ay + t * dy))
}

/** Which colour (if any) covers point (x, y) in the unit square. */
function sample(x: number, y: number): 'bg' | 'k' | null {
  const r = 0.22 // corner radius
  const cx = Math.min(Math.max(x, r), 1 - r), cy = Math.min(Math.max(y, r), 1 - r)
  if (Math.hypot(x - cx, y - cy) > r) return null
  const w = 0.055 // half stroke width
  const stem = Math.abs(x - 0.37) <= w && y >= 0.2 && y <= 0.8
  const arm = segDist(x, y, 0.4, 0.58, 0.68, 0.38) <= w
  const leg = segDist(x, y, 0.47, 0.53, 0.7, 0.8) <= w
  return stem || arm || leg ? 'k' : 'bg'
}

/** RGBA pixels for one icon, 4x4 supersampled for smooth edges. */
export function iconPixels(size: number): Uint8Array {
  const px = new Uint8Array(size * size * 4)
  const S = 4
  for (let j = 0; j < size; j++) for (let i = 0; i < size; i++) {
    let bg = 0, k = 0
    for (let sj = 0; sj < S; sj++) for (let si = 0; si < S; si++) {
      const s = sample((i + (si + 0.5) / S) / size, (j + (sj + 0.5) / S) / size)
      if (s === 'bg') bg++
      else if (s === 'k') k++
    }
    const cover = (bg + k) / (S * S)
    const o = (j * size + i) * 4
    if (!cover) continue
    const kf = k / (bg + k)
    for (let c = 0; c < 3; c++) px[o + c] = Math.round(GREEN[c] * (1 - kf) + WHITE[c] * kf)
    px[o + 3] = Math.round(cover * 255)
  }
  return px
}

function chunk(type: string, data: Uint8Array): Uint8Array {
  const out = new Uint8Array(12 + data.length)
  const dv = new DataView(out.buffer)
  dv.setUint32(0, data.length)
  for (let i = 0; i < 4; i++) out[4 + i] = type.charCodeAt(i)
  out.set(data, 8)
  dv.setUint32(8 + data.length, crc32(out.subarray(4, 8 + data.length)))
  return out
}

/** A PNG (RGBA, 8-bit) of the icon at `size` px. `deflate` must produce a zlib stream (RFC 1950). */
export function iconPng(size: number, deflate: (raw: Uint8Array) => Uint8Array): Uint8Array {
  const px = iconPixels(size)
  const raw = new Uint8Array(size * (size * 4 + 1))
  for (let y = 0; y < size; y++) {
    raw[y * (size * 4 + 1)] = 0 // filter: none
    raw.set(px.subarray(y * size * 4, (y + 1) * size * 4), y * (size * 4 + 1) + 1)
  }
  const ihdr = new Uint8Array(13)
  const dv = new DataView(ihdr.buffer)
  dv.setUint32(0, size)
  dv.setUint32(4, size)
  ihdr.set([8, 6, 0, 0, 0], 8) // bit depth 8, colour type RGBA, deflate, adaptive filtering, no interlace
  const parts = [new Uint8Array([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]), chunk('IHDR', ihdr), chunk('IDAT', deflate(raw)), chunk('IEND', new Uint8Array())]
  const out = new Uint8Array(parts.reduce((a, p) => a + p.length, 0))
  let o = 0
  for (const p of parts) { out.set(p, o); o += p.length }
  return out
}
