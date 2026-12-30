/** 唤起全局搜索的两条入口：窗口快捷键与"打开搜索"事件。
 *
 * 两条入口都只做一件事——调 `onOpen`。判定口径逐条固定：
 *
 * - 快捷键 = `(metaKey || ctrlKey) && key === SEARCH_SHORTCUT_KEY`；
 *   不排除 shift/alt（Ctrl+Shift+K 同样唤起），也不接受大写 `K`
 *   （按住 Shift 时 `event.key` 是大写，那一格不唤起）。
 * - 事件名由 `searchConstants` 的唯一落点给出；顶栏按钮从 `requestGlobalSearch`
 *   派发，本 hook 监听，两者共用同一个常量。
 */

import { useEffect } from "react";
import { OPEN_GLOBAL_SEARCH_EVENT, SEARCH_SHORTCUT_KEY } from "./searchConstants";

/** 一条窗口监听：事件名与处理函数成对，装载/卸载都按这张表走。 */
interface WindowListenerEntry {
  readonly eventName: string;
  readonly handle: EventListener;
}

/** 按表装载窗口监听，返回一次性卸下全部的函数。
 *  成对登记是为了让"装了没卸"不可能发生——清理函数与装载函数同源。 */
function installWindowListeners(entries: readonly WindowListenerEntry[]): () => void {
  for (const entry of entries) {
    window.addEventListener(entry.eventName, entry.handle);
  }
  return () => {
    for (const entry of entries) {
      window.removeEventListener(entry.eventName, entry.handle);
    }
  };
}

/** 快捷键判定（`SEARCH_SHORTCUT_KEY` 的比较是大小写敏感的）。 */
function isSearchShortcut(event: KeyboardEvent): boolean {
  const withModifier = event.metaKey || event.ctrlKey;
  return withModifier && event.key === SEARCH_SHORTCUT_KEY;
}

export function useGlobalSearchTrigger(onOpen: () => void): void {
  useEffect(() => {
    const handleShortcut = (rawEvent: Event): void => {
      // `keydown` 正常只会派发 KeyboardEvent；非键盘来源直接放行。
      if (!(rawEvent instanceof KeyboardEvent)) return;
      if (!isSearchShortcut(rawEvent)) return;
      rawEvent.preventDefault();
      onOpen();
    };
    const handleOpenRequest = (): void => {
      onOpen();
    };
    return installWindowListeners([
      { eventName: "keydown", handle: handleShortcut },
      { eventName: OPEN_GLOBAL_SEARCH_EVENT, handle: handleOpenRequest },
    ]);
  }, [onOpen]);
}

/** 派发"打开全局搜索"：顶栏按钮与其它入口共用这一个事件。 */
export function requestGlobalSearch(): void {
  window.dispatchEvent(new Event(OPEN_GLOBAL_SEARCH_EVENT));
}
