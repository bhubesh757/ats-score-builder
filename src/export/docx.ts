import { createZip, type ZipEntry } from './zip'
import { splitLeadIn, type Block } from './resumeDoc'

/**
 * Minimal WordprocessingML (.docx) writer (used for the outreach drafts and the CV): one A4 page setup, real text, real bullet lists, no images or tables,
 * so ATS parsers read it cleanly. Opens in Word, Google Docs and LibreOffice.
 */

const W = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'
const PAGE_W = 11906 // A4, twips
const PAGE_H = 16838
const MARGIN = 1080 // 0.75 inch
const TEXT_W = PAGE_W - 2 * MARGIN

/** XML-escapes text and drops characters XML 1.0 does not allow. */
export function xmlEscape(s: string): string {
  return s
    .replace(/[^\u0009\u000a\u000d\u0020-\ud7ff\ue000-\ufffd\u{10000}-\u{10ffff}]/gu, '')
    .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;').replace(/'/g, '&apos;')
}

const t = (text: string) => `<w:t xml:space="preserve">${xmlEscape(text)}</w:t>`
const run = (text: string, rPr = '') => `<w:r>${rPr ? `<w:rPr>${rPr}</w:rPr>` : ''}${t(text)}</w:r>`
const para = (pPr: string, runs: string) => `<w:p>${pPr ? `<w:pPr>${pPr}</w:pPr>` : ''}${runs}</w:p>`
const style = (id: string) => `<w:pStyle w:val="${id}"/>`

const rightTab = `<w:tabs><w:tab w:val="right" w:pos="${TEXT_W}"/></w:tabs>`
const tabRun = (text: string, rPr = '') => `<w:r>${rPr ? `<w:rPr>${rPr}</w:rPr>` : ''}<w:tab/>${t(text)}</w:r>`
const leadIn = (text: string, label?: string) => {
  const lead = label ? [label, text] as const : splitLeadIn(text)
  return lead ? run(`${lead[0]}: `, '<w:b/>') + run(lead[1]) : run(text)
}
const bare = (url: string) => url.replace(/^[a-z]+:\/\//i, '').replace(/^mailto:/i, '').replace(/\/$/, '')

function blockXml(b: Block): string {
  switch (b.kind) {
    case 'header': {
      const L = [para(`${style('Title')}${rightTab}`, run(b.name) + (b.email ? tabRun(b.email, '<w:b w:val="0"/><w:sz w:val="20"/><w:szCs w:val="20"/>') : ''))]
      if (b.headline || b.phone) L.push(para(`${style('Subtitle')}${rightTab}`, (b.headline ? run(b.headline) : '') + (b.phone ? tabRun(b.phone) : '')))
      if (b.links.length) L.push(para(style('Contact'), run(b.links.map((l) => bare(l.url)).join(' | '))))
      return L.join('')
    }
    case 'title': return para(style('Title'), run(b.text))
    case 'subtitle': return para(style('Subtitle'), run(b.text))
    case 'contact': return para(style('Contact'), run(b.text))
    case 'heading': return para(style('Heading1'), run(b.text))
    case 'entry':
      return para(`${style('Entry')}${rightTab}`, run(b.left, '<w:b/>') + (b.rest ? run(`, ${b.rest}`) : '') + (b.right ? tabRun(b.right, '<w:i/>') : ''))
    case 'project':
      return para(`${style('Entry')}${rightTab}`, run(b.name, '<w:b/>') + (b.stack ? run(' | ', '<w:color w:val="808080"/>') + run(b.stack, '<w:i/><w:sz w:val="17"/><w:szCs w:val="17"/>') : '') + (b.url ? tabRun(bare(b.url), '<w:sz w:val="18"/><w:szCs w:val="18"/>') : ''))
    case 'meta': return para(style('Meta'), run(b.text))
    case 'para': return para('', leadIn(b.text, b.label))
    case 'skill': return para(style('Skill'), (b.label ? run(`${b.label}: `, '<w:b/>') : '') + run(b.text))
    case 'certs': return para('', b.items.map((c, i) => (i === 0 ? run(c, '<w:b/>') : run(`; ${c}`))).join(''))
    case 'bullet':
      return para(`${style('ListBullet')}<w:numPr><w:ilvl w:val="0"/><w:numId w:val="1"/></w:numPr>`, leadIn(b.text, b.label))
  }
}

export function documentXml(blocks: Block[]): string {
  return `<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:document xmlns:w="${W}"><w:body>${blocks.map(blockXml).join('')}<w:sectPr><w:pgSz w:w="${PAGE_W}" w:h="${PAGE_H}"/><w:pgMar w:top="${MARGIN}" w:right="${MARGIN}" w:bottom="${MARGIN}" w:left="${MARGIN}" w:header="709" w:footer="709" w:gutter="0"/></w:sectPr></w:body></w:document>`
}

const FONT = '<w:rFonts w:ascii="Calibri" w:hAnsi="Calibri" w:eastAsia="Calibri" w:cs="Calibri"/>'
const pStyle = (id: string, name: string, pPr: string, rPr: string, basedOn = 'Normal') =>
  `<w:style w:type="paragraph" w:styleId="${id}"><w:name w:val="${name}"/><w:basedOn w:val="${basedOn}"/><w:next w:val="Normal"/><w:qFormat/><w:pPr>${pPr}</w:pPr><w:rPr>${rPr}</w:rPr></w:style>`

const STYLES = `<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:styles xmlns:w="${W}"><w:docDefaults><w:rPrDefault><w:rPr>${FONT}<w:sz w:val="21"/><w:szCs w:val="21"/><w:lang w:val="en-US"/></w:rPr></w:rPrDefault><w:pPrDefault><w:pPr><w:spacing w:after="60" w:line="264" w:lineRule="auto"/></w:pPr></w:pPrDefault></w:docDefaults>`
  + '<w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/><w:qFormat/></w:style>'
  + pStyle('Title', 'Title', '<w:spacing w:after="40"/>', '<w:b/><w:color w:val="1F2A22"/><w:sz w:val="36"/><w:szCs w:val="36"/>')
  + pStyle('Subtitle', 'Subtitle', '<w:spacing w:after="40"/>', '<w:color w:val="44514A"/><w:sz w:val="23"/><w:szCs w:val="23"/>')
  + pStyle('Contact', 'Contact', '<w:spacing w:after="120"/>', '<w:color w:val="44514A"/><w:sz w:val="19"/><w:szCs w:val="19"/>')
  + pStyle('Heading1', 'heading 1', '<w:keepNext/><w:shd w:val="clear" w:color="auto" w:fill="EBEBEB"/><w:spacing w:before="120" w:after="60"/><w:outlineLvl w:val="0"/>', '<w:b/><w:caps/><w:color w:val="1A1A1A"/><w:sz w:val="17"/><w:szCs w:val="17"/>')
  + pStyle('Entry', 'Entry', '<w:keepNext/><w:spacing w:before="100" w:after="20"/>', '')
  + pStyle('Skill', 'Skill', '<w:spacing w:after="20"/>', '<w:sz w:val="19"/><w:szCs w:val="19"/>')
  + pStyle('Meta', 'Meta', '<w:spacing w:after="20"/>', '<w:color w:val="5A665D"/><w:sz w:val="19"/><w:szCs w:val="19"/>')
  + pStyle('ListBullet', 'List Bullet', '<w:spacing w:after="30"/><w:ind w:left="360" w:hanging="240"/>', '')
  + '</w:styles>'

const NUMBERING = `<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:numbering xmlns:w="${W}"><w:abstractNum w:abstractNumId="0"><w:multiLevelType w:val="singleLevel"/><w:lvl w:ilvl="0"><w:start w:val="1"/><w:numFmt w:val="bullet"/><w:lvlText w:val="\u2022"/><w:lvlJc w:val="left"/><w:pPr><w:ind w:left="360" w:hanging="240"/></w:pPr></w:lvl></w:abstractNum><w:num w:numId="1"><w:abstractNumId w:val="0"/></w:num></w:numbering>`

const CONTENT_TYPES = `<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/><Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/><Override PartName="/word/numbering.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.numbering+xml"/><Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/></Types>`

const REL = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
const ROOT_RELS = `<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="${REL}/officeDocument" Target="word/document.xml"/><Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/></Relationships>`
const DOC_RELS = `<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="${REL}/styles" Target="styles.xml"/><Relationship Id="rId2" Type="${REL}/numbering" Target="numbering.xml"/></Relationships>`

function coreXml(title: string, when: Date): string {
  const iso = when.toISOString().replace(/\.\d{3}Z$/, 'Z')
  return `<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:dcterms="http://purl.org/dc/terms/" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"><dc:title>${xmlEscape(title)}</dc:title><dc:creator>${xmlEscape(title)}</dc:creator><dcterms:created xsi:type="dcterms:W3CDTF">${iso}</dcterms:created><dcterms:modified xsi:type="dcterms:W3CDTF">${iso}</dcterms:modified></cp:coreProperties>`
}

/** The package parts, in the order Word expects [Content_Types].xml first. */
export function docxEntries(blocks: Block[], when: Date = new Date()): ZipEntry[] {
  const title = blocks.find((b) => b.kind === 'title')
  return [
    { name: '[Content_Types].xml', data: CONTENT_TYPES },
    { name: '_rels/.rels', data: ROOT_RELS },
    { name: 'docProps/core.xml', data: coreXml(title && 'text' in title ? title.text : 'Resume', when) },
    { name: 'word/document.xml', data: documentXml(blocks) },
    { name: 'word/styles.xml', data: STYLES },
    { name: 'word/numbering.xml', data: NUMBERING },
    { name: 'word/_rels/document.xml.rels', data: DOC_RELS },
  ]
}

export function buildDocx(blocks: Block[], when: Date = new Date()): Uint8Array {
  return createZip(docxEntries(blocks, when), when)
}
