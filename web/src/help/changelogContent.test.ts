/** 更新日志内容契约。
 *
 * ① 品牌名（2026-10-28 品牌定稿）：第一版副题用 Stardust，旧名不出现在内容里。
 * ② 版本归条（2026-11-04 补录）：最新一条必须对得上「关于」显示的版本——版本涨了
 *    却忘了补日志，这条会红。**这不是把历史接成活指针**：条目里的 version 仍是写死的，
 *    只有测试拿 package.json 做对账。
 */

import { describe, expect, it } from "vitest";

import pkg from "../../package.json";
import { CHANGELOG_ENTRIES } from "./changelogContent";

describe("changelogContent · 品牌名", () => {
  it("第一版副题用 Stardust", () => {
    const first = CHANGELOG_ENTRIES.find((entry) => entry.version === "v0.1.0");
    expect(first).toBeDefined();
    expect(first?.subtitle).toContain("Stardust");
  });
});

describe("changelogContent · 版本归条", () => {
  it("最新一条对得上「关于」显示的版本（版本涨了必须补日志）", () => {
    expect(CHANGELOG_ENTRIES[0]?.version).toBe(`v${pkg.version}`);
  });

  it("版本不重复，且按日期新到旧排列（面板按数组序渲染）", () => {
    const versions = CHANGELOG_ENTRIES.map((entry) => entry.version);
    expect(new Set(versions).size).toBe(versions.length);

    const dates = CHANGELOG_ENTRIES.map((entry) => entry.date);
    expect([...dates].sort().reverse()).toEqual(dates);
  });

  it("历史版本序列完整（删中间条目必须红）", () => {
    // 快照式：只锚「首条/唯一/倒序」挡不住删中间一条；这里逐项钉住已发布的历史。
    // 加新版本时改这条预期——那是有意改内容，不是静默删除。
    expect(CHANGELOG_ENTRIES.map((entry) => entry.version)).toEqual([
      "v0.4.0",
      "v0.3.9",
      "v0.3.8",
      "v0.3.7",
      "v0.3.6",
      "v0.3.5",
      "v0.3.4",
      "v0.3.3",
      "v0.3.2",
      "v0.3.0",
      "v0.2.0",
      "v0.1.3",
      "v0.1.2",
      "v0.1.1",
      "v0.1.0",
    ]);
  });
});
