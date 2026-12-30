/** 「外观」小节的行为契约（P-310）：主题亮/暗、即时生效、本机记住。
 *
 * 钉四件事：
 * ① 首屏按存储值上屏（默认亮色）；
 * ② 点暗色 ⇒ `documentElement.dataset.theme=dark` ＋ localStorage 落盘 ＋ 选中态翻转；
 * ③ 点回亮色同样即时生效；
 * ④ 坏存储值不炸——首屏亮色。
 *
 * ★ 这一件**不证**颜色好不好看（jsdom 不做布局/不解析 CSS）：真机截图归真机栏。
 */

import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";

import { THEME_STORAGE_KEY } from "./themePreference";
import { ThemePreferencePanel } from "./ThemePreferencePanel";

beforeEach(() => {
  window.localStorage.clear();
  delete document.documentElement.dataset.theme;
});

afterEach(() => {
  cleanup();
  window.localStorage.clear();
  delete document.documentElement.dataset.theme;
});

describe("ThemePreferencePanel", () => {
  it("首屏默认亮色：上屏 data-theme=light，状态行与选中态一致", async () => {
    render(<ThemePreferencePanel />);

    await waitFor(() => expect(document.documentElement.dataset.theme).toBe("light"));
    expect(screen.getByTestId("preferences-theme-light")).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByTestId("preferences-theme-dark")).toHaveAttribute("aria-pressed", "false");
    expect(screen.getByTestId("preferences-theme-status")).toHaveTextContent("当前：亮色");
  });

  it("点暗色：即时上屏、落盘、选中态翻转", async () => {
    render(<ThemePreferencePanel />);
    await waitFor(() => expect(document.documentElement.dataset.theme).toBe("light"));

    fireEvent.click(screen.getByTestId("preferences-theme-dark"));

    await waitFor(() => expect(document.documentElement.dataset.theme).toBe("dark"));
    expect(window.localStorage.getItem(THEME_STORAGE_KEY)).toBe("dark");
    expect(screen.getByTestId("preferences-theme-dark")).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByTestId("preferences-theme-light")).toHaveAttribute("aria-pressed", "false");
    expect(screen.getByTestId("preferences-theme-status")).toHaveTextContent("当前：暗色");
  });

  it("从暗色点回亮色：同样即时生效并记住", async () => {
    window.localStorage.setItem(THEME_STORAGE_KEY, "dark");
    render(<ThemePreferencePanel />);
    await waitFor(() => expect(document.documentElement.dataset.theme).toBe("dark"));

    fireEvent.click(screen.getByTestId("preferences-theme-light"));

    await waitFor(() => expect(document.documentElement.dataset.theme).toBe("light"));
    expect(window.localStorage.getItem(THEME_STORAGE_KEY)).toBe("light");
    expect(screen.getByTestId("preferences-theme-status")).toHaveTextContent("当前：亮色");
  });

  it("已存暗色：首屏就是暗色（刷新后仍记得）", async () => {
    window.localStorage.setItem(THEME_STORAGE_KEY, "dark");
    render(<ThemePreferencePanel />);

    await waitFor(() => expect(document.documentElement.dataset.theme).toBe("dark"));
    expect(screen.getByTestId("preferences-theme-dark")).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByTestId("preferences-theme-status")).toHaveTextContent("当前：暗色");
  });

  it("坏存储值：按亮色处理，不炸", async () => {
    window.localStorage.setItem(THEME_STORAGE_KEY, "sepia");
    render(<ThemePreferencePanel />);

    await waitFor(() => expect(document.documentElement.dataset.theme).toBe("light"));
    expect(screen.getByTestId("preferences-theme-status")).toHaveTextContent("当前：亮色");
  });
});
