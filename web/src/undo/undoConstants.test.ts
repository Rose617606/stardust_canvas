/** `undoConstants` 的直测：平台判定与快捷键签的全部分支。
 *
 * Why 需要这一组：快捷键签由 `navigator.platform || navigator.userAgent` 决定，
 * 消费端测试只摸得到当前测试环境那一档；mac / windows / other / 无 navigator
 * 四个分支要靠这里逐个把 navigator 换形状来锁住。
 */

import { afterEach, describe, expect, it, vi } from "vitest";
import { resolveCanvasShortcutLabels } from "./undoConstants";

const MAC_UNDO_LABELS = ["⌘", "Z"];
const MAC_REDO_LABELS = ["⇧", "⌘", "Z"];
const DESKTOP_UNDO_LABELS = ["Ctrl", "Z"];
const DESKTOP_REDO_LABELS = ["Ctrl", "Shift", "Z"];

interface NavigatorStub {
  platform?: string;
  userAgent?: string;
}

function stubNavigator(value: NavigatorStub | undefined): void {
  vi.stubGlobal("navigator", value);
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("resolveCanvasShortcutLabels · 平台分支", () => {
  it("mac（platform=MacIntel）：⌘Z / ⇧⌘Z", () => {
    stubNavigator({ platform: "MacIntel", userAgent: "Mozilla/5.0 (Macintosh)" });

    expect(resolveCanvasShortcutLabels("undo")).toEqual(MAC_UNDO_LABELS);
    expect(resolveCanvasShortcutLabels("redo")).toEqual(MAC_REDO_LABELS);
  });

  it("windows（platform=Win32）：Ctrl Z / Ctrl Shift Z", () => {
    stubNavigator({ platform: "Win32", userAgent: "Mozilla/5.0 (Windows NT 10.0)" });

    expect(resolveCanvasShortcutLabels("undo")).toEqual(DESKTOP_UNDO_LABELS);
    expect(resolveCanvasShortcutLabels("redo")).toEqual(DESKTOP_REDO_LABELS);
  });

  it("other（platform=Linux）：与 windows 同档", () => {
    stubNavigator({
      platform: "Linux x86_64",
      userAgent: "Mozilla/5.0 (X11; Linux x86_64)",
    });

    expect(resolveCanvasShortcutLabels("undo")).toEqual(DESKTOP_UNDO_LABELS);
    expect(resolveCanvasShortcutLabels("redo")).toEqual(DESKTOP_REDO_LABELS);
  });

  it("platform 空串：回退到 userAgent（含 Mac → mac 签）", () => {
    stubNavigator({
      platform: "",
      userAgent: "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)",
    });

    expect(resolveCanvasShortcutLabels("undo")).toEqual(MAC_UNDO_LABELS);
    expect(resolveCanvasShortcutLabels("redo")).toEqual(MAC_REDO_LABELS);
  });

  it("navigator 不存在：不抛，按 other 档（Ctrl 签）", () => {
    stubNavigator(undefined);

    expect(() => resolveCanvasShortcutLabels("undo")).not.toThrow();
    expect(resolveCanvasShortcutLabels("undo")).toEqual(DESKTOP_UNDO_LABELS);
    expect(resolveCanvasShortcutLabels("redo")).toEqual(DESKTOP_REDO_LABELS);
  });
});
