/**
 * `useDialogFocusTrap` 的直接单测（U8；P-121 后的共用 hook）。
 *
 * 口径：三个自绘对话框（MoveObjectDialog／ProjectsPanel 新建框／FullscreenShell）共用
 * 这一份「初始聚焦／Tab 环回／卸载返还／可选 Escape」。组件级用例只压端点两跳，
 * 这里把 hook 的 10 个分支逐条钉住——分支错了，三个壳会一起错。
 */

import { fireEvent, render, screen } from "@testing-library/react";
import { useState } from "react";
import { describe, expect, it, vi } from "vitest";

import {
  findFocusableElements,
  isFocusableElement,
  useDialogFocusTrap,
  type DialogFocusTrapOptions,
} from "./useDialogFocusTrap";

function TrapDialog({
  options,
  empty = false,
}: {
  options?: DialogFocusTrapOptions;
  empty?: boolean;
}) {
  const { dialogRef, handleKeyDown } = useDialogFocusTrap(options);
  return (
    <div
      ref={dialogRef}
      role="dialog"
      aria-label="测试对话框"
      tabIndex={-1}
      data-testid="dialog"
      onKeyDown={handleKeyDown}
    >
      {empty ? null : (
        <>
          <button data-testid="first" type="button">
            第一
          </button>
          <button data-testid="last" type="button">
            最后
          </button>
        </>
      )}
    </div>
  );
}

/** 触发钮 → 条件挂载对话框：用于「打开前焦点」与「卸载返还」两族。 */
function TriggerHarness({ options }: { options?: DialogFocusTrapOptions }) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button data-testid="trigger" type="button" onClick={() => setOpen(true)}>
        打开
      </button>
      {open ? (
        <>
          <TrapDialog options={options} />
          {/* 关闭钮放在 dialog 外：只关条件挂载的 dialog，不卸载触发钮。 */}
          <button data-testid="close" type="button" onClick={() => setOpen(false)}>
            关
          </button>
        </>
      ) : null}
    </>
  );
}

describe("useDialogFocusTrap · 初始聚焦", () => {
  it("首个可聚焦元素；initialFocus 可覆盖", () => {
    const { unmount } = render(<TrapDialog />);
    expect(document.activeElement).toBe(screen.getByTestId("first"));
    unmount();

    render(
      <TrapDialog options={{ initialFocus: () => screen.getByTestId("last") }} />,
    );
    expect(document.activeElement).toBe(screen.getByTestId("last"));
  });

  it("active 由 false 切 true 才聚焦（并重新记录打开前焦点）", () => {
    const { rerender } = render(<TrapDialog options={{ active: false }} />);
    expect(document.activeElement).not.toBe(screen.getByTestId("first"));

    rerender(<TrapDialog options={{ active: true }} />);

    expect(document.activeElement).toBe(screen.getByTestId("first"));
  });
});

describe("useDialogFocusTrap · Tab 环回", () => {
  it("末个 Tab → 首个；首个 Shift+Tab → 末个（首尾闭环）", () => {
    render(<TrapDialog />);
    const first = screen.getByTestId("first");
    const last = screen.getByTestId("last");

    last.focus();
    const tabNotPrevented = fireEvent.keyDown(last, { key: "Tab" });
    expect(tabNotPrevented).toBe(false);
    expect(document.activeElement).toBe(first);

    first.focus();
    const shiftNotPrevented = fireEvent.keyDown(first, { key: "Tab", shiftKey: true });
    expect(shiftNotPrevented).toBe(false);
    expect(document.activeElement).toBe(last);
  });

  it("空可聚焦集合 ⇒ preventDefault 并把焦点落到 dialog 根", () => {
    render(<TrapDialog empty />);
    const dialog = screen.getByTestId("dialog");
    expect(document.activeElement).toBe(dialog);

    const notPrevented = fireEvent.keyDown(dialog, { key: "Tab" });
    expect(notPrevented).toBe(false);
    expect(document.activeElement).toBe(dialog);
  });

  it("焦点在框外 ⇒ Tab 拉回首个；Shift+Tab 拉回末个", () => {
    render(
      <>
        <button data-testid="outside" type="button">
          外面
        </button>
        <TrapDialog />
      </>,
    );
    const dialog = screen.getByTestId("dialog");
    const outside = screen.getByTestId("outside");

    outside.focus();
    const forward = fireEvent.keyDown(dialog, { key: "Tab" });
    expect(forward).toBe(false);
    expect(document.activeElement).toBe(screen.getByTestId("first"));

    outside.focus();
    const backward = fireEvent.keyDown(dialog, { key: "Tab", shiftKey: true });
    expect(backward).toBe(false);
    expect(document.activeElement).toBe(screen.getByTestId("last"));
  });

  it("子控件已 preventDefault（CodeMirror indentWithTab）⇒ 陷阱放行", () => {
    render(
      <TrapDialog
        options={{}}
      />,
    );
    // 用一个自带 preventDefault 的子钮模拟编辑面：焦点不动，且不是陷阱改的。
    const last = screen.getByTestId("last");
    last.addEventListener("keydown", (event) => event.preventDefault(), { once: true });
    last.focus();

    const notPrevented = fireEvent.keyDown(last, { key: "Tab" });

    expect(notPrevented).toBe(false);
    expect(document.activeElement).toBe(last);
  });
});

describe("useDialogFocusTrap · Escape", () => {
  it("给了 onEscape ⇒ 消费事件（preventDefault＋stopPropagation）并回调", () => {
    const onEscape = vi.fn();
    const parentKeyDown = vi.fn();
    render(
      <div onKeyDown={parentKeyDown}>
        <TrapDialog options={{ onEscape }} />
      </div>,
    );
    const first = screen.getByTestId("first");
    first.focus();

    const notPrevented = fireEvent.keyDown(first, { key: "Escape" });

    expect(notPrevented).toBe(false);
    expect(onEscape).toHaveBeenCalledTimes(1);
    expect(parentKeyDown).not.toHaveBeenCalled();
    expect(document.activeElement).toBe(first);
  });

  it("没给 onEscape ⇒ 放行给别处（不回调、不拦冒泡）", () => {
    const parentKeyDown = vi.fn();
    render(
      <div onKeyDown={parentKeyDown}>
        <TrapDialog />
      </div>,
    );
    const first = screen.getByTestId("first");
    first.focus();

    const notPrevented = fireEvent.keyDown(first, { key: "Escape" });

    expect(notPrevented).toBe(true);
    expect(parentKeyDown).toHaveBeenCalledTimes(1);
  });
});

describe("useDialogFocusTrap · 卸载返还", () => {
  it("关闭（卸载 dialog）⇒ 焦点回打开前元素", () => {
    render(<TriggerHarness />);
    const trigger = screen.getByTestId("trigger");
    trigger.focus();
    fireEvent.click(trigger);
    const first = screen.getByTestId("first");
    expect(document.activeElement).toBe(first);

    fireEvent.click(screen.getByTestId("close"));

    expect(document.activeElement).toBe(trigger);
  });

  it("restoreFocus:false ⇒ 不返还", () => {
    render(<TriggerHarness options={{ restoreFocus: false }} />);
    const trigger = screen.getByTestId("trigger");
    trigger.focus();
    fireEvent.click(trigger);

    fireEvent.click(screen.getByTestId("close"));

    expect(document.activeElement).not.toBe(trigger);
  });

  it("打开前元素已卸载 ⇒ 不抛错、不聚焦已断开的节点", () => {
    // 触发钮放在 React 树外：手动 remove 它不会让 React 再去删一个已经不存在的子节点。
    const detachedTrigger = document.createElement("button");
    detachedTrigger.dataset.testid = "detached-trigger";
    document.body.appendChild(detachedTrigger);
    detachedTrigger.focus();

    const { rerender } = render(<TrapDialog options={{ active: true }} />);
    detachedTrigger.remove();

    expect(() =>
      rerender(<TrapDialog options={{ active: false }} />),
    ).not.toThrow();
    expect(document.activeElement).not.toBe(detachedTrigger);
  });

  it("焦点已被用户移到框外 ⇒ 不抢回", () => {
    render(
      <>
        <TriggerHarness />
        <button data-testid="outside" type="button">
          外面
        </button>
      </>,
    );
    const trigger = screen.getByTestId("trigger");
    trigger.focus();
    fireEvent.click(trigger);
    const outside = screen.getByTestId("outside");
    outside.focus();

    fireEvent.click(screen.getByTestId("close"));

    expect(document.activeElement).toBe(outside);
  });
});

describe("可聚焦选择器", () => {
  it("disabled／tabindex=-1 不进环；contenteditable 与链接进环", () => {
    const { container } = render(
      <div>
        <button disabled>禁用</button>
        <button data-testid="enabled">可用</button>
        <div tabIndex={-1} data-testid="minus-one">
          −1
        </div>
        <div contentEditable data-testid="editable">
          编辑
        </div>
        <a href="#x" data-testid="link">
          链接
        </a>
      </div>,
    );

    const focusable = findFocusableElements(container.firstElementChild as HTMLElement);
    expect(focusable.map((element) => element.getAttribute("data-testid"))).toEqual([
      "enabled",
      "editable",
      "link",
    ]);
    expect(isFocusableElement(screen.getByTestId("enabled"))).toBe(true);
    expect(isFocusableElement(screen.getByTestId("minus-one"))).toBe(false);
  });
});
