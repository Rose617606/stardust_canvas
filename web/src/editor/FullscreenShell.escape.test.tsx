/**
 * P-44：编辑器内的 Escape 必须能关掉浮层（并且让 close 走 flush-and-close）。
 *
 * ## 这一条守什么
 *
 * `handlePanelKeyDown` 曾经对所有键（含 Escape）`stopPropagation`——早先就有的通配拦截，
 *，而 `useEscapeClose`挂在 **document 冒泡**上。
 * 两边一夹：**正在编辑器里打字时按 Escape 关不掉、防抖里的字也不 flush**
 * （最容易丢字的一格）。修法＝Escape 放行、其余键照旧吞。
 *
 * ## 判据
 *
 * 1. 面板内按 **Escape** ⇒ `onClose` 被调到（放行到 document 的 `useEscapeClose`）；
 * 2. 面板内按 **Backspace** ⇒ 事件**不出面板**（吞键那一半没被顺手改坏）；
 * 3. close 之后 flush 由 `TextFullscreen.handleClose` 的 flush-and-close 支负责
 *    （本文件只钉"关得掉"；flush 行为由 `TextFullscreen` 自己的用例守）。
 */

import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { FullscreenShell } from "./FullscreenShell";

function renderShell(onClose: () => void): HTMLElement {
  render(
    <FullscreenShell onClose={onClose}>
      <input data-testid="fullscreen-inside" />
    </FullscreenShell>,
  );
  return screen.getByTestId("fullscreen-inside");
}

describe("P-44 全屏壳键盘", () => {
  it("面板内按 Escape ⇒ 放行到 document，onClose 被调到", () => {
    const onClose = vi.fn();
    const inside = renderShell(onClose);

    fireEvent.keyDown(inside, { key: "Escape" });

    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("面板内按 Backspace ⇒ 事件不出面板（吞键照旧）", () => {
    const onClose = vi.fn();
    const inside = renderShell(onClose);
    const atDocument = vi.fn();
    document.addEventListener("keydown", atDocument);

    try {
      fireEvent.keyDown(inside, { key: "Backspace" });
    } finally {
      document.removeEventListener("keydown", atDocument);
    }

    expect(atDocument).not.toHaveBeenCalled();
    expect(onClose).not.toHaveBeenCalled();
  });
});

/** 补测（批次 10）：壳体结构契约——滚动分支、三个插槽、hideClose 缺省。 */
describe("FullscreenShell 结构契约（补测）", () => {
  it("editorOwnsScroll=false ⇒ 正文区自己给 overflow-y-auto", () => {
    render(
      <FullscreenShell onClose={() => undefined}>
        <span>正文</span>
      </FullscreenShell>,
    );
    const scrollRoot = document.querySelector('[data-diff-scroll-root="true"]');
    expect(scrollRoot, "正文区滚动根不在").not.toBeNull();
    expect(scrollRoot!.className).toBe("h-full flex-1 overflow-y-auto px-8 py-4");
  });

  it("editorOwnsScroll=true ⇒ 正文区改为 overflow-hidden，滚动归编辑器", () => {
    render(
      <FullscreenShell onClose={() => undefined} editorOwnsScroll>
        <span>正文</span>
      </FullscreenShell>,
    );
    const scrollRoot = document.querySelector('[data-diff-scroll-root="true"]');
    expect(scrollRoot, "正文区滚动根不在").not.toBeNull();
    expect(scrollRoot!.className).toBe("h-full min-w-0 flex-1 overflow-hidden py-0 pr-0 pl-8");
  });

  it("headerLeft / saveStatus / toolbarActions 三个插槽各自渲染", () => {
    render(
      <FullscreenShell
        onClose={() => undefined}
        headerLeft={<span data-testid="probe-header-left">左</span>}
        saveStatus={<span data-testid="probe-save-status">存</span>}
        toolbarActions={<span data-testid="probe-toolbar-actions">动</span>}
      >
        <span>正文</span>
      </FullscreenShell>,
    );
    expect(screen.getByTestId("probe-header-left")).toBeInTheDocument();
    expect(screen.getByTestId("probe-save-status")).toBeInTheDocument();
    expect(screen.getByTestId("probe-toolbar-actions")).toBeInTheDocument();
  });

  it("hideClose=false（缺省）⇒ 关闭钮在场，标记仍是 canvas-text-close", () => {
    render(
      <FullscreenShell onClose={() => undefined}>
        <span>正文</span>
      </FullscreenShell>,
    );
    const closeButton = screen.getByTitle("关闭");
    expect(closeButton).toBeInTheDocument();
    expect(closeButton).toHaveAttribute("data-action-ui-id", "canvas-text-close");
  });
});
