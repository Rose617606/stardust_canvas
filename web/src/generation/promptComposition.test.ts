/** `composePromptWithReferenceText` 单测 —— 期望值逐字（实读）。 */

import { describe, expect, it } from "vitest";
import {
  REFERENCE_PROMPT_PREAMBLE,
  composePromptWithReferenceText,
} from "./promptComposition";

describe("composePromptWithReferenceText", () => {
  it("参考文本 trim 后为空 ⇒ 原样回 prompt（连 prompt 都不 trim）", () => {
    expect(composePromptWithReferenceText(" \n\t ", "  画猫  ")).toBe("  画猫  ");
    expect(composePromptWithReferenceText("", "画猫")).toBe("画猫");
  });

  it("参考非空 + prompt 非空 ⇒ 参考段在前、user_prompt 在后", () => {
    expect(composePromptWithReferenceText("  参考正文  ", "  画猫  ")).toBe(
      `${REFERENCE_PROMPT_PREAMBLE}\n\n<reference_text>\n参考正文\n</reference_text>` +
        `\n\n<user_prompt>\n画猫\n</user_prompt>`,
    );
  });

  it("参考非空 + prompt trim 后为空 ⇒ 参考正文兼作 user_prompt（恒拼主指令段）", () => {
    expect(composePromptWithReferenceText("参考正文", " \n ")).toBe(
      `${REFERENCE_PROMPT_PREAMBLE}\n\n<reference_text>\n参考正文\n</reference_text>` +
        `\n\n<user_prompt>\n参考正文\n</user_prompt>`,
    );
  });

  it("防御：非字符串 prompt ⇒ 空串；非字符串参考 ⇒ 回 prompt", () => {
    expect(composePromptWithReferenceText("参考", null)).toBe("");
    expect(composePromptWithReferenceText(5, "画猫")).toBe("画猫");
  });

  it("幂等：拼装结果再进函数字节不变（有 prompt 与空 prompt 两形）", () => {
    const once = composePromptWithReferenceText("参考正文", "画猫");
    expect(composePromptWithReferenceText("参考正文", once)).toBe(once);
    const emptyOnce = composePromptWithReferenceText("参考正文", "");
    expect(composePromptWithReferenceText("参考正文", emptyOnce)).toBe(emptyOnce);
  });

  it("存量套娃 2 层 ⇒ 剥到不动点归一为单层", () => {
    const L1 = `${REFERENCE_PROMPT_PREAMBLE}\n\n<reference_text>\nREF\n</reference_text>`;
    const L2 =
      `${REFERENCE_PROMPT_PREAMBLE}\n\n<reference_text>\nREF\n</reference_text>` +
      `\n\n<user_prompt>\n${L1}\n</user_prompt>`;
    expect(composePromptWithReferenceText("REF", L2)).toBe(
      composePromptWithReferenceText("REF", ""),
    );
    expect(composePromptWithReferenceText("REF", L1)).toBe(
      composePromptWithReferenceText("REF", ""),
    );
  });

  it("剥壳只认形状、不依赖前导句原文：历史前导句（b4b 前，已改写成现行句）为非现行单行句、满足同一形状；此处用合成的非原句单行双标签 head 代表，不抄旧句原文", () => {
    // 合成 head：不抄旧句原文，只要求单行且同时含两个标签。
    const otherHead = "Old single-line preamble about <reference_text> and <user_prompt>.";
    const legacy = `${otherHead}\n\n<reference_text>\nREF\n</reference_text>`;
    expect(composePromptWithReferenceText("REF", legacy)).toBe(
      composePromptWithReferenceText("REF", ""),
    );
  });

  it("非 shape 不剥：开头像但结构不完整 ⇒ 不剥、原样当普通 prompt", () => {
    const notShapes = [
      // a. head 多行
      "Line one\nLine two <reference_text> <user_prompt>\n\n<reference_text>\nREF\n</reference_text>",
      // b. 缺闭标签
      "Preamble <reference_text> <user_prompt>\n\n<reference_text>\nREF",
      // c. head 缺标签（无 <user_prompt>）
      "Preamble about <reference_text> only.\n\n<reference_text>\nREF\n</reference_text>",
      // d. 无 head（marker 在 index 0）
      "\n\n<reference_text>\nREF\n</reference_text>",
    ];
    for (const s of notShapes) {
      // 参考为空 ⇒ 返回「剥后的 prompt」：若误剥就会变，这里钉原样。
      expect(composePromptWithReferenceText("", s)).toBe(s);
    }
  });
});
