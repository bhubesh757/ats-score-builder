/**
 * Service worker: opens the side panel from the toolbar icon and adds the "Use selected text as job description"
 * context menu. It makes no network requests.
 */
import { KEYS, type PendingJob } from './storage'

const MENU_ID = 'kindred-use-selection'

function setup() {
  void chrome.sidePanel.setPanelBehavior({ openPanelOnActionClick: true }).catch(() => { /* older Chrome */ })
  chrome.contextMenus.removeAll(() => {
    chrome.contextMenus.create({ id: MENU_ID, title: 'Use selected text as job description', contexts: ['selection'] }, () => {
      void chrome.runtime.lastError // ignore "duplicate id" after a reload
    })
  })
}

chrome.runtime.onInstalled.addListener(setup)
// the panel behaviour is not persisted across browser restarts in every Chrome version, so set it on start too
void chrome.sidePanel.setPanelBehavior({ openPanelOnActionClick: true }).catch(() => { /* ignore */ })

chrome.contextMenus.onClicked.addListener((info, tab) => {
  if (info.menuItemId !== MENU_ID) return
  // open first, while the click still counts as a user gesture
  if (tab?.id !== undefined) void chrome.sidePanel.open({ tabId: tab.id }).catch(() => { /* panel may already be open */ })
  void queueSelection(info, tab)
})

async function queueSelection(info: chrome.contextMenus.OnClickData, tab?: chrome.tabs.Tab) {
  let text = info.selectionText ?? ''
  // selectionText loses line breaks; the context-menu click grants activeTab, so read the real selection
  if (tab?.id !== undefined) {
    try {
      const [res] = await chrome.scripting.executeScript({ target: { tabId: tab.id }, func: () => window.getSelection()?.toString() ?? '' })
      if (typeof res?.result === 'string' && res.result.trim()) text = res.result
    } catch { /* restricted page: keep selectionText */ }
  }
  if (!text.trim()) return
  const pending: PendingJob = { text, title: tab?.title ?? '', url: info.pageUrl ?? tab?.url ?? '', at: Date.now() }
  await chrome.storage.local.set({ [KEYS.pendingJob]: pending })
}
