/** 宽字素判据的补充直测（主测试之外的边缘格）。
 *
 * 把判据拆成「Unicode 属性表＋区段表＋组合记号集」后，每张表都要有直接钉子：
 * 任一属性被删或区段边界偏一格，画布标签的宽度就会在日文/韩文/旗帜/全角符号上
 * 算错，而主测试只覆盖 Han、emoji ZWJ、组合记号与键帽，抓不到这些分区。
 */

import { describe, expect, it } from "vitest";
import {
  countCanvasTagNameUnits,
  getCanvasTagNameGraphemeWidth,
  truncateCanvasTagName,
} from "./tagRegistry";

describe("宽字素分区：假名与韩文", () => {
  it.each([
    ["ひ", "平假名"],
    ["カ", "片假名"],
    ["한", "韩文"],
  ])("%s（%s）占 2 格", (character) => {
    expect(getCanvasTagNameGraphemeWidth(character)).toBe(2);
    expect(countCanvasTagNameUnits(character)).toBe(2);
  });
});

describe("宽字素分区：区域指示符（旗帜）", () => {
  it("单个区域指示符占 2 格", () => {
    expect(getCanvasTagNameGraphemeWidth("\u{1F1E8}")).toBe(2);
  });

  it("两面旗帜合成一个字素：整块 2 格，截断不拆开", () => {
    const flag = "\u{1F1E8}\u{1F1F3}"; // 🇨🇳
    expect(getCanvasTagNameGraphemeWidth(flag)).toBe(2);
    expect(countCanvasTagNameUnits(flag)).toBe(2);
    expect(truncateCanvasTagName("人".repeat(5) + flag)).toBe("人".repeat(5) + flag);
    expect(truncateCanvasTagName("人".repeat(6) + flag)).toBe("人".repeat(6));
  });
});

describe("宽字素分区：全角区段与边界", () => {
  it.each([
    ["。", "CJK 句号 U+3002（区段首段）"],
    ["Ａ", "全角 A U+FF21（全角 ASCII 段）"],
    ["￠", "全角分币符 U+FFE0（符号段首）"],
  ])("%s（%s）占 2 格", (character) => {
    expect(getCanvasTagNameGraphemeWidth(character)).toBe(2);
  });

  it("半角片假名 U+FF71 仍属 Katakana 属性：占 2 格（与旧判据一致）", () => {
    expect(getCanvasTagNameGraphemeWidth("ｱ")).toBe(2);
    expect(countCanvasTagNameUnits("ｱ")).toBe(2);
  });

  it("全角 ASCII 段上边界：U+FF60 占 2 格、U+FF61 占 1 格", () => {
    expect(getCanvasTagNameGraphemeWidth("｠")).toBe(2);
    expect(getCanvasTagNameGraphemeWidth("｡")).toBe(1);
  });

  it("全角符号段下边界：U+FFDF 占 1 格、U+FFE0 占 2 格", () => {
    expect(getCanvasTagNameGraphemeWidth("￟")).toBe(1);
    expect(getCanvasTagNameGraphemeWidth("￠")).toBe(2);
  });

  it("拉丁字母仍占 1 格（宽判据不误伤）", () => {
    expect(getCanvasTagNameGraphemeWidth("a")).toBe(1);
  });
});
