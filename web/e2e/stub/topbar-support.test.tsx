/**
 * 哨兵 · T-02 顶栏「支持」（说明／更新日志／联系）—— 桩层（vitest ＋ jsdom）
 *
 * 台账：任务链台账（表B）T-02；现状「部分」（更新日志只有读没有写——不在本哨兵射程）。
 *
 * 三断言（桩层形态）：
 *   ① 点得到   —— 支持 trigger 在 DOM 上、键盘可达（Enter 展开菜单）
 *   ② 请求对   —— N/A：本链纯前端（菜单与面板不发生后端请求）；整页挂载的画布 GET
 *                由 mock 后端兜底，不作本链断言
 *   ③ 结果可见 —— 菜单三项出现；点「使用说明」⇒ 顶栏实例面板 data-open 出现
 *
 * 覆盖面：菜单展开链 ＋「使用说明」面板打开链（顶栏实例 `shortcuts.panel.topbar`）。
 * 不覆盖面：联系方式**配置态**分支（默认未配＝本哨兵只测未配态）；「更新日志」面板；
 *           真机可达（真布局）——归真机层哨兵（jsdom 不做布局）。
 * 依据：《记录-20-auto-哨兵判据对照表》v1。
 * 有牙：已演练（2026-10-16）——阴性对照：触发键 Enter→x、同款断言 **2/2 必红**，
 *       证据＝E 盘《桩层-对照-触发失效必红.txt》。
 */
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, waitFor } from "@testing-library/react";
import App from "@/App";
import { byAnchor } from "../helpers/anchors";
import { EMPTY_CANVAS_BODY, installMockBackend } from "../helpers/stubEnv";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

/** 起整页（集成层形态）：画布读走空画布；其余请求未命中会回 404（不静默）。 */
function bootApp() {
  const backend = installMockBackend([
    { method: "GET", path: "/api/canvas", respond: EMPTY_CANVAS_BODY },
  ]);
  render(<App />);
  return backend;
}

describe("哨兵 T-02 · 顶栏支持", () => {
  it("①③ 展开菜单 ⇒ 三项齐；联系方式（未配置）是诚实控件", async () => {
    bootApp();
    // 键盘触发（Enter）＝与既有测试同款（避 jsdom 下 Radix 的 pointer 差异）。
    fireEvent.keyDown(byAnchor("topbar.support-trigger"), { key: "Enter" });
    await waitFor(() => expect(document.querySelector('[data-action-ui-id="topbar.support-help"]')).not.toBeNull());
    expect(document.querySelector('[data-action-ui-id="topbar.support-changelog"]')).not.toBeNull();
    // 未配联系方式 ⇒ 不可点（aria-disabled＋文案），不是「点了没反应」的假钮。
    const contact = byAnchor("topbar.support-contact");
    expect(contact.getAttribute("aria-disabled")).not.toBeNull();
  });

  it("③ 点「使用说明」⇒ 顶栏实例面板展开（data-open）", async () => {
    bootApp();
    fireEvent.keyDown(byAnchor("topbar.support-trigger"), { key: "Enter" });
    await waitFor(() => expect(document.querySelector('[data-action-ui-id="topbar.support-help"]')).not.toBeNull());
    fireEvent.click(byAnchor("topbar.support-help"));
    await waitFor(() => {
      const panel = byAnchor("shortcuts.panel.topbar");
      expect(panel.getAttribute("data-open")).not.toBeNull();
    });
  });
});
