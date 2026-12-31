# Kindred Chrome extension (side panel)

The ATS score builder in Chrome's side panel. You open a job posting, grab its description, score your resume against it, fix the resume honestly, and download the tailored CV, a role pack and referral drafts. It uses the same parsing, scoring, fix loop and exports as the web app (`src/`) and talks to the same API server.

## Build and load

```sh
npm run build:extension   # builds extension-dist/ and checks it (see "Build checks")
npm run zip:extension     # optional: packs extension-dist/ into extension-dist.zip (repo's own zip writer)
```

1. Open `chrome://extensions` and turn on **Developer mode** (top right).
2. Click **Load unpacked** and choose the `extension-dist/` folder.
3. Pin **Kindred** and click its icon. The side panel opens. You need Chrome 116 or later.

After you rebuild, click the reload button on the extension's card.

## The server must be reachable

The panel calls the API at `https://nova.tail3f778a.ts.net`, which is only reachable on the owner's Tailscale network. Tailscale must be connected on the computer that runs Chrome. If the server can't be reached, the panel shows "Could not reach …" and scoring, fixing and drafting won't work. Uploading and parsing your resume and grabbing a job description still work offline.

To use another server, change **API server** at the bottom of the panel. Chrome then asks for permission to reach that origin, through `optional_host_permissions`. Only `https://` addresses are accepted. **Open full app** links to the same server, which also serves the web app.

## Using it

1. **Your resume**: drop or choose a PDF, DOCX or TXT file. It is parsed in the panel, as in the web app.
2. **Job description**: on the job page, press **Grab job description from this page**. If you selected text on the page, the selection is used. Otherwise the panel reads LinkedIn, Indeed, Naukri, Greenhouse, Lever, Workday or Wellfound job pages, and on any other site it takes the block that reads most like a job description. You can also select text, right-click it and choose **Use selected text as job description**. Check and edit the text, title, company and link.
3. **Match score**: the score, the top missing keywords and the top fixes.
4. **Fix resume**: the honest rewrite, with the score before and after.
5. **Downloads**: the CV as PDF, LaTeX (.tex) or DOCX, the role pack (.zip), and **Draft referral messages**. That gives you the email, the LinkedIn note and the LinkedIn message, each with a copy button, plus DOCX and PDF downloads.

The gear icon opens the same **Preferences** as the web app: provider, model, API key, Test key and target score.

If **Grab** says Chrome has not given access to the tab, click the Kindred toolbar icon while the job page is open, then try again. `activeTab` only grants access to the tab you were on when you clicked the icon or the context menu. Chrome's own pages (`chrome://`, the Web Store) can never be read.

## What is stored where

| Data | Where | Notes |
| --- | --- | --- |
| Resume text and file name | `chrome.storage.local` (`kindred.resume`) | Stays in the extension until you press Remove. It survives closing the panel. |
| Current job (text, title, company, link, referrer) | `chrome.storage.local` (`kindred.job`) | So that closing the panel loses nothing. |
| API server, if not the default | `chrome.storage.local` (`kindred.apiBase`) | |
| Selection from the context menu | `chrome.storage.local` (`kindred.pendingJob`) | Removed as soon as the panel reads it. Ignored after 10 minutes. |
| Provider, model, target score, theme | the extension's `localStorage` | The same code as the web app (`src/lib/storage.ts`). |
| API key | on the server, encrypted, for this extension's workspace. If the server has no database, in the extension's `localStorage` | The same rules as the web app. |
| Workspace secret | the extension's `localStorage` (`src/lib/workspace.ts`) | |

**The extension has its own workspace on the server, separate from the web app's.** The workspace secret lives in the extension's own origin (`chrome-extension://…`), so keys and settings saved in the web app do not show up in the extension, and the other way round. Set your key once in the extension's Preferences.

**The extension does not save runs to the server's history.** It never calls the history APIs. The only server calls are analyze, requirements fit and rewrite (the fix loop), outreach, providers and models, the key test, and settings. Results stay in the panel until you close it. The role pack zip is the record.

## Permissions

| Permission | Why |
| --- | --- |
| `sidePanel` | Shows the app in Chrome's side panel and opens it from the toolbar icon. |
| `storage` | Keeps your resume, the current job and the server address in `chrome.storage.local`. |
| `activeTab` | Lets **Grab** read the tab you are on, and only that tab, after you click the icon or the context-menu item. The extension cannot read other sites. |
| `scripting` | Injects the job-description reader (`content.js`) into that tab when you press Grab. Nothing is injected on its own: the manifest has no content scripts. |
| `contextMenus` | Adds **Use selected text as job description** to the right-click menu. |
| `host_permissions: https://nova.tail3f778a.ts.net/*` | Lets the panel call the API server. Extension pages with host permission are not blocked by the server's CORS. |
| `optional_host_permissions: https://*/*` | Not granted at install. Chrome asks only when you set a different API server, and only for that one origin. |

The extension needs no `downloads` permission: files are saved with an `<a download>` link built from a blob URL.

## How it is built

- `vite.extension.config.ts` builds the side panel (`sidepanel.html`, `src/sidepanel.tsx`) and the service worker (`background.js`, an ES module). A second, small build makes `content.js` as an IIFE, so it can be injected again on the same page without errors.
- The pdf.js worker is bundled as a local file (`assets/pdfWorker-*.js`, through `src/parse/pdf.ts`'s `?worker&url` import). MV3 forbids remote code. Nothing is loaded from a CDN, there are no inline scripts and no `eval`. zod runs in `jitless` mode, so it doesn't even probe `new Function`.
- The build writes `manifest.json`, taking the version from `package.json`, and draws the icons (16, 32, 48 and 128 px) from code in `build/icons.ts`.
- **Build checks:** the build fails if any file the manifest references, or `content.js`, is missing. It also fails if any HTML or JS has remote script loading, inline scripts or inline event handlers, or if any file contains the Gemini key or endpoint strings that CI also bans from the web bundle.

## Files

```
extension/
  manifest.json          source manifest (the version is filled in at build time)
  sidepanel.html         side panel page
  src/sidepanel.tsx      the panel UI (reuses src/ for parsing, scoring, fixing, exports, Preferences)
  src/sidepanel.css      panel layout on top of src/styles.css (light and dark)
  src/background.ts      service worker: side panel on icon click, context menu
  src/content.ts         injected on demand; runs the extractors on the page
  src/extract.ts         job-description extractors (pure functions over a minimal DOM interface)
  src/storage.ts         chrome.storage.local adapter (resume, job, server)
  src/panel.ts           error messages, cancel and timeout for API calls
  src/chrome.d.ts        the few chrome.* types used (no @types/chrome dependency)
  build/manifest.ts      manifest helpers and the build checks
  build/icons.ts         PNG icon drawing
  tests/                 extractor (with a tiny fake DOM), storage, manifest, icon and helper tests
```

Tests run with the rest of the project: `npm test`. `npm run typecheck` also checks the extension (`tsc -p extension`).
