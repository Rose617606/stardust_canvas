import { renderHook } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { useCanvasShortcutGuard } from "./useCanvasShortcutGuard";

// 夹具装的是"一个跟 React Flow 同款的 document 冒泡监听器"（传输面：`useKeyPress`
// 在 `defaultDoc = document` 上 `addEventListener('keydown', downHandler)`，
// `@xyflow/react/dist/esm/index.js:471` + `:400`），**不装被测的 guard 本身**。

function mountCanvasListener(
  target: EventTarget = document,
): { calls: KeyboardEvent[]; dispose: () => void } {
  const calls: KeyboardEvent[] = [];
  // `EventTarget.addEventListener` 收的是 `(evt: Event) => void`（逆变：形参不能用更窄的类型），
  // 所以这里收 Event 再窄化。
  const handler = (event: Event): void => {
    if (event instanceof KeyboardEvent) calls.push(event);
  };
  target.addEventListener("keydown", handler);
  return { calls, dispose: () => target.removeEventListener("keydown", handler) };
}

function pressKey(init: KeyboardEventInit, target: EventTarget = document.body): KeyboardEvent {
  const event = new KeyboardEvent("keydown", { bubbles: true, cancelable: true, ...init });
  target.dispatchEvent(event);
  return event;
}

afterEach(() => {
  document.body.innerHTML = "";
});

describe("useCanvasShortcutGuard", () => {
  it("挂上之后，焦点不在输入里时 Backspace 到不了画布（牙齿：去掉捕获期那对 " +
    "stopPropagation/stopImmediatePropagation，这条就红）", () => {
    const canvas = mountCanvasListener();
    const { unmount } = renderHook(() => useCanvasShortcutGuard());

    pressKey({ key: "Backspace" });
    pressKey({ key: "Delete" });

    expect(canvas.calls).toHaveLength(0);
    unmount();
    // 卸载后同一个按键又到得了——证明"挡住"这个结论是 guard 在起作用，不是 jsdom 的默认行为
    pressKey({ key: "Backspace" });
    expect(canvas.calls).toHaveLength(1);
    canvas.dispose();
  });

  it("★ 壳上按 Backspace 要 `preventDefault`（处境不同：浏览器里那一按的默认动作是" +
    "「后退」——`stopPropagation` 拦不住，只有 preventDefault 拦得住）", () => {
    const { unmount } = renderHook(() => useCanvasShortcutGuard());

    // 不在输入里：默认动作必须被掐掉
    expect(pressKey({ key: "Backspace" }).defaultPrevented).toBe(true);
    expect(pressKey({ key: "Delete" }).defaultPrevented).toBe(true);

    unmount();
    // 没挂 guard 时没人掐——证明上面那两条是 guard 的功劳
    expect(pressKey({ key: "Backspace" }).defaultPrevented).toBe(false);
  });

  it("焦点在真输入里时放行（否则编辑器里根本打不出字），**且不掐默认动作**", () => {
    const canvas = mountCanvasListener();
    const textarea = document.createElement("textarea");
    document.body.appendChild(textarea);
    renderHook(() => useCanvasShortcutGuard());

    const event = pressKey({ key: "Backspace" }, textarea);

    expect(canvas.calls).toHaveLength(1);
    // ★ 牙齿：把 preventDefault 挪到 isInEditor 判断之前，这条就红——
    // 而它一红就意味着编辑器里按退格删不掉字。
    expect(event.defaultPrevented).toBe(false);
    canvas.dispose();
  });

  it("contenteditable（CodeMirror 的 .cm-content 就是它）同样放行", () => {
    const canvas = mountCanvasListener();
    const editable = document.createElement("div");
    // jsdom 不实现 contenteditable 的语义，但 `isContentEditable` 会看这个属性。
    editable.setAttribute("contenteditable", "true");
    Object.defineProperty(editable, "isContentEditable", { value: true });
    document.body.appendChild(editable);
    renderHook(() => useCanvasShortcutGuard());

    pressKey({ key: "Backspace" }, editable);

    expect(canvas.calls).toHaveLength(1);
    canvas.dispose();
  });

  it("meta/ctrl 组合键不再往 window 冒（React Flow 的 multiSelectionKeyCode 就挂在 window 上，" +
    "`@xyflow/react/dist/esm/index.js:1249`），Escape 放过（Escape 要留给关闭）", () => {
    // Why 探针挂在 window 而不是 document：guard 的 `shortcutBubble` 是 **document 冒泡**期
    // 的 `stopPropagation`——它断的是"继续向上到祖先"这一跳。同一节点上先注册的监听器
    // （React Flow 自己那个 document 监听器）它断不了，那是同一个 `deleteKeyCapture`
    // （捕获期 + stopImmediatePropagation）负责的那一格。
    const windowListener = mountCanvasListener(window);
    renderHook(() => useCanvasShortcutGuard());

    pressKey({ key: "z", ctrlKey: true });
    expect(windowListener.calls).toHaveLength(0);

    pressKey({ key: "Escape" });
    expect(windowListener.calls).toHaveLength(1);
    windowListener.dispose();
  });

  it("enabled=false 时什么都不挡", () => {
    const canvas = mountCanvasListener();
    const windowListener = mountCanvasListener(window);
    renderHook(() => useCanvasShortcutGuard(false));

    pressKey({ key: "Backspace" });
    pressKey({ key: "z", ctrlKey: true });

    // 两个键都一路冒到 window（document 是 window 的子节点，两层都看得见）
    expect(canvas.calls).toHaveLength(2);
    expect(windowListener.calls).toHaveLength(2);
    canvas.dispose();
    windowListener.dispose();
  });

  it("夹具自检：没有 guard 时 Backspace 本来就会到画布", () => {
    const canvas = mountCanvasListener();
    pressKey({ key: "Backspace" });
    expect(canvas.calls).toHaveLength(1);
    canvas.dispose();
    vi.restoreAllMocks();
  });

  it("★ enabled 的 falsy 语义：false/null/0 都不挂监听；undefined 走默认 true 会挂", () => {
    const falsyValues: Array<boolean> = [
      false,
      null as unknown as boolean,
      0 as unknown as boolean,
    ];
    for (const falsyEnabled of falsyValues) {
      const canvas = mountCanvasListener();
      const { unmount } = renderHook(() => useCanvasShortcutGuard(falsyEnabled));
      pressKey({ key: "Backspace" });
      // 没挂 guard：按键一路冒到 document，说明任意 falsy 都被当成停用。
      expect(canvas.calls).toHaveLength(1);
      unmount();
      canvas.dispose();
    }

    // undefined 走默认参数 true：挂监听，Backspace 被捕获期截停。
    const canvas = mountCanvasListener();
    const { unmount } = renderHook(() => useCanvasShortcutGuard(undefined));
    pressKey({ key: "Backspace" });
    expect(canvas.calls).toHaveLength(0);
    unmount();
    canvas.dispose();
  });

  it("★ copy/cut/paste 捕获：非输入态到不了 document 冒泡监听，输入态放行", () => {
    const clipboardTypes = ["copy", "cut", "paste"] as const;
    const received: Event[] = [];
    const bubbleListener = (event: Event): void => {
      received.push(event);
    };
    for (const type of clipboardTypes) {
      document.addEventListener(type, bubbleListener);
    }
    const { unmount } = renderHook(() => useCanvasShortcutGuard());

    for (const type of clipboardTypes) {
      document.body.dispatchEvent(new Event(type, { bubbles: true, cancelable: true }));
    }
    expect(received).toHaveLength(0);

    const textarea = document.createElement("textarea");
    document.body.appendChild(textarea);
    for (const type of clipboardTypes) {
      textarea.dispatchEvent(new Event(type, { bubbles: true, cancelable: true }));
    }
    expect(received).toHaveLength(3);

    const editable = document.createElement("div");
    editable.setAttribute("contenteditable", "true");
    Object.defineProperty(editable, "isContentEditable", { value: true });
    document.body.appendChild(editable);
    editable.dispatchEvent(new Event("copy", { bubbles: true, cancelable: true }));
    expect(received).toHaveLength(4);

    unmount();
    for (const type of clipboardTypes) {
      document.removeEventListener(type, bubbleListener);
    }
  });

  it("★ Shift+Digit1 不再冒到 window；Escape 放行", () => {
    const windowListener = mountCanvasListener(window);
    const { unmount } = renderHook(() => useCanvasShortcutGuard());

    pressKey({ key: "1", code: "Digit1", shiftKey: true });
    expect(windowListener.calls).toHaveLength(0);

    pressKey({ key: "Escape" });
    expect(windowListener.calls).toHaveLength(1);

    unmount();
    windowListener.dispose();
  });

  it("★ enabled 实时切换：true→false 不再挡，切回 true 恢复挡", () => {
    const canvas = mountCanvasListener();
    const { rerender, unmount } = renderHook(
      ({ enabled }: { enabled: boolean }) => useCanvasShortcutGuard(enabled),
      { initialProps: { enabled: true } },
    );

    pressKey({ key: "Backspace" });
    expect(canvas.calls).toHaveLength(0);

    rerender({ enabled: false });
    pressKey({ key: "Backspace" });
    expect(canvas.calls).toHaveLength(1);

    rerender({ enabled: true });
    pressKey({ key: "Backspace" });
    expect(canvas.calls).toHaveLength(1);

    unmount();
    canvas.dispose();
  });

  it("★ 卸载后剪贴板监听移除：copy 能冒到 window", () => {
    const received: Event[] = [];
    const windowListener = (event: Event): void => {
      received.push(event);
    };
    window.addEventListener("copy", windowListener);

    const { unmount } = renderHook(() => useCanvasShortcutGuard());
    document.body.dispatchEvent(new Event("copy", { bubbles: true, cancelable: true }));
    expect(received).toHaveLength(0);

    unmount();
    document.body.dispatchEvent(new Event("copy", { bubbles: true, cancelable: true }));
    expect(received).toHaveLength(1);

    window.removeEventListener("copy", windowListener);
  });
});
