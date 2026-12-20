# ATS.md — ATS Score Builder & Resume Fixer

> Hand this file to Claude Code (or any developer) as the full build spec.
> Goal: upload a resume, paste a job description, get an ATS score, and if the score is low, get a fixed resume that you can download. AI by Google Gemini. Deployable on GitHub Pages.

---

## 1. What it does

| Step | User action | App output |
|------|-------------|------------|
| 1 | Uploads resume (PDF or DOCX) | Extracted text plus a parse-health report |
| 2 | Pastes job description (JD) | Keywords and requirements extracted from the JD |
| 3 | Clicks **Score** | ATS score 0–100 with a breakdown, matched keywords, missing keywords, and reasons |
| 4 | Score below target (default 80) | **Fix resume** button becomes the main action |
| 5 | Clicks **Fix resume** | Rewritten resume, side-by-side diff, re-score, honest list of gaps |
| 6 | Downloads | One-page PDF and DOCX, plus an optional JSON copy |

**Hard rule: the app never invents experience.** It may reorder, rephrase and add keywords for skills the resume already supports. A keyword the resume has no evidence for goes into a **"Missing, add only if true"** list that the user must tick manually.

---

## 2. Architecture

```mermaid
flowchart LR
  A[Upload PDF/DOCX] --> B[Parser<br/>pdfjs-dist / mammoth]
  B --> C[Structured resume JSON<br/>Gemini extract]
  D[Paste JD] --> E[JD analyser<br/>Gemini extract]
  C --> F[Scorer]
  E --> F
  F --> G{Score >= target?}
  G -- yes --> H[Report + export]
  G -- no --> I[Fixer<br/>Gemini rewrite]
  I --> J[Fabrication guard]
  J --> F
  I --> K[Diff view + gaps list]
  K --> H
```

**Everything runs in the browser.** There is no backend. The resume text goes only to the Gemini API, and nothing is stored on any server.

---

## 3. Tech stack

- **Frontend:** Vite + React + TypeScript, Tailwind CSS
- **PDF text:** `pdfjs-dist`
- **DOCX text:** `mammoth`
- **AI:** Gemini REST API (`generativelanguage.googleapis.com`), called from the browser
- **Export:** HTML template + `html2pdf.js` for PDF (single column, real text, no images); `docx` npm package for DOCX
- **Tests:** Vitest
- **Hosting:** GitHub Pages via GitHub Actions

### Gemini API key (important)

GitHub Pages is static, so a key baked into the build would be public and stolen within hours. Use **bring-your-own-key**:

1. A Settings dialog asks the user to paste their Gemini API key (from Google AI Studio).
2. Store it in `localStorage` only, with a "Forget key" button.
3. Never commit a key, never put one in `.env` for production, and never log it.
4. Optional upgrade: a small Cloudflare Worker proxy that holds the key server-side, if the app is ever shared publicly.

Model name is a setting. Default `gemini-2.5-flash`; the user can change it. **Verify the current model IDs in the Gemini docs before building**, because names change.

Request shape:

```
POST https://generativelanguage.googleapis.com/v1beta/models/{MODEL}:generateContent
Header: x-goog-api-key: <user key>
Body: {
  "contents": [{ "role": "user", "parts": [{ "text": "<prompt>" }] }],
  "generationConfig": {
    "temperature": 0.2,
    "responseMimeType": "application/json",
    "responseSchema": { ... }
  }
}
```

Always request JSON with a schema, validate it with `zod`, and retry once on invalid JSON.

---

## 4. Data models

```ts
type Resume = {
  name: string; email: string; phone: string; links: { label: string; url: string }[];
  headline: string;
  summary: string;
  skills: { group: string; items: string[] }[];
  experience: { title: string; company: string; location?: string; start: string; end: string; bullets: string[] }[];
  projects: { name: string; stack: string[]; url?: string; bullets: string[] }[];
  education: { degree: string; school: string; start: string; end: string; cgpa?: string }[];
  certifications: string[];
};

type JD = {
  title: string; company?: string; seniority: string; yearsRequired?: number;
  mustHave: string[];      // required skills, tools, qualifications
  niceToHave: string[];
  responsibilities: string[];
  keywordsWithSynonyms: { term: string; synonyms: string[]; weight: 1 | 2 | 3 }[];
};

type ScoreReport = {
  total: number;                       // 0-100
  breakdown: Record<Category, { score: number; max: number; notes: string[] }>;
  matchedKeywords: string[];
  missingKeywords: { term: string; weight: number; evidenceInResume: boolean }[];
  parseIssues: string[];
  topFixes: string[];                  // max 5, ordered by points gained
};
```

---

## 5. Scoring (hybrid: deterministic + AI)

Deterministic parts are computed in code so results are repeatable. The AI is used only where meaning matters.

| Category | Max | How it is scored |
|----------|-----|------------------|
| **Keyword match** | 40 | Fraction of JD keywords found in the resume (exact, stemmed or synonym match), weighted by JD weight. Must-have terms count double. |
| **Requirements fit** | 20 | Gemini judges each must-have requirement as met, partly met or not met, citing the resume line as evidence. |
| **Experience relevance** | 15 | Title and domain similarity (Gemini), plus years of experience against `yearsRequired`. |
| **Parse and format health** | 10 | Standard section headings present; email and phone found; single column; no tables or images; text order is sane; 1–2 pages. |
| **Impact and metrics** | 10 | Share of experience bullets that contain a number or a clear outcome; strong action verbs. |
| **Readability** | 5 | Bullet length of 1–2 lines, no keyword stuffing, no repeated phrases. |

Rules:
- **Target:** 80 or higher is a pass. It is configurable.
- Show the points available per fix, for example "Add 'Kubernetes' (+3) only if you have used it".
- Keyword matching is case-insensitive and stems words (`automated`, `automation`, `automate`). Use the AI-provided synonyms (`GenAI` = `generative AI`).
- Show a warning that this is an **estimate**. Real ATS products differ, so the score is a guide and not a guarantee.
- Same input must give the same deterministic score. Set Gemini temperature to 0.2 or lower.

---

## 6. The fixer

Triggered when `total < target`. Input: the structured resume, the JD, the score report, and the user's confirmed extra skills (checkbox list).

**Allowed:**
- Rewrite the summary and headline to match the JD title and language
- Reorder experience bullets, skills groups and projects by relevance
- Rephrase bullets to lead with an action verb and outcome, using JD terminology that is truthful
- Add JD keywords the resume already supports in meaning (for example "agentic workflows" where the resume says "LangGraph agents")
- Trim irrelevant skills and fluff

**Forbidden (enforced by code, not just by prompt):**
- New employers, titles, dates, degrees, certifications, projects or links
- New numbers or percentages that are not in the input
- New skills or tools that the user has not ticked as true

### Fabrication guard (required)

After every rewrite, run in code:
1. Extract all numbers from the output; each must exist in the input resume (or the unit-normalised equivalent).
2. Compare employer, title, date, school and certification sets; they must equal the input.
3. Every skill in the output must be in the input skills, in the ticked list, or a synonym of one.
4. On failure: reject the rewrite, send the violations back to Gemini once, and if it still fails show the original with an error.

### Loop

`fix → guard → re-score`, maximum **3 iterations**. Stop when the target is reached or the gain is under 2 points. Always show the user: **score before, score after, what changed (diff), and what is still missing and why**. If the target can't be reached honestly, say so plainly (for example "You need 5+ years; the resume shows 1").

---

## 7. Gemini prompts

Keep prompts in `src/ai/prompts.ts`. Use the same system rules in all of them.

**System rules (all prompts):**
```
You are an ATS and resume analysis engine. Output JSON only, matching the schema.
Never invent facts. Use only information present in the provided resume text.
If something is unclear or absent, say so in the notes field instead of guessing.
```

**P1: Resume to JSON.** "Convert this resume text into the Resume schema. Preserve wording exactly. Do not summarise or fix anything."

**P2: JD analysis.** "From this job description extract: title, seniority, years required, must-have and nice-to-have skills, responsibilities. For each important keyword give 1–4 synonyms and a weight 1–3 (3 = explicitly required)."

**P3: Requirements fit.** "For each must-have in JD.mustHave, return `met | partial | not_met` and quote the exact resume line that supports it, or null. Do not infer beyond the text."

**P4: Fixer.** "Rewrite the resume JSON to better match this JD. Allowed: rephrase, reorder, trim, add keywords that the resume already supports. Forbidden: new employers, titles, dates, numbers, skills, certifications. Keep it to one page of content. Return the full Resume JSON plus a `changes` array of `{field, before, after, reason}`."

---

## 8. UI (single page, three panels)

```
┌───────────────┬───────────────────┬─────────────────────────┐
│ 1. Resume     │ 2. Job description│ 3. Result               │
│ [Upload PDF/  │ [ paste text ]    │  Score ring: 72 / 100   │
│  DOCX]        │                   │  Breakdown bars         │
│ parse status  │ [Score]           │  ✔ matched   ✘ missing  │
│               │                   │  Top 5 fixes (+points)  │
│               │                   │  [Fix resume]           │
└───────────────┴───────────────────┴─────────────────────────┘
After Fix: tabs → Diff | Fixed resume preview | Gaps (tick if true) | Download
```

Details:
- Colour-code the score: red below 60, amber 60–79, green 80 and above.
- Highlight matched keywords in green and missing in red inside the resume preview.
- The Gaps tab lists each missing keyword with a checkbox "I really have this"; ticking one and clicking **Re-fix** uses it.
- Settings dialog: API key, model, target score.
- A visible privacy note: "Your resume is sent only to Google Gemini. Nothing is stored by this app."
- Mobile-friendly: the panels stack.

---

## 9. Repo structure

```
ats-score-builder/
├─ ATS.md
├─ README.md
├─ package.json, vite.config.ts, tsconfig.json
├─ .github/workflows/deploy.yml
├─ src/
│  ├─ main.tsx, App.tsx
│  ├─ components/ (UploadPanel, JDPanel, ScoreRing, Breakdown, DiffView, GapsList, SettingsDialog)
│  ├─ parse/ (pdf.ts, docx.ts, parseHealth.ts)
│  ├─ ai/ (gemini.ts, prompts.ts, schemas.ts)
│  ├─ score/ (keywords.ts, stem.ts, scorer.ts, weights.ts)
│  ├─ fix/ (fixer.ts, fabricationGuard.ts)
│  ├─ export/ (resumeTemplate.html.ts, toPdf.ts, toDocx.ts)
│  └─ lib/ (storage.ts, zodSchemas.ts)
└─ tests/ (scorer.test.ts, fabricationGuard.test.ts, keywords.test.ts, fixtures/)
```

---

## 10. Deploy on GitHub Pages

`vite.config.ts`: set `base: '/<repo-name>/'`.

`.github/workflows/deploy.yml`:
```yaml
name: Deploy
on: { push: { branches: [main] }, workflow_dispatch: {} }
permissions: { contents: read, pages: write, id-token: write }
jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-node@v4
        with: { node-version: 20, cache: npm }
      - run: npm ci
      - run: npm test
      - run: npm run build
      - uses: actions/upload-pages-artifact@v3
        with: { path: dist }
  deploy:
    needs: build
    runs-on: ubuntu-latest
    environment: { name: github-pages, url: ${{ steps.d.outputs.page_url }} }
    steps:
      - id: d
        uses: actions/deploy-pages@v4
```

Then in the repo: **Settings → Pages → Source: GitHub Actions**.

---

## 11. Build order

1. **Scaffold** Vite + React + TS, Tailwind, Vitest; deploy an empty page to Pages first.
2. **Parsing:** PDF and DOCX text extraction, parse-health checks, with test fixtures.
3. **Gemini client:** key storage, JSON mode with zod validation, one retry, clear error messages (bad key, quota, network).
4. **JD analysis** (P2) and **resume to JSON** (P1).
5. **Scorer:** deterministic keyword, format and impact scoring with unit tests; then the AI requirements-fit and experience scoring.
6. **UI:** upload, paste, score ring, breakdown, matched and missing lists.
7. **Fixer** with the fabrication guard and tests (**the guard comes before the fixer is exposed in the UI**).
8. **Diff view, gaps checklist, re-fix loop.**
9. **Export:** one-page PDF and DOCX; check the exported PDF text still parses cleanly with `pdfjs`.
10. **Polish:** settings, privacy note, error states, README with screenshots.

---

## 12. Acceptance criteria

- [ ] Uploading a text-based PDF or DOCX extracts the text and shows parse issues if any
- [ ] Scanned or image PDFs show a clear "no extractable text" message
- [ ] The same resume and JD give the same deterministic sub-scores on every run
- [ ] The score report lists matched and missing keywords with points
- [ ] A resume below the target can be fixed in 3 loops or fewer, with before and after scores shown
- [ ] The fabrication guard blocks a rewrite that adds a new number, employer, date or unticked skill (unit-tested)
- [ ] Missing keywords with no evidence appear only in the "add only if true" list
- [ ] Exported PDF is one page, single column, selectable text, links preserved
- [ ] API key is never written anywhere except `localStorage`; no key in the repo or build output
- [ ] The app works with no backend and deploys from `main` to GitHub Pages

---

## 13. Out of scope (v1)

Account login, saving history on a server, automatic job applications, scanning job sites, and claiming to replicate any specific commercial ATS (Workday, Taleo, Greenhouse and so on).

## 14. Later ideas

Multiple-JD batch scoring, a cover-letter generator, LinkedIn profile check, a Chrome extension that reads the JD from the open job page, and a Cloudflare Worker key proxy.
