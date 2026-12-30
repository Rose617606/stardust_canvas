/** 页面内定位通道（素材库页签）的契约。
 *
 * 为什么需要它：搜索面住在壳层，素材库页住在 `ShellContent`——从**别的页**点搜索结果时，
 * 次序是"先导航、再投递"，目标页要等 React 提交后才挂载 ⇒ 事件必然早于监听者。
 * 与 `search/canvasFocusChannel.ts` 同形：模块级 pending 槽 ＋ 挂载时消费。
 *
 * ★ 2026-10-23（用户拍板）：音色从模型台迁入素材库。
 * - 另一条通道（旧 `open-models-tab` 事件／`requestModelsTab`／`useModelsTabRequests`／
 *   `consumePendingModelsTab`）**整段从生产删除**——音色迁走后那条通道没有收件方，
 *   是死路（见 `shellFocusChannel.ts` 头注）。2026-10-27（P-307）模型台虽恢复两页签，
 *   但音色仍留素材库、旧通道不复活。本件删掉那一组用例，并补一条"死路不许还阳"的结构守卫。
 * - 新增 `openAssetsTab`（画布音频卡「管理音色」用）：**先导航、再投递**合成一步。
 * ★ 2026-10-28（P-309）：偏好页「记忆」小节撤除 ⇒ **偏好小节通道整段删除**；
 *   本件删掉那一组用例，并按同一口径补"死路不许还阳"的结构守卫。
 */

import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, renderHook } from "@testing-library/react";

import {
  ASSETS_PROJECT_ASSETS_TAB_ID,
  ASSETS_TAB_EVENT,
  ASSETS_VOICES_TAB_ID,
  consumePendingAssetsTab,
  openAssetsTab,
  requestAssetsTab,
  useAssetsTabRequests,
} from "./shellFocusChannel";

afterEach(() => {
  cleanup();
  // 槽是模块级状态：每条用例收尾清掉，别让上一条漏进下一条。
  consumePendingAssetsTab();
  // `openAssetsTab` 会改 hash（导航的副作用）；清掉，别漏进下一条。
  window.location.hash = "";
  vi.restoreAllMocks();
});

describe("资产页签通道（P-303 v3：页名由「素材库」改名「资产」）", () => {
  it("派发 ⇒ 已挂载的收件方收到（实时那条路）", () => {
    const received: string[] = [];
    renderHook(() => useAssetsTabRequests((tabId) => received.push(tabId)));

    requestAssetsTab(ASSETS_PROJECT_ASSETS_TAB_ID);
    expect(received).toEqual([ASSETS_PROJECT_ASSETS_TAB_ID]);
    expect(consumePendingAssetsTab()).toBeNull();
  });

  it("★ 先派发、后挂载 ⇒ 挂载这一刻消费挂起槽（从别的页点搜索结果的那条路）", () => {
    requestAssetsTab(ASSETS_PROJECT_ASSETS_TAB_ID);
    const received: string[] = [];
    renderHook(() => useAssetsTabRequests((tabId) => received.push(tabId)));
    expect(received).toEqual([ASSETS_PROJECT_ASSETS_TAB_ID]);
  });

  it("后到覆盖先到（连点两条结果时只认最后一条）", () => {
    requestAssetsTab("library");
    requestAssetsTab(ASSETS_PROJECT_ASSETS_TAB_ID);
    expect(consumePendingAssetsTab()).toBe(ASSETS_PROJECT_ASSETS_TAB_ID);
  });

  it("收到实时事件时清槽（下次挂载不重放旧请求）", () => {
    const received: string[] = [];
    renderHook(() => useAssetsTabRequests((tabId) => received.push(tabId)));
    requestAssetsTab(ASSETS_PROJECT_ASSETS_TAB_ID);
    expect(consumePendingAssetsTab()).toBeNull();
  });

  it("★ 音色页签走同一条通道（2026-10-23 从模型台改投素材库）", () => {
    // 搜索面「音色」结果与画布音频卡「管理音色」都投这一枚 id；通道本身不认页签白名单
    // （白名单在收件方），这里钉的是"它确实从这条门进"。
    const received: string[] = [];
    renderHook(() => useAssetsTabRequests((tabId) => received.push(tabId)));
    requestAssetsTab(ASSETS_VOICES_TAB_ID);
    expect(received).toEqual([ASSETS_VOICES_TAB_ID]);
    expect(ASSETS_VOICES_TAB_ID).not.toBe(ASSETS_PROJECT_ASSETS_TAB_ID);
  });

  it("★ 不可信明细先验再收：空串/非字符串 ⇒ 不派给收件方、console.error 不静默", () => {
    const errorSpy = vi.spyOn(console, "error").mockImplementation(() => undefined);
    const received: string[] = [];
    renderHook(() => useAssetsTabRequests((tabId) => received.push(tabId)));

    window.dispatchEvent(new CustomEvent(ASSETS_TAB_EVENT, { detail: "" }));
    window.dispatchEvent(new CustomEvent(ASSETS_TAB_EVENT, { detail: 42 }));
    expect(received).toEqual([]);
    expect(errorSpy).toHaveBeenCalledTimes(2);

    requestAssetsTab("");
    expect(errorSpy).toHaveBeenCalledTimes(3);
  });
});

describe("openAssetsTab（导航 ＋ 投递合成一步；画布音频卡「管理音色」）", () => {
  it("★ 从别的页调用 ⇒ hash 改到 #/assets，并把页签请求投进挂起槽", () => {
    window.location.hash = "#/canvas/n-alpha";
    openAssetsTab(ASSETS_VOICES_TAB_ID);
    expect(window.location.hash).toBe("#/assets");
    expect(consumePendingAssetsTab()).toBe(ASSETS_VOICES_TAB_ID);
  });

  it("★ 已在资产页 ⇒ 不重复改 hash，请求照投（实时监听接住）", () => {
    window.location.hash = "#/assets";
    const received: string[] = [];
    renderHook(() => useAssetsTabRequests((tabId) => received.push(tabId)));

    openAssetsTab(ASSETS_VOICES_TAB_ID);
    expect(window.location.hash).toBe("#/assets");
    // 已挂载的收件方当场收到（不是等下次挂载）。
    expect(received).toEqual([ASSETS_VOICES_TAB_ID]);
    expect(consumePendingAssetsTab()).toBeNull();
  });

  it("★ 空页签名 ⇒ console.error，不导航、不投递（外部输入先验再收）", () => {
    const errorSpy = vi.spyOn(console, "error").mockImplementation(() => undefined);
    window.location.hash = "#/canvas/n-alpha";

    openAssetsTab("   ");
    expect(errorSpy).toHaveBeenCalledWith(
      expect.stringContaining("空的资产页签名"),
      "   ",
    );
    expect(window.location.hash).toBe("#/canvas/n-alpha");
    expect(consumePendingAssetsTab()).toBeNull();
  });
});

describe("退役通道（模型台页签；2026-10-23 音色迁出后整段删除）", () => {
  it("★ 死路不许还阳：模型台通道的导出一个都不许回来", async () => {
    // 为什么：音色已不在模型台，旧通道没有收件方（P-307 恢复的是模型包／模型目录两页签，
    // 音色仍留素材库、不随本项回迁）；把通道留成"诱饵"会让下一次接线
    // 以为还有落脚点。生产件头注明写"整段删除"——这里钉住那条决定。
    const channel = (await import("./shellFocusChannel")) as Record<string, unknown>;
    for (const retired of [
      "requestModelsTab",
      "consumePendingModelsTab",
      "useModelsTabRequests",
      "MODELS_TAB_EVENT",
      "MODELS_VOICES_TAB_ID",
    ]) {
      expect(channel[retired], `${retired} 不该再存在`).toBeUndefined();
    }
  });

  it("★ 偏好小节通道同样不许还阳（P-309：记忆节撤除后没有收件方）", async () => {
    // 为什么：偏好页「记忆」小节已按用户拍板撤除（记忆归 agent 自治），搜索面记忆腿
    // 同步撤下；这条通道若留成"诱饵"，下一次接线会以为偏好页还收页内投递。
    const channel = (await import("./shellFocusChannel")) as Record<string, unknown>;
    for (const retired of [
      "requestPreferencesSection",
      "consumePendingPreferencesSection",
      "usePreferencesSectionRequests",
      "PREFERENCES_SECTION_EVENT",
      "PREFERENCES_MEMORY_SECTION_ID",
    ]) {
      expect(channel[retired], `${retired} 不该再存在`).toBeUndefined();
    }
  });
});
