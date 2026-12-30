/** 标签协议层 —— 冻结用例的期望值来自主 bundle 的行区间（`B:` 见 tagRegistry.ts
 * 文件头）；新增退化用例按规格（码位切分＋宽度规则）推导。
 *
 * 夹具纪律：本文件**只有纯函数**，不装任何被测物——无 mock；仅对 `Intl.Segmenter`
 * 做全局桩并在 `afterEach` 恢复。每个断言跑的都是实现本身的真实分支。
 */

import { afterEach, describe, expect, it } from "vitest";
import {
  CANVAS_TAG_NAME_MAX_LENGTH,
  CANVAS_TAG_REGISTRY_VERSION,
  countCanvasTagNameUnits,
  getCanvasTagNameGraphemeWidth,
  getCanvasTagPresentationColor,
  isCanvasColorTag,
  isCanvasKeywordTag,
  isPresetCanvasColorTagId,
  isTagNameTaken,
  normalizeTagRegistry,
  normalizeV2Registry,
  orderCanvasTagsByDefaultColor,
  PRESET_COLOR_TAGS,
  resolveTagIds,
  seedTagRegistry,
  segmentCanvasTagName,
  truncateCanvasTagName,
  validateCanvasTagName,
  type CanvasTag,
  type CanvasTagRegistry,
} from "./tagRegistry";

function registryOf(tags: CanvasTag[], orderMode: "default" | "custom" = "default"): CanvasTagRegistry {
  return { version: CANVAS_TAG_REGISTRY_VERSION, revision: 0, orderMode, tags };
}

describe("名字的宽度", () => {
  it("中文一个字算 2 宽：6 个字刚好到上限、7 个字超（`len()` 顶的话这两条会相反）", () => {
    // 上限常量沿用（12）。
    expect(CANVAS_TAG_NAME_MAX_LENGTH).toBe(12);
    expect(countCanvasTagNameUnits("人".repeat(6))).toBe(12);
    expect(countCanvasTagNameUnits("人".repeat(7))).toBe(14);
    expect(validateCanvasTagName("人".repeat(6))).toBeNull();
    expect(validateCanvasTagName("人".repeat(7))).toBe("too-long");
  });

  it("英文一个字母算 1 宽：12 个字母刚好、13 个超", () => {
    expect(countCanvasTagNameUnits("abcdefghijkl")).toBe(12);
    expect(validateCanvasTagName("abcdefghijkl")).toBeNull();
    expect(validateCanvasTagName("abcdefghijklm")).toBe("too-long");
  });

  it("空串与全空白都是 required（先 trim 再判空）", () => {
    expect(validateCanvasTagName("")).toBe("required");
    expect(validateCanvasTagName("   ")).toBe("required");
    expect(validateCanvasTagName("\t\n")).toBe("required");
  });
});

describe("截断", () => {
  it("按宽度截，不切碎字素：7 个中文截成 6 个", () => {
    expect(truncateCanvasTagName("人".repeat(7))).toBe("人".repeat(6));
  });

  it("字素整块进或整块出，不切碎：ZWJ 家庭 emoji 是**一个**字素", () => {
    // 字素切分由 `Intl.Segmenter` 给——5 个码位是一块。
    // 宽度由 `WIDE_CANVAS_TAG_GRAPHEME`判：这一块命中
    // `\p{Extended_Pictographic}` → 2 宽，而**不是**按 5 个码位相加。
    const family = "\u{1F468}‍\u{1F469}‍\u{1F467}";
    expect(countCanvasTagNameUnits(family)).toBe(2);
    // 10 + 2 = 12，刚好放得下 → 整块留。
    expect(truncateCanvasTagName("人".repeat(5) + family)).toBe("人".repeat(5) + family);
    // 12 + 2 = 14 超了 → 整块丢（**不是**截成半个家庭）。
    expect(truncateCanvasTagName("人".repeat(6) + family)).toBe("人".repeat(6));
  });

  it("组合记号不单独成字素：`e` + U+0301 是 1 宽（**窄**字素，不是宽）", () => {
    const combining = "é";
    // `é` 不命中宽字素表（Han/Kana/Hangul/Emoji/CJK 标点全角区）→ 1 宽。
    expect(countCanvasTagNameUnits(combining)).toBe(1);
    expect(truncateCanvasTagName("人".repeat(5) + combining)).toBe("人".repeat(5) + combining);
    expect(truncateCanvasTagName("人".repeat(6) + combining)).toBe("人".repeat(6));
  });

  it("已经在限内时原样返回", () => {
    expect(truncateCanvasTagName("abc")).toBe("abc");
  });
});

describe("种子名册", () => {
  it("版本 2 / 修订 0 / 默认序 / 七条预置色", () => {
    const seed = seedTagRegistry();
    expect(seed.version).toBe(2);
    expect(seed.revision).toBe(0);
    expect(seed.orderMode).toBe("default");
    expect(seed.tags).toHaveLength(7);
    expect(seed.tags.map((tag) => tag.id)).toEqual([
      "color:blue",
      "color:purple",
      "color:orange",
      "color:deep-purple",
      "color:red",
      "color:green",
      "color:yellow",
    ]);
  });

  it("预置色**没有 `name` 键**，名字走 `legacyNameKey`（+）", () => {
    for (const tag of seedTagRegistry().tags) {
      expect("name" in tag).toBe(false);
    }
    // `legacyNameKey` 逐条复现 `PRESET_COLOR_NAME_KEYS`——注意 `deep-purple` 那一条
    // 的 id 带连字符、键名是驼峰，复现时最容易"顺手统一"的一格。
    expect(seedTagRegistry().tags.map((tag) => [tag.id, tag.legacyNameKey])).toEqual([
      ["color:blue", "canvasTags.preset.blue"],
      ["color:purple", "canvasTags.preset.purple"],
      ["color:orange", "canvasTags.preset.orange"],
      ["color:deep-purple", "canvasTags.preset.deepPurple"],
      ["color:red", "canvasTags.preset.red"],
      ["color:green", "canvasTags.preset.green"],
      ["color:yellow", "canvasTags.preset.yellow"],
    ]);
  });

  it("每次给的都是新对象（改一份不影响下一份）", () => {
    const first = seedTagRegistry();
    first.tags[0].name = "改过了";
    expect(seedTagRegistry().tags[0].name).toBeUndefined();
  });
});

describe("v2 规范化", () => {
  it("`kind` 由 id 推，不读 `kind` 字段", () => {
    const normalized = normalizeV2Registry({
      version: 2,
      revision: 3,
      orderMode: "default",
      tags: [{ id: "color:red", kind: "keyword", color: "#FF5F57" }],
    });
    expect(normalized?.tags.find((tag) => tag.id === "color:red")?.kind).toBe("color");
  });

  it("id 不是预置色的，一律当 keyword，且 `color` 被丢掉（+）", () => {
    const normalized = normalizeV2Registry({
      version: 2,
      revision: 0,
      orderMode: "default",
      tags: [{ id: "keyword:x", kind: "color", color: "#FF5F57", name: "某词" }],
    });
    const tag = normalized?.tags.find((candidate) => candidate.id === "keyword:x");
    expect(tag?.kind).toBe("keyword");
    expect("color" in (tag ?? {})).toBe(false);
  });

  it("`name` 与 `legacyNameKey` 都空就丢", () => {
    const normalized = normalizeV2Registry({
      version: 2,
      revision: 0,
      orderMode: "default",
      tags: [{ id: "keyword:empty" }, { id: "keyword:kept", name: "留下" }],
    });
    expect(normalized?.tags.map((tag) => tag.id)).toContain("keyword:kept");
    expect(normalized?.tags.map((tag) => tag.id)).not.toContain("keyword:empty");
  });

  it("预置色缺了 `color` 就丢（的 `kind === \"color\" && !color`）", () => {
    const normalized = normalizeV2Registry({
      version: 2,
      revision: 0,
      orderMode: "default",
      tags: [{ id: "color:red", legacyNameKey: "canvasTags.preset.red" }],
    });
    // 丢了之后会被"补回来的预置色"补上——但补上来的那条**带着 color**。
    expect(normalized?.tags.find((tag) => tag.id === "color:red")?.color).toBe("#FF5F57");
  });

  it("revision 不是安全整数或为负 → 0", () => {
    const base = { version: 2, orderMode: "default", tags: [] };
    expect(normalizeV2Registry({ ...base, revision: -1 })?.revision).toBe(0);
    expect(normalizeV2Registry({ ...base, revision: 1.5 })?.revision).toBe(0);
    expect(normalizeV2Registry({ ...base, revision: Number.MAX_SAFE_INTEGER + 2 })?.revision).toBe(0);
    expect(normalizeV2Registry({ ...base, revision: "3" })?.revision).toBe(0);
    expect(normalizeV2Registry({ ...base, revision: 7 })?.revision).toBe(7);
  });

  it("version 不是 2 直接 null（调用方兜底，不是静默当空名册）", () => {
    expect(normalizeV2Registry({ version: 1, tags: [] })).toBeNull();
    expect(normalizeV2Registry({ version: 2 })).toBeNull();
    expect(normalizeV2Registry(null)).toBeNull();
  });

  it("重复 id 只留第一条", () => {
    const normalized = normalizeV2Registry({
      version: 2,
      revision: 0,
      orderMode: "default",
      tags: [
        { id: "keyword:dup", name: "第一" },
        { id: "keyword:dup", name: "第二" },
      ],
    });
    const dups = normalized?.tags.filter((tag) => tag.id === "keyword:dup") ?? [];
    expect(dups).toHaveLength(1);
    expect(dups[0].name).toBe("第一");
  });

  it("`custom` 序归组：颜色在前 → **补回来的预置色居中** → 关键字在后", () => {
    const normalized = normalizeV2Registry({
      version: 2,
      revision: 0,
      orderMode: "custom",
      tags: [{ id: "keyword:甲", name: "甲" }, { id: "color:red", color: "#FF5F57", legacyNameKey: "canvasTags.preset.red" }],
    });
    expect(normalized?.orderMode).toBe("custom");
    expect(normalized?.tags.map((tag) => tag.id)).toEqual([
      "color:red",
      "color:blue",
      "color:purple",
      "color:orange",
      "color:deep-purple",
      "color:green",
      "color:yellow",
      "keyword:甲",
    ]);
  });

  it("`default` 序按调色板顺序排", () => {
    const normalized = normalizeV2Registry({
      version: 2,
      revision: 0,
      orderMode: "default",
      tags: [{ id: "keyword:甲", name: "甲" }, { id: "color:yellow", color: "#FFD60A", legacyNameKey: "canvasTags.preset.yellow" }],
    });
    const colorIds = normalized?.tags.filter((tag) => tag.kind === "color").map((tag) => tag.id);
    expect(colorIds).toEqual([
      "color:blue",
      "color:purple",
      "color:orange",
      "color:deep-purple",
      "color:red",
      "color:green",
      "color:yellow",
    ]);
  });
});

describe("规范化总入口", () => {
  it("v1 名册（只有 `colors`/`transparents`）给的是**种子**，不是迁移结果（本前端不搬 legacy 分支）", () => {
    const result = normalizeTagRegistry({
      colors: [{ id: "color:red", name: "改过的红" }],
      transparents: [{ id: "keyword:旧词", name: "旧词" }],
    });
    expect(result).toEqual(seedTagRegistry());
  });

  it("v2 走 v2 分支", () => {
    const result = normalizeTagRegistry({
      version: 2,
      revision: 9,
      orderMode: "default",
      tags: [{ id: "keyword:甲", name: "甲" }],
    });
    expect(result.revision).toBe(9);
    expect(result.tags.some((tag) => tag.id === "keyword:甲")).toBe(true);
  });
});

describe("排序与判定", () => {
  it("默认色序：不认识的色排到最后", () => {
    const tags: CanvasTag[] = [
      { id: "keyword:词", kind: "keyword", name: "词" },
      { id: "color:yellow", kind: "color", color: "#FFD60A" },
      { id: "color:blue", kind: "color", color: "#0A84FF" },
    ];
    expect(orderCanvasTagsByDefaultColor(tags).map((tag) => tag.id)).toEqual([
      "color:blue",
      "color:yellow",
      "keyword:词",
    ]);
  });

  it("颜色标签与关键字标签分得开", () => {
    expect(isCanvasColorTag({ id: "color:red", kind: "color", color: "#FF5F57" })).toBe(true);
    // kind 是 color 但没 color 字段 → 不算颜色标签（不造半条）。
    expect(isCanvasColorTag({ id: "color:red", kind: "color" })).toBe(false);
    expect(isCanvasKeywordTag({ id: "keyword:x", kind: "keyword" })).toBe(true);
  });

  it("只有那七个 id 算预置色", () => {
    expect(isPresetCanvasColorTagId("color:red")).toBe(true);
    expect(isPresetCanvasColorTagId("color:deep-purple")).toBe(true);
    expect(isPresetCanvasColorTagId("color:teal")).toBe(false);
    expect(isPresetCanvasColorTagId("keyword:red")).toBe(false);
  });

  it("重名判定看**显示名**、能排除自己", () => {
    const names = new Map([
      ["keyword:a", "甲"],
      ["keyword:b", "乙"],
    ]);
    expect(isTagNameTaken("甲", names)).toBe(true);
    expect(isTagNameTaken(" 甲 ", names)).toBe(true);
    expect(isTagNameTaken("甲", names, "keyword:a")).toBe(false);
    expect(isTagNameTaken("", names)).toBe(false);
    expect(isTagNameTaken("丙", names)).toBe(false);
  });

  it("`resolveTagIds` 认不出的 id 跳过，不造空壳", () => {
    const resolved = resolveTagIds(["color:red", "keyword:不存在"], registryOf(PRESET_COLOR_TAGS.map((tag) => ({ ...tag }))));
    expect(resolved.map((tag) => tag.id)).toEqual(["color:red"]);
  });
});

describe("展示色", () => {
  it("预置色走主题 token", () => {
    expect(getCanvasTagPresentationColor("#0A84FF")).toBe(
      "var(--canvas-node-tag-blue-surface, #54A9FF)",
    );
    // 大小写不敏感（先 `toUpperCase`）。
    expect(getCanvasTagPresentationColor("#0a84ff")).toBe(
      "var(--canvas-node-tag-blue-surface, #54A9FF)",
    );
  });

  it("非预置色 `color-mix` 到白底；没色给 undefined", () => {
    expect(getCanvasTagPresentationColor("#123456")).toBe(
      "color-mix(in srgb, #123456 var(--canvas-tag-presentation-strength, 70%), var(--canvas-tag-presentation-base, #ffffff))",
    );
    expect(getCanvasTagPresentationColor(undefined)).toBeUndefined();
    expect(getCanvasTagPresentationColor("")).toBeUndefined();
  });
});

describe("组合记号的宽度（键帽 / 变体选择符）", () => {
  it("键帽 U+20E3 整块算 2 宽，截断不拆开", () => {
    // 不带 VS16 的键帽序列：`1` 本身不宽，宽度只能来自 U+20E3。
    const keycap = "1\u{20E3}";
    expect(getCanvasTagNameGraphemeWidth(keycap)).toBe(2);
    expect(countCanvasTagNameUnits(keycap)).toBe(2);
    expect(truncateCanvasTagName("人".repeat(5) + keycap)).toBe("人".repeat(5) + keycap);
    expect(truncateCanvasTagName("人".repeat(6) + keycap)).toBe("人".repeat(6));
  });

  it("变体选择符 U+FE0F 整块算 2 宽，截断不拆开", () => {
    // 基字符 `a` 不在宽字素表内：宽度只能来自 U+FE0F。
    const variant = "a\u{FE0F}";
    expect(getCanvasTagNameGraphemeWidth(variant)).toBe(2);
    expect(countCanvasTagNameUnits(variant)).toBe(2);
    expect(truncateCanvasTagName("人".repeat(5) + variant)).toBe("人".repeat(5) + variant);
    expect(truncateCanvasTagName("人".repeat(6) + variant)).toBe("人".repeat(6));
  });
});

describe("Intl.Segmenter 缺失时的退路（P0-05）", () => {
  const family = "👨‍👩‍👧‍👦";
  const originalSegmenter = Intl.Segmenter;

  afterEach(() => {
    Object.defineProperty(Intl, "Segmenter", {
      value: originalSegmenter,
      configurable: true,
      writable: true,
    });
  });

  function removeSegmenter(): void {
    Object.defineProperty(Intl, "Segmenter", {
      value: undefined,
      configurable: true,
      writable: true,
    });
  }

  it("正常路径：ZWJ 家庭是一个字素、宽 2", () => {
    expect(segmentCanvasTagName(family)).toHaveLength(1);
    expect(countCanvasTagNameUnits(family)).toBe(2);
  });

  it("无 Segmenter：按码位退化切 7 段、计 11 单位", () => {
    removeSegmenter();

    expect(segmentCanvasTagName(family)).toEqual([
      "👨",
      "‍",
      "👩",
      "‍",
      "👧",
      "‍",
      "👦",
    ]);
    expect(countCanvasTagNameUnits(family)).toBe(11);
  });

  it("无 Segmenter：truncate 按码位截且不超 12 单位", () => {
    removeSegmenter();

    const result = truncateCanvasTagName("人".repeat(5) + family);
    expect(result).toBe("人人人人人👨");
    expect(countCanvasTagNameUnits(result)).toBe(12);
  });
});
