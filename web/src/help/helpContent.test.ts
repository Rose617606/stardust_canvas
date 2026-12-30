/** 说明书面文案的术语回落（E96-Ⅶ-16，2026-11-04）。
 *
 * 用户报「最长边」看不懂 ⇒ 产品口径统一改叫「长边尺寸」。说明书的「生成这一下」
 * 与「图层拆分这一下」两处都在教用户调这个值，必须跟着改；否则用户在说明书里
 * 找不到对话框上的那个词（同一件事两个名字）。
 */

import { describe, expect, it } from "vitest";
import { HELP_CATEGORIES } from "./helpContent";

function allHelpText(): string {
  return HELP_CATEGORIES.flatMap((category) =>
    category.sections.flatMap((section) => [section.title, ...section.items]),
  ).join("\n");
}

describe("说明书：图层拆分的尺寸参数用「长边尺寸」", () => {
  it("★ 旧词「最长边」不在说明书里出现", () => {
    expect(allHelpText()).not.toContain("最长边");
  });

  it("★ 两处指路都用「长边尺寸」（生成参数举例 ＋ 图层拆分调清晰度）", () => {
    const text = allHelpText();
    expect(text).toContain("长边尺寸");
    // 两处都要有：只改一处会让另一处继续教旧词。
    expect(text.match(/长边尺寸/gu)?.length ?? 0).toBeGreaterThanOrEqual(2);
  });
});
