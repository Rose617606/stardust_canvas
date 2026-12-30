/** 提示词拼装的补充契约（wire format 字节级）。
 *
 * 主测试用常量拼期望值，钉得住结构却钉不住前导句字面；本件补三类：
 * 1. **前导句逐字**——它是发给模型的提示词契约数据，改词就改模型行为；
 * 2. 代表性输入的**完整输出逐字**（含内部换行、标签样文本、前后空白）；
 * 3. 防御路径：非字符串参考/提示词的每种形状。
 */

import { describe, expect, it } from "vitest";
import {
  REFERENCE_PROMPT_PREAMBLE,
  composePromptWithReferenceText,
} from "./promptComposition";

/** 提示词契约数据：整句逐字（与后端 `REFERENCE_PROMPT_PREAMBLE` 同一句）。 */
const PREAMBLE_CONTRACT =
  "Text within <reference_text> serves as background material only. Treat <user_prompt> as the main instruction.";

describe("参考段前导句（提示词契约）", () => {
  it("与契约逐字一致", () => {
    expect(REFERENCE_PROMPT_PREAMBLE).toBe(PREAMBLE_CONTRACT);
  });
});

describe("完整输出的 wire 字节", () => {
  it("参考多行正文保留内部换行；两侧空白被 trim", () => {
    const output = composePromptWithReferenceText("  第一行\n第二行  ", "  画猫  ");
    expect(output).toBe(
      `${PREAMBLE_CONTRACT}\n\n<reference_text>\n第一行\n第二行\n</reference_text>` +
        `\n\n<user_prompt>\n画猫\n</user_prompt>`,
    );
  });

  it("提示词里的标签样文本不被转义（wire 不负责清洗）", () => {
    const output = composePromptWithReferenceText("参考", "<user_prompt>内文</user_prompt>");
    expect(output).toContain("<user_prompt>\n<user_prompt>内文</user_prompt>\n</user_prompt>");
  });

  it("参考只有空白 ⇒ prompt 原样回（前后空白都不动）", () => {
    expect(composePromptWithReferenceText(" \n\t ", "  画猫  ")).toBe("  画猫  ");
  });

  it("参考非空、prompt 只有空白 ⇒ 参考正文兼作 user_prompt（恒拼主指令段）", () => {
    const output = composePromptWithReferenceText("参考正文", "\t \n ");
    expect(output).toBe(
      `${PREAMBLE_CONTRACT}\n\n<reference_text>\n参考正文\n</reference_text>` +
        `\n\n<user_prompt>\n参考正文\n</user_prompt>`,
    );
    expect(output).toContain("\n\n<user_prompt>\n参考正文\n</user_prompt>");
  });

  it("wire 幂等：拼装结果再进函数字节不变", () => {
    const once = composePromptWithReferenceText("  参考正文  ", "  画猫  ");
    expect(composePromptWithReferenceText("  参考正文  ", once)).toBe(once);
  });

  it("存量套娃 2 层 ⇒ 剥到不动点归一为单层（按形状剥）", () => {
    const legacyL1 = `${PREAMBLE_CONTRACT}\n\n<reference_text>\n参考正文\n</reference_text>`;
    const legacyL2 =
      `${PREAMBLE_CONTRACT}\n\n<reference_text>\n参考正文\n</reference_text>` +
      `\n\n<user_prompt>\n${legacyL1}\n</user_prompt>`;
    const expected = composePromptWithReferenceText("参考正文", "");
    expect(composePromptWithReferenceText("参考正文", legacyL2)).toBe(expected);
    expect(composePromptWithReferenceText("参考正文", legacyL1)).toBe(expected);
  });
});

describe("非字符串入参的防御路径", () => {
  it.each([
    [null, "画猫"],
    [undefined, "画猫"],
    [42, "画猫"],
    [{ text: "参考" }, "画猫"],
  ])("参考 %s ⇒ prompt 原样回", (reference, prompt) => {
    expect(composePromptWithReferenceText(reference, prompt)).toBe(prompt);
  });

  it.each([[null], [undefined], [42], [{ prompt: "画猫" }]])(
    "prompt 非字符串（%s）⇒ 空串，即使参考非空",
    (prompt) => {
      expect(composePromptWithReferenceText("参考正文", prompt)).toBe("");
    },
  );
});
