/**
 * The small part of the Chrome extension API this extension uses (MV3, promise forms). Declared by hand because the
 * project adds no dependencies (@types/chrome would be one).
 */
declare namespace chrome {
  namespace runtime {
    const id: string
    const lastError: { message?: string } | undefined
    function getURL(path: string): string
    function getManifest(): { version: string; name: string }
    const onInstalled: { addListener(cb: (details: { reason: string }) => void): void }
  }

  namespace tabs {
    interface Tab { id?: number; url?: string; title?: string; windowId: number }
    function query(q: { active?: boolean; currentWindow?: boolean; lastFocusedWindow?: boolean }): Promise<Tab[]>
    function create(p: { url: string }): Promise<Tab>
  }

  namespace scripting {
    interface InjectionResult<T> { result?: T; frameId: number }
    function executeScript<T = unknown>(d: { target: { tabId: number; allFrames?: boolean }; files: string[] }): Promise<InjectionResult<T>[]>
    function executeScript<T>(d: { target: { tabId: number; allFrames?: boolean }; func: () => T }): Promise<InjectionResult<Awaited<T>>[]>
  }

  namespace sidePanel {
    function setPanelBehavior(b: { openPanelOnActionClick: boolean }): Promise<void>
    function open(o: { tabId?: number; windowId?: number }): Promise<void>
  }

  namespace contextMenus {
    interface OnClickData { menuItemId: string | number; selectionText?: string; pageUrl?: string }
    function create(p: { id: string; title: string; contexts: string[] }, cb?: () => void): void
    function removeAll(cb?: () => void): void
    const onClicked: { addListener(cb: (info: OnClickData, tab?: tabs.Tab) => void): void }
  }

  namespace permissions {
    function contains(p: { origins?: string[] }): Promise<boolean>
    function request(p: { origins?: string[] }): Promise<boolean>
  }

  namespace storage {
    interface StorageArea {
      get(keys: string | string[]): Promise<Record<string, unknown>>
      set(items: Record<string, unknown>): Promise<void>
      remove(keys: string | string[]): Promise<void>
    }
    interface StorageChange { oldValue?: unknown; newValue?: unknown }
    const local: StorageArea
    const onChanged: {
      addListener(cb: (changes: Record<string, StorageChange>, areaName: string) => void): void
      removeListener(cb: (changes: Record<string, StorageChange>, areaName: string) => void): void
    }
  }
}
