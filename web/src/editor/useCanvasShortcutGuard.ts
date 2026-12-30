/** 编辑态下的画布快捷键闸：把会误伤画布的按键截在画布的监听器之前。
 *
 * 画布视图的删除键处理挂在 document 的冒泡阶段，而且只对真输入控件让路；焦点一旦
 * 落在全屏壳的标题栏或空白处，按一下 Backspace 就会删掉背后的节点。这里的对策是
 * 在捕获阶段先把 Delete/Backspace 吃掉——捕获比 document 上的冒泡监听早一步。
 *
 * 四条要点：
 *
 * 1. 删除键在捕获阶段连同 `stopImmediatePropagation` 一起截停——它同时阻断冒泡与
 *    同一节点上后注册的监听器，只停冒泡挡不住后者。
 * 2. 焦点落在真输入（INPUT/TEXTAREA/contenteditable）里一律放行，否则编辑器里
 *    根本打不出字。
 * 3. 删除键还要 `preventDefault`：浏览器把 Backspace 当作「后退」的默认动作，
 *    传播层面的拦截管不到默认动作，不掐掉它整个页面就会退走。
 * 4. document 冒泡阶段拦住带 meta/ctrl 的画布快捷键与 Shift+Digit1，阻止它们继续
 *    冒到 window 上触发画布的全局处理；Escape 放行，留给「关闭」。
 *
 * 剪贴板的 copy/cut/paste 同样在捕获阶段截停、同样给真输入放行，避免画布级的
 * 剪贴板处理介入编辑器。
 *
 * 本 hook 只截键盘与剪贴板；编辑期间画布的鼠标框选/滚动不在本闸范围，仍可能被触发。
 */

import { useEffect } from "react";

const INPUT_TAG_NAME = "INPUT";
const TEXTAREA_TAG_NAME = "TEXTAREA";

const KEY_BACKSPACE = "Backspace";
const KEY_DELETE = "Delete";
const KEY_ESCAPE = "Escape";
const CODE_DIGIT_ONE = "Digit1";

/** 画布会拿来删节点的按键；编辑态下必须由本闸截停。 */
const NODE_DELETION_KEYS: ReadonlySet<string> = new Set([KEY_BACKSPACE, KEY_DELETE]);

/** 焦点是否落在可以正常输入文字的地方（真输入控件或 contenteditable）。 */
function isTextEntryTarget(target: EventTarget | null): boolean {
  const element = target instanceof HTMLElement ? target : null;
  if (element === null) {
    return false;
  }
  if (element.isContentEditable) {
    return true;
  }
  const tagName = element.tagName;
  return tagName === INPUT_TAG_NAME || tagName === TEXTAREA_TAG_NAME;
}

/** 删除键的最终处置：掐掉默认动作（浏览器后退），并阻断冒泡与同节点后续监听器。 */
function haltDeletionKey(event: KeyboardEvent): void {
  event.preventDefault();
  event.stopImmediatePropagation();
}

/** 捕获阶段：非输入态下把删除类按键完全截停，画布收不到这一下。 */
function blockNodeDeletionKeys(event: KeyboardEvent): void {
  const shouldHalt = NODE_DELETION_KEYS.has(event.key) && !isTextEntryTarget(event.target);
  if (!shouldHalt) {
    return;
  }
  haltDeletionKey(event);
}

/** 冒泡阶段：画布的全局快捷键不再向上冒；Escape 留给「关闭」。 */
function blockCanvasShortcutBubbling(event: KeyboardEvent): void {
  if (event.key === KEY_ESCAPE) {
    return;
  }
  const hasCommandModifier = event.metaKey || event.ctrlKey;
  const isShiftDigitOne = event.shiftKey && event.code === CODE_DIGIT_ONE;
  if (!hasCommandModifier && !isShiftDigitOne) {
    return;
  }
  event.cancelBubble = true;
}

/** 捕获阶段：非输入态下不让剪贴板事件落进画布的监听器。 */
function blockClipboardCapture(event: Event): void {
  if (isTextEntryTarget(event.target)) {
    return;
  }
  event.cancelBubble = true;
}

/** 一条 document 级监听登记：事件名、处理器与阶段绑在一起。 */
type DocumentBinding =
  | {
      readonly eventName: "keydown";
      readonly handler: (event: KeyboardEvent) => void;
      readonly capture: boolean;
    }
  | {
      readonly eventName: "copy" | "cut" | "paste";
      readonly handler: (event: Event) => void;
      readonly capture: boolean;
    };

/** 本闸的全部监听：键盘两条（捕获 + 冒泡）与剪贴板三条（捕获）。 */
const DOCUMENT_BINDINGS: readonly DocumentBinding[] = [
  { eventName: "keydown", handler: blockNodeDeletionKeys, capture: true },
  { eventName: "keydown", handler: blockCanvasShortcutBubbling, capture: false },
  { eventName: "copy", handler: blockClipboardCapture, capture: true },
  { eventName: "cut", handler: blockClipboardCapture, capture: true },
  { eventName: "paste", handler: blockClipboardCapture, capture: true },
];

/** 按登记表挂一条监听；返回只拆这一对的卸载函数。 */
function attachDocumentBinding(binding: DocumentBinding): () => void {
  if (binding.eventName === "keydown") {
    document.addEventListener("keydown", binding.handler, binding.capture);
    return () => document.removeEventListener("keydown", binding.handler, binding.capture);
  }
  const clipKind = binding.eventName;
  document.addEventListener(clipKind, binding.handler, binding.capture);
  return () => document.removeEventListener(clipKind, binding.handler, binding.capture);
}

export function useCanvasShortcutGuard(enabled = true): void {
  useEffect(() => {
    const shouldBind = Boolean(enabled);
    if (!shouldBind) {
      return;
    }
    const detachAll = DOCUMENT_BINDINGS.map((binding) => attachDocumentBinding(binding));
    return () => {
      for (const detach of detachAll) detach();
    };
  }, [enabled]);
}
