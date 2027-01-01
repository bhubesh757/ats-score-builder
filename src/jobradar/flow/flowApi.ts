import { buildQuery, request, type JobRadarOptions } from '../api'
import { RunDetailSchema, RunListSchema, StartRunResultSchema, type RunDetail, type RunList } from '../types'
import {
  CustomPluginListSchema, CustomPluginSchema, ExportDocumentSchema, FlowListSchema, FlowSchema, OkSchema,
  PluginInfoSchema, PluginListSchema, TemplateListSchema, TestResultSchema, ValidationResultSchema,
  type CustomDefinition, type CustomPlugin, type ExportDocument, type Flow, type FlowInput, type FlowSummary,
  type PluginInfo, type TemplateId, type TemplateInfo, type TestResult, type ValidationResult,
} from './flowTypes'

export interface TestOptions { config: Record<string, unknown>; limit?: number; send?: boolean }
export interface DraftTest extends TestOptions {
  template: TemplateId
  definition: CustomDefinition
  secrets?: Record<string, string>
  id?: string
}

const enc = encodeURIComponent

/** Typed client for the routes of FLOW-SPEC 6.2. */
export function createFlowClient(opts: JobRadarOptions = {}) {
  const get = <T>(path: string, schema: Parameters<typeof request<T>>[2]) => request('GET', path, schema, opts)
  return {
    listPlugins: async (): Promise<PluginInfo[]> => (await get('/plugins', PluginListSchema)).items,
    savePluginSecrets: (id: string, secrets: Record<string, string | null>): Promise<PluginInfo> =>
      request('PUT', `/plugins/${enc(id)}/secrets`, PluginInfoSchema, opts, { secrets }),
    testPlugin: (id: string, body: TestOptions): Promise<TestResult> =>
      request('POST', `/plugins/${enc(id)}/test`, TestResultSchema, opts, body),

    listFlows: async (): Promise<FlowSummary[]> => (await get('/flows', FlowListSchema)).items,
    createFlow: (body: Partial<FlowInput> & { name: string }): Promise<Flow> =>
      request('POST', '/flows', FlowSchema, opts, body),
    getFlow: (id: string): Promise<Flow> => get(`/flows/${enc(id)}`, FlowSchema),
    /** baseUpdatedAt: the updatedAt the edit started from; the server answers 409 "conflict" if it changed since. */
    saveFlow: (id: string, body: FlowInput, baseUpdatedAt?: string): Promise<Flow> =>
      request('PUT', `/flows/${enc(id)}`, FlowSchema, opts, baseUpdatedAt ? { ...body, baseUpdatedAt } : body),
    deleteFlow: (id: string) => request('DELETE', `/flows/${enc(id)}`, OkSchema, opts),
    runFlow: (id: string) => request('POST', `/flows/${enc(id)}/run`, StartRunResultSchema, opts, {}),

    listRuns: (flowId: string, pageSize = 10): Promise<RunList> =>
      get(`/runs${buildQuery({ page: 1, pageSize, flowId })}`, RunListSchema),
    getRun: (id: number): Promise<RunDetail> => get(`/runs/${enc(String(id))}`, RunDetailSchema),

    listCustomPlugins: async (): Promise<CustomPlugin[]> => (await get('/custom-plugins', CustomPluginListSchema)).items,
    listTemplates: async (): Promise<TemplateInfo[]> => (await get('/custom-plugins/templates', TemplateListSchema)).items,
    validatePlugin: (template: TemplateId, definition: CustomDefinition): Promise<ValidationResult> =>
      request('POST', '/custom-plugins/validate', ValidationResultSchema, opts, { template, definition }),
    testDraftPlugin: (body: DraftTest): Promise<TestResult> =>
      request('POST', '/custom-plugins/test', TestResultSchema, opts, body),
    importPlugin: (doc: ExportDocument): Promise<CustomPlugin> =>
      request('POST', '/custom-plugins/import', CustomPluginSchema, opts, doc),
    createPlugin: (template: TemplateId, definition: CustomDefinition, secrets?: Record<string, string>): Promise<CustomPlugin> =>
      request('POST', '/custom-plugins', CustomPluginSchema, opts, { template, definition, secrets }),
    getCustomPlugin: (id: string): Promise<CustomPlugin> => get(`/custom-plugins/${enc(id)}`, CustomPluginSchema),
    updatePlugin: (id: string, definition: CustomDefinition, secrets?: Record<string, string | null>): Promise<CustomPlugin> =>
      request('PUT', `/custom-plugins/${enc(id)}`, CustomPluginSchema, opts, { definition, secrets }),
    testCustomPlugin: (id: string, body: TestOptions): Promise<TestResult> =>
      request('POST', `/custom-plugins/${enc(id)}/test`, TestResultSchema, opts, body),
    exportPlugin: (id: string): Promise<ExportDocument> => get(`/custom-plugins/${enc(id)}/export`, ExportDocumentSchema),
    deletePlugin: (id: string) => request('DELETE', `/custom-plugins/${enc(id)}`, OkSchema, opts),
  }
}

export type FlowClient = ReturnType<typeof createFlowClient>
