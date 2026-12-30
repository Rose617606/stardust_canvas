/** 主题偏好（亮/暗）的行为契约（P-310，2026-10-27）。
 *
 * 钉五件事：
 * ① 只有亮/暗两档，缺省亮色；
 * ② 存储里的坏值/空值/读写抛错**不许穿出去**——读回落缺省、写入记日志；
 * ③ `applyThemeMode` 只写 `documentElement.dataset.theme`（样式归 CSS，JS 不碰颜色）；
 * ④ `setThemeMode` 三件事一次做完：落盘、上屏、派同窗事件；
 * ⑤ 事件名与存储键是常量（别处引用同一份，不手抄字符串）。
 *
 * ★ 为什么不用 `prefers-color-scheme`：主题是**用户显式选择**，不是跟随系统；
 *   选择要能记住（验收：主题生效并记住），系统偏好只作缺省时的初始值也不做——
 *   本仓现有主题契约是浅色缺省，跟随系统会引入第三种状态。
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  DEFAULT_THEME_MODE,
  THEME_CHANGE_EVENT,
  THEME_MODES,
  THEME_STORAGE_KEY,
  applyThemeMode,
  isThemeMode,
  readStoredThemeMode,
  setThemeMode,
  storeThemeMode,
  type StorageLike,
} from "./themePreference";

beforeEach(() => {
  window.localStorage.clear();
  delete document.documentElement.dataset.theme;
});

afterEach(() => {
  window.localStorage.clear();
  delete document.documentElement.dataset.theme;
  vi.restoreAllMocks();
});

function throwingStorage(): StorageLike {
  return {
    getItem: () => {
      throw new Error("storage blocked");
    },
    setItem: () => {
      throw new Error("storage full");
    },
  };
}

describe("themePreference", () => {
  it("只有亮/暗两档，缺省亮色", () => {
    expect(THEME_MODES).toEqual(["light", "dark"]);
    expect(DEFAULT_THEME_MODE).toBe("light");
    expect(THEME_STORAGE_KEY).toBe("stardust.theme");
    expect(THEME_CHANGE_EVENT).toBe("stardust:theme-change");
  });

  it("isThemeMode 只认两档（外部值先校验）", () => {
    expect(isThemeMode("light")).toBe(true);
    expect(isThemeMode("dark")).toBe(true);
    for (const bad of ["", "sepia", null, undefined, 1, {}, []]) {
      expect(isThemeMode(bad), String(bad)).toBe(false);
    }
  });

  it("读：空值/坏值一律回缺省亮色", () => {
    expect(readStoredThemeMode(window.localStorage)).toBe("light");
    window.localStorage.setItem(THEME_STORAGE_KEY, "sepia");
    expect(readStoredThemeMode(window.localStorage)).toBe("light");
    window.localStorage.setItem(THEME_STORAGE_KEY, "dark");
    expect(readStoredThemeMode(window.localStorage)).toBe("dark");
  });

  it("读：存储抛错时降级缺省并记日志（不白屏）", () => {
    const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
    expect(readStoredThemeMode(throwingStorage())).toBe("light");
    expect(warn).toHaveBeenCalled();
  });

  it("写：正常落盘；存储抛错时记日志但不抛", () => {
    storeThemeMode("dark", window.localStorage);
    expect(window.localStorage.getItem(THEME_STORAGE_KEY)).toBe("dark");

    const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
    expect(() => storeThemeMode("light", throwingStorage())).not.toThrow();
    expect(warn).toHaveBeenCalled();
  });

  it("applyThemeMode 只写 data-theme（颜色值归 CSS token）", () => {
    applyThemeMode("dark");
    expect(document.documentElement.dataset.theme).toBe("dark");
    applyThemeMode("light");
    expect(document.documentElement.dataset.theme).toBe("light");
  });

  it("setThemeMode 一次做完：落盘＋上屏＋派同窗事件", () => {
    const received: unknown[] = [];
    const listener = (event: Event): void => {
      received.push((event as CustomEvent<unknown>).detail);
    };
    window.addEventListener(THEME_CHANGE_EVENT, listener);
    try {
      setThemeMode("dark");
    } finally {
      window.removeEventListener(THEME_CHANGE_EVENT, listener);
    }
    expect(window.localStorage.getItem(THEME_STORAGE_KEY)).toBe("dark");
    expect(document.documentElement.dataset.theme).toBe("dark");
    expect(received).toEqual(["dark"]);
  });
});
