/** 依赖树「三段标题栏」的结构直测（视图描述表的公开产物）。
 *
 * 三段的次序与标题是布局契约；每节的 loading/error 必须只映射自己那一格。
 * 这层是本次换形新增的纯函数，用直测钉住表本身，不依赖整棵树渲染。
 */

import { describe, expect, it } from "vitest";
import { lineageSectionHeads } from "./LineageTree";

describe("lineageSectionHeads", () => {
  it("正好三段，次序＝上游→下游→直接输入，标题逐字", () => {
    const heads = lineageSectionHeads({
      upstream: { loading: false },
      downstream: { loading: false },
      inputs: { loading: false },
    });
    expect(heads).toHaveLength(3);
    expect(heads.map((head) => head.key)).toEqual(["upstream", "downstream", "inputs"]);
    expect(heads.map((head) => head.title)).toEqual(["上游来源", "下游衍生", "直接输入"]);
  });

  it("loading/error 逐节映射：各格只读自己那一段", () => {
    const heads = lineageSectionHeads({
      upstream: { loading: true },
      downstream: { loading: false, error: "下游炸了" },
      inputs: { loading: false },
    });
    expect(heads[0].loading).toBe(true);
    expect(heads[0].error).toBeUndefined();
    expect(heads[1].loading).toBe(false);
    expect(heads[1].error).toBe("下游炸了");
    expect(heads[2].loading).toBe(false);
    expect(heads[2].error).toBeUndefined();
  });
});
