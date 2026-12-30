/** `ShellPageFrame` 内容槽的**结构契约**。
 *
 * ## 为什么这条断言长得像"测实现"（它不是——它是 2026-10-12 复核岗逮到的那条阻断的牙）
 *
 * 包1 建壳后，**工作台的画布高度归零**：`CanvasView` 的根是
 * `relative min-h-0 flex-1 bg-background`（`web/src/canvas/CanvasView.tsx:548`）——
 * **`flex-1` 只在 flex 容器里算数**。包1 把它的父级从"flex 列的直接子项"换成了本件的
 * 内容槽，而内容槽当时是 `min-h-0 flex-1 overflow-auto`＝**display:block**
 * ⇒ `flex-1` 失效、高度落回 auto；ReactFlow 根是 `height:100%`，对 auto 高的父级解析成
 * auto ⇒ **画布 0 高**（工作台只剩一条 44px 页头，下面一片空白）。
 *
 * ★ 这一条**jsdom 永远看不见**（它不做布局）。所以这里的牙只能是**结构**的：
 * **内容槽必须是 flex 列**。它不是"实现细节的复述"，而是"画布能不能立起来"的**前置条件**
 * —— `flex` 一旦被拿掉，本件红；而真布局的正确性归**包 11 收口的真机走查**。
 *
 * 复核岗的静态复现读数（真产物 CSS ＋ 逐字类名 ＋ 真 Chromium 1440×900）：
 * 旧链 canvasRoot **848** / 新链（本件未修时）**0** / 加 `flex flex-col` 后 **804**。
 */

import { afterEach, describe, expect, it } from "vitest";
import { cleanup, render } from "@testing-library/react";

import { ShellPageFrame } from "./ShellPageFrame";

afterEach(cleanup);

describe("ShellPageFrame", () => {
  it("页头写着页名", () => {
    const { getByRole } = render(
      <ShellPageFrame pageId="assets" title="素材库" />,
    );
    expect(getByRole("heading", { level: 1 }).textContent).toBe("素材库");
  });

  it("★ 内容槽是 flex 列 —— 画布那类 `flex-1` 子件全靠这一条才立得起来", () => {
    const { container } = render(
      <ShellPageFrame pageId="workspace" title="工作台" />,
    );
    const slot = container.querySelector<HTMLElement>("section > div");
    expect(slot, "内容槽不见了").not.toBeNull();
    // 用 classList 逐 token 判，不用 `toContain("flex")`——`flex-1` 里也含 "flex"，
    // 那样写这条断言会永远绿（假牙）。
    expect(slot?.classList.contains("flex"), "内容槽不是 flex").toBe(true);
    expect(slot?.classList.contains("flex-col"), "内容槽不是列方向").toBe(true);
    expect(slot?.classList.contains("min-h-0"), "缺 min-h-0，子件撑不回来").toBe(true);
  });

  it("★ 页壳自己也得是 flex 列 —— 少了它，页头会被挤成竖条（真机实测 70×45）", () => {
    // ★ 这一条是 2026-10-12 窄复核**当场扫出来的洞**：结构断言只钉内容槽时，
    //   把 `<section>` 自己的 `flex-col` 摘掉 ⇒ **用例全绿，而真机布局真坏**
    //   （页头挤成 70×45 的左条、槽 top 98→53、槽/画布 787→832）。
    //   ⇒ "结构断言有天花板"这件事没法根治（jsdom 不做布局），但**这个具体的洞能堵**。
    const { container } = render(
      <ShellPageFrame pageId="workspace" title="工作台" />,
    );
    const shell = container.querySelector("section");
    expect(shell, "页壳不见了").not.toBeNull();
    expect(shell?.classList.contains("flex"), "页壳不是 flex").toBe(true);
    expect(shell?.classList.contains("flex-col"), "页壳不是列方向").toBe(true);
    expect(shell?.classList.contains("min-h-0"), "页壳缺 min-h-0").toBe(true);
  });
});
