declare module 'mammoth/mammoth.browser' {
  interface RawTextResult { value: string; messages: unknown[] }
  const mammoth: { extractRawText(input: { arrayBuffer: ArrayBuffer }): Promise<RawTextResult> }
  export default mammoth
}
