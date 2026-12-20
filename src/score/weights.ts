export const MAX = {
  keywords: 40,
  requirements: 20,
  experience: 15,
  parse: 10,
  impact: 10,
  readability: 5,
} as const

export type Category = keyof typeof MAX

export const CATEGORY_LABELS: Record<Category, string> = {
  keywords: 'Keyword match',
  requirements: 'Requirements fit',
  experience: 'Experience relevance',
  parse: 'Format & parse health',
  impact: 'Impact & metrics',
  readability: 'Readability',
}

export const MUST_HAVE_MULTIPLIER = 2
export const DEFAULT_TARGET = 80
export const MAX_ITERATIONS = 3
export const MIN_GAIN = 2
