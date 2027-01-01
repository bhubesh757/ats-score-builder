import { z } from 'zod'
import { RunSchema, ScheduleSchema } from '../types'

export { RunDetailSchema, RunStepSchema, type RunStep } from '../types'

/* Types and response schemas for docs/job-radar/FLOW-SPEC.md section 6. */

const num = z.number()
const str = z.string()

export const KINDS = ['source', 'step', 'output'] as const
export const KindSchema = z.enum(KINDS)
export type Kind = z.infer<typeof KindSchema>

export const TEMPLATE_IDS = ['http_json', 'rss', 'rule', 'ai', 'webhook', 'mcp'] as const
export const TemplateIdSchema = z.enum(TEMPLATE_IDS)
export type TemplateId = z.infer<typeof TemplateIdSchema>

export interface ConfigProp {
  type: 'string' | 'integer' | 'number' | 'boolean' | 'array'
  title?: string
  description?: string
  default?: unknown
  enum?: (string | number)[]
  minimum?: number
  maximum?: number
  minLength?: number
  maxLength?: number
  pattern?: string
  format?: 'uri' | 'textarea'
  maxItems?: number
  items?: { type: 'string' | 'object'; enum?: string[]; properties?: Record<string, ConfigProp>; required?: string[] }
}
export interface ConfigSchema { type: 'object'; properties: Record<string, ConfigProp>; required?: string[] }

// Loose objects: keywords this page does not know are kept, so editing a definition never drops them.
export const ConfigPropSchema: z.ZodType<ConfigProp> = z.lazy(() => z.looseObject({
  type: z.enum(['string', 'integer', 'number', 'boolean', 'array']),
  title: str.optional(),
  description: str.optional(),
  default: z.unknown().optional(),
  enum: z.array(z.union([str, num])).optional(),
  minimum: num.optional(),
  maximum: num.optional(),
  minLength: num.optional(),
  maxLength: num.optional(),
  pattern: str.optional(),
  format: z.enum(['uri', 'textarea']).optional(),
  maxItems: num.optional(),
  items: z.looseObject({
    type: z.enum(['string', 'object']),
    enum: z.array(str).optional(),
    properties: z.record(str, ConfigPropSchema).optional(),
    required: z.array(str).optional(),
  }).optional(),
}))

export const ConfigSchemaSchema: z.ZodType<ConfigSchema> = z.looseObject({
  type: z.literal('object'),
  properties: z.record(str, ConfigPropSchema),
  required: z.array(str).optional(),
})

export const PluginSecretSchema = z.object({
  name: str, label: str, required: z.boolean(), set: z.boolean(), fromEnv: z.boolean(),
})
export type PluginSecret = z.infer<typeof PluginSecretSchema>

export const PluginInfoSchema = z.object({
  id: str,
  name: str,
  kind: KindSchema,
  origin: z.enum(['builtin', 'custom']),
  description: str,
  version: num,
  configSchema: ConfigSchemaSchema,
  network: z.array(str),
  attribution: str,
  experimental: z.boolean(),
  secrets: z.array(PluginSecretSchema),
})
export type PluginInfo = z.infer<typeof PluginInfoSchema>

export const SampleJobSchema = z.object({
  source: str,
  url: str,
  title: str,
  company: str,
  location: str,
  description: str,
  postedAt: str.nullable(),
  salary: str,
  decision: z.enum(['match', 'review', 'rejected']).nullable(),
  note: str,
})
export type SampleJob = z.infer<typeof SampleJobSchema>

export const TestResultSchema = z.object({
  ok: z.boolean(),
  error: z.object({ code: str, message: str }).nullable(),
  total: num,
  items: z.array(SampleJobSchema),
  preview: z.unknown(),
  logs: z.array(z.object({ level: str, message: str })),
  durationMs: num,
  llmCalls: num,
})
export type TestResult = z.infer<typeof TestResultSchema>

export const PluginInstanceSchema = z.object({
  instanceId: str,
  pluginId: str,
  enabled: z.boolean(),
  config: z.record(str, z.unknown()),
})
export type PluginInstance = z.infer<typeof PluginInstanceSchema>

export const FlowSchema = z.object({
  id: str,
  name: str,
  isDefault: z.boolean(),
  instances: z.array(PluginInstanceSchema),
  schedule: ScheduleSchema.extend({ enabled: z.boolean() }),
  llm: z.object({ maxCallsPerRun: num }),
  createdAt: str,
  updatedAt: str,
})
export type Flow = z.infer<typeof FlowSchema>
export type FlowInput = Pick<Flow, 'name' | 'instances' | 'schedule' | 'llm'>

export const FlowSummarySchema = FlowSchema.extend({ lastRun: RunSchema.nullable(), nextRunAt: str.nullable() })
export type FlowSummary = z.infer<typeof FlowSummarySchema>

export const DefinitionSecretSchema = z.looseObject({ name: str, label: str, required: z.boolean() })
export type DefinitionSecret = z.infer<typeof DefinitionSecretSchema>

export const CustomDefinitionSchema = z.looseObject({
  name: str,
  description: str,
  configSchema: ConfigSchemaSchema,
  secrets: z.array(DefinitionSecretSchema),
  allowedHosts: z.array(str),
  spec: z.record(str, z.unknown()),
})
export type CustomDefinition = z.infer<typeof CustomDefinitionSchema>

export const CustomPluginSchema = z.object({
  id: str,
  template: TemplateIdSchema,
  kind: KindSchema,
  version: num,
  definition: CustomDefinitionSchema,
  secrets: z.array(z.object({ name: str, set: z.boolean() })),
  createdAt: str,
  updatedAt: str,
})
export type CustomPlugin = z.infer<typeof CustomPluginSchema>

export const TemplateInfoSchema = z.object({
  template: TemplateIdSchema,
  name: str,
  description: str,
  kind: KindSchema,
  starter: CustomDefinitionSchema,
  jsonSchema: z.record(str, z.unknown()),
})
export type TemplateInfo = z.infer<typeof TemplateInfoSchema>

export const ExportDocumentSchema = z.object({
  jobradarPlugin: z.literal(1),
  template: TemplateIdSchema,
  definition: z.record(str, z.unknown()),
})
export type ExportDocument = z.infer<typeof ExportDocumentSchema>

export const PluginListSchema = z.object({ items: z.array(PluginInfoSchema) })
export const FlowListSchema = z.object({ items: z.array(FlowSummarySchema) })
export const CustomPluginListSchema = z.object({ items: z.array(CustomPluginSchema) })
export const TemplateListSchema = z.object({ items: z.array(TemplateInfoSchema) })
export const ValidationResultSchema = z.object({ ok: z.boolean(), issues: z.array(z.object({ path: str, message: str })) })
export type ValidationResult = z.infer<typeof ValidationResultSchema>
export type Issue = ValidationResult['issues'][number]
export const OkSchema = z.object({ ok: z.boolean() })
