/** 标签文案插值与显示名解析 —— 两条真行为判据。
 *
 * - S2：`{{key}}` 只替换**给到的**键，缺键原样保留（不静默变空串）；
 * - S3：预置色条目带空白 `name` 时回退到预置中文名，不能显示空白。
 *
 * 另附一条相邻判据：非空自定义名只做"trim 判空"，显示时**不裁切**用户文本。
 */

import { describe, expect, it } from "vitest";
import { formatTagString, resolveTagName } from "./tagStrings";

describe("formatTagString：缺键原样保留", () => {
  it("S2 未提供的占位符原样留着，不静默变空串", () => {
    expect(formatTagString("画布中有 {{count}} 个产物", {})).toBe("画布中有 {{count}} 个产物");
    expect(formatTagString("{{a}} / {{b}}", { a: 1 })).toBe("1 / {{b}}");
    // 键给了就是"给了"，值为 0 也要替换（不能把 0 当真值丢掉）。
    expect(formatTagString("{{count}}", { count: 0 })).toBe("0");
  });
});

describe("resolveTagName：空白名回退预置名", () => {
  it("S3 预置色 id + 空白 name（半角/全角/空白混排）→ 回退中文预置名", () => {
    expect(resolveTagName({ id: "color:red", name: "   " })).toBe("人物");
    expect(resolveTagName({ id: "color:blue", name: "　" })).toBe("道具");
    expect(resolveTagName({ id: "color:deep-purple", name: "\t\n" })).toBe("服装");
  });

  it("非空自定义名只判空、不裁切：前后空格原样显示", () => {
    expect(resolveTagName({ id: "color:red", name: " 自定义 " })).toBe(" 自定义 ");
  });
});
