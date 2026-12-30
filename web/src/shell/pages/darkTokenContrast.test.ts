/** UX-15 暗色 token 对比度契约（2026-11-02）。
 *
 * 依据＝《整体 UI 与交互优化审计》（2026-10-30） 第三批 UX-15
 * 「暗色选中态、边框与次级文字精修——长时间使用舒适度」＋ §4.3 暗色部分。
 *
 * 本测试断的是**值**不是类名：直读 `shell/preferences/theme-dark.css` 的 token，
 * 按 WCAG 相对亮度公式算对比度（与 `themeColorRoles.test.ts` 同一手：
 * `process.getBuiltinModule("fs")` 绕开 `?raw` 置空，见该文件头注）。
 *
 * 门槛（UX-15 定的可辨底线，不是 WCAG 硬标准逐条对齐）：
 * - **边框 / 输入框边框** vs 卡片底 ≥ **1.5:1**：暗底上要看得见轮廓
 *   （现状 1.25:1 —— 边框几乎不可见）。
 * - **选中底（`--muted`，table 的 `data-[state=selected]` 用它）** vs 卡片底
 *   ≥ **1.4:1**：选中行与未选中行要能一眼分开（现状 1.05:1 —— 几乎同色）。
 * - **次级底（`--secondary`）** vs 卡片底 ≥ **1.4:1**：次级按钮/次级选中不隐形
 *   （现状 1.13:1）。
 * - **次级文字（`--muted-foreground`）** vs 卡片底 / 背景 ≥ **4.5:1**：WCAG AA
 *   正文标准（现状 6.4:1 已过，本测试防回退）。
 * - **信号橙（`--accent`）** vs 卡片底 ≥ **3:1**：选中/焦点/连线的小面积信号要够显眼。
 */

import { describe, expect, it } from "vitest";

interface NodeFileSystemLike {
  readFileSync(target: string, encoding: "utf8"): string;
}

interface NodeProcessLike {
  getBuiltinModule?(name: string): unknown;
  cwd?(): string;
}

function nodeProcessLike(): NodeProcessLike {
  const nodeProcess = (globalThis as { process?: NodeProcessLike }).process;
  if (nodeProcess === undefined) {
    throw new Error("process 不可用——本测试需要 Node 运行时的 Vitest");
  }
  return nodeProcess;
}

function nodeFileSystem(): NodeFileSystemLike {
  const fileSystem = nodeProcessLike().getBuiltinModule?.("fs");
  if (fileSystem === undefined || fileSystem === null) {
    throw new Error("node:fs 不可用——本测试需要 Node 运行时的 Vitest");
  }
  return fileSystem as NodeFileSystemLike;
}

/** URL → 本地路径（file:/@fs:/项目相对 三形态，与 `themeColorRoles.test.ts` 同源）。 */
function localPathFromModuleUrl(moduleUrl: URL): string {
  const nodeProcess = nodeProcessLike();
  if (moduleUrl.protocol === "file:") {
    return decodeURIComponent(moduleUrl.pathname).replace(/^\/([A-Za-z]:)/, "$1");
  }
  const pathname = moduleUrl.pathname;
  if (pathname.startsWith("/@fs/")) {
    return decodeURIComponent(pathname.slice("/@fs/".length)).replace(/^\/([A-Za-z]:)/, "$1");
  }
  if (pathname.startsWith("/src/") || pathname === "/src") {
    const cwd = nodeProcess.cwd?.();
    if (cwd === undefined) {
      throw new Error("process.cwd 不可用，无法把 Vitest 项目相对 URL 落回本地路径");
    }
    return `${cwd.replace(/\\/g, "/")}${decodeURIComponent(pathname)}`;
  }
  throw new Error(`无法从 URL 取本地路径：${moduleUrl.href}`);
}

const FS = nodeFileSystem();
const SRC_ROOT = localPathFromModuleUrl(new URL("../../", import.meta.url)).replace(/\/+$/, "");
const DARK_CSS = FS.readFileSync(`${SRC_ROOT}/shell/preferences/theme-dark.css`, "utf8");

/** 取暗色块里某变量的声明值（首个匹配；该文件只有 `:root[data-theme="dark"]` 一块）。 */
function tokenValue(name: string): string {
  const match = DARK_CSS.match(new RegExp(`${name}\\s*:\\s*([^;]+);`));
  if (match === null) {
    throw new Error(`theme-dark.css 缺 token：${name}`);
  }
  return match[1].trim().toLowerCase();
}

/** WCAG 相对亮度（sRGB 分段线性化）。 */
function channelLuminance(channelHex: string): number {
  const value = Number.parseInt(channelHex, 16) / 255;
  return value <= 0.03928 ? value / 12.92 : Math.pow((value + 0.055) / 1.055, 2.4);
}

function relativeLuminance(hex: string): number {
  if (!/^#[0-9a-f]{6}$/.test(hex)) {
    throw new Error(`期望 6 位 hex，拿到：${hex}`);
  }
  return (
    0.2126 * channelLuminance(hex.slice(1, 3)) +
    0.7152 * channelLuminance(hex.slice(3, 5)) +
    0.0722 * channelLuminance(hex.slice(5, 7))
  );
}

/** WCAG 对比度（1:1 … 21:1）。 */
function contrastRatio(foregroundHex: string, backgroundHex: string): number {
  const first = relativeLuminance(foregroundHex);
  const second = relativeLuminance(backgroundHex);
  const lighter = Math.max(first, second);
  const darker = Math.min(first, second);
  return (lighter + 0.05) / (darker + 0.05);
}

const CARD = tokenValue("--card");
const BACKGROUND = tokenValue("--background");

describe("UX-15 暗色边框：看得见轮廓", () => {
  it("--border vs 卡片底 ≥ 1.5:1", () => {
    expect(contrastRatio(tokenValue("--border"), CARD)).toBeGreaterThanOrEqual(1.5);
  });

  it("--input（输入框边框）vs 卡片底 ≥ 1.5:1", () => {
    expect(contrastRatio(tokenValue("--input"), CARD)).toBeGreaterThanOrEqual(1.5);
  });

  it("边框 vs 背景底 ≥ 1.5:1", () => {
    expect(contrastRatio(tokenValue("--border"), BACKGROUND)).toBeGreaterThanOrEqual(1.5);
  });
});

describe("UX-15 暗色选中/次级态：与常态可辨", () => {
  it("--muted（table 选中行底色）vs 卡片底 ≥ 1.4:1", () => {
    expect(contrastRatio(tokenValue("--muted"), CARD)).toBeGreaterThanOrEqual(1.4);
  });

  it("--secondary（次级底）vs 卡片底 ≥ 1.4:1", () => {
    expect(contrastRatio(tokenValue("--secondary"), CARD)).toBeGreaterThanOrEqual(1.4);
  });

  it("选中底与次级底不同值（层级不塌）：muted ≠ secondary", () => {
    expect(tokenValue("--muted")).not.toBe(tokenValue("--secondary"));
  });
});

describe("UX-15 暗色次级文字：WCAG AA 4.5:1", () => {
  it("--muted-foreground vs 卡片底 ≥ 4.5:1", () => {
    expect(contrastRatio(tokenValue("--muted-foreground"), CARD)).toBeGreaterThanOrEqual(4.5);
  });

  it("--muted-foreground vs 背景底 ≥ 4.5:1", () => {
    expect(contrastRatio(tokenValue("--muted-foreground"), BACKGROUND)).toBeGreaterThanOrEqual(4.5);
  });
});

describe("UX-15 暗色信号橙：小面积状态够显眼", () => {
  it("--accent vs 卡片底 ≥ 3:1（选中/焦点/连线）", () => {
    expect(contrastRatio(tokenValue("--accent"), CARD)).toBeGreaterThanOrEqual(3);
  });

  it("--ring 仍属信号橙族（≠ 品牌橙，UX-13 契约不破）", () => {
    expect(tokenValue("--ring")).toBe(tokenValue("--accent"));
  });
});
