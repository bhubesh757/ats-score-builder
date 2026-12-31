/**
 * Injected on demand (chrome.scripting.executeScript under activeTab), never declared in the manifest. Built as an
 * IIFE so it can be injected more than once. It only reads the page; the side panel then calls the function it
 * defines and gets back the job description, title, company and URL. It makes no network requests.
 */
import { extractJob, type Doc } from './extract'

;(globalThis as unknown as { __kindredExtract?: () => unknown }).__kindredExtract = () => extractJob(document as unknown as Doc)
