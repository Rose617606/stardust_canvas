/** 框选那一格的**纯几何与判据** —— 单元测（2026-10-14 框选包）。
 *
 * 期望值出处逐条标在用例上：几何四条逐字
 * （打包产物中按函数名可搜：`normaliseRect`／`isValidSelectionRect`／
 * `selectionToNormalizedBBox`／`selectionsToNormalizedBBoxes` 四族）；三句判词的来源见 `regionSelect.ts`。
 * ★ 2026-10-14 窄复查订正：本条上两处早先写错的行号区间已改正（现按函数名引用）。
 *
 * 这一件**不碰 DOM**（画布、指针都在 `RegionSelectOverlay.test.tsx` 那一层）。
 */

import { describe, expect, it } from "vitest";
import {
  containRect,
  isValidSelectionRect,
  normaliseRect,
  regionConfirmBlocker,
  selectionToNormalizedBBox,
  selectionsToNormalizedBBoxes,
} from "./regionSelect";

describe("normaliseRect：两点任意方向都收成一个正的归一框", () => {
  it("左上→右下（正拖）", () => {
    expect(normaliseRect({ x: 0.2, y: 0.3 }, { x: 0.8, y: 0.9 })).toEqual({
      x1: 0.2,
      y1: 0.3,
      x2: 0.8,
      y2: 0.9,
    });
  });

  it("★ 右下→左上（反拖）出来的是同一个框 —— x1/x2 由 min/max 定，不是由拖的方向定", () => {
    expect(normaliseRect({ x: 0.8, y: 0.9 }, { x: 0.2, y: 0.3 })).toEqual({
      x1: 0.2,
      y1: 0.3,
      x2: 0.8,
      y2: 0.9,
    });
  });

  it("★ 拖出图外（负值 / >1）当场夹回 0–1（那四句 `Math.max(0, Math.min(1, …))`）", () => {
    expect(normaliseRect({ x: -0.5, y: -2 }, { x: 1.4, y: 3 })).toEqual({
      x1: 0,
      y1: 0,
      x2: 1,
      y2: 1,
    });
  });

  it("★ NaN 穿透：那一轴的两端都保持 NaN（`ascendingPair` 遇 NaN 无法排序），另一轴不受影响", () => {
    const nanX = normaliseRect({ x: Number.NaN, y: 0.3 }, { x: 0.8, y: 0.9 });
    expect(nanX.x1).toBeNaN();
    expect(nanX.x2).toBeNaN();
    expect(nanX.y1).toBe(0.3);
    expect(nanX.y2).toBe(0.9);
    const nanY = normaliseRect({ x: 0.2, y: Number.NaN }, { x: 0.8, y: 0.9 });
    expect(nanY.y1).toBeNaN();
    expect(nanY.y2).toBeNaN();
    expect(nanY.x1).toBe(0.2);
    expect(nanY.x2).toBe(0.8);
  });
});

describe("isValidSelectionRect：一划拉就放手的那个「点」不算一个框", () => {
  it("null／宽或高差不足 1e-3 ⇒ 不算", () => {
    expect(isValidSelectionRect(null)).toBe(false);
    expect(isValidSelectionRect({ x1: 0.1, y1: 0.1, x2: 0.1, y2: 0.5 })).toBe(false);
    expect(isValidSelectionRect({ x1: 0.1, y1: 0.1, x2: 0.5, y2: 0.1 })).toBe(false);
    expect(isValidSelectionRect({ x1: 0.1, y1: 0.1, x2: 0.1005, y2: 0.5 })).toBe(false);
  });

  it("刚好到 1e-3 ⇒ 算（判据是 `>=`，不是 `>`）——精确 1e-3 夹具，x／y 两轴成对", () => {
    // 旧夹具 x2=0.101 的浮点差是 0.00100000000000000088818（略大于 1e-3），
    // 即使判据写成 `>` 也会判 true，区分不了 `>=` 与 `>`。
    // 0.001 与 1e-3 是同一个双精度值 ⇒ `>=` 判 true、`>` 判 false，成对断言才有牙。
    expect(isValidSelectionRect({ x1: 0, y1: 0, x2: 0.001, y2: 0.5 })).toBe(true);
    expect(isValidSelectionRect({ x1: 0, y1: 0, x2: 0.000999, y2: 0.5 })).toBe(false);
    // y 轴同理：宽取 0.5，保证 x 轴不参与判否，只让高度差卡在阈值两侧。
    expect(isValidSelectionRect({ x1: 0, y1: 0, x2: 0.5, y2: 0.001 })).toBe(true);
    expect(isValidSelectionRect({ x1: 0, y1: 0, x2: 0.5, y2: 0.000999 })).toBe(false);
  });

  it("★ 任一边是 NaN ⇒ 不算（NaN 比较为假，不抛）", () => {
    expect(isValidSelectionRect({ x1: Number.NaN, y1: 0, x2: 0.5, y2: 0.5 })).toBe(false);
    expect(isValidSelectionRect({ x1: 0, y1: Number.NaN, x2: 0.5, y2: 0.5 })).toBe(false);
    expect(isValidSelectionRect({ x1: 0, y1: 0, x2: 0.5, y2: Number.NaN })).toBe(false);
  });
});

describe("selectionToNormalizedBBox：归一框 → 千分整数", () => {
  it("★ 四边乘 999 再四舍五入（不是 ×1000，也不是向下取整）", () => {
    expect(selectionToNormalizedBBox({ x1: 0.1234, y1: 0.5, x2: 0.5678, y2: 0.999 })).toEqual({
      x1: 123, // 0.1234 × 999 = 123.276… → 123
      y1: 500, // 0.5 × 999 = 499.5 → 500（四舍五入，不是 499）
      x2: 567, // 0.5678 × 999 = 567.232… → 567
      y2: 998, // 0.999 × 999 = 998.001 → 998
    });
  });

  it("整幅 ⇒ 0–999（999 就是「到头」那一格）", () => {
    expect(selectionToNormalizedBBox({ x1: 0, y1: 0, x2: 1, y2: 1 })).toEqual({
      x1: 0,
      y1: 0,
      x2: 999,
      y2: 999,
    });
  });

  it("★ 四边先夹到 0–999 再输出（超界的值不许漏到体里）", () => {
    expect(selectionToNormalizedBBox({ x1: -1, y1: -1, x2: 2, y2: 2 })).toEqual({
      x1: 0,
      y1: 0,
      x2: 999,
      y2: 999,
    });
  });

  it("★ 入参两端颠倒时它自己也顺一遍（min/max），不假设上游一定 normalize 过", () => {
    expect(selectionToNormalizedBBox({ x1: 0.8, y1: 0.9, x2: 0.2, y2: 0.3 })).toEqual({
      x1: 200,
      y1: 300,
      x2: 799,
      y2: 899,
    });
  });

  it("★ NaN 边 ⇒ 千分输出也是 NaN（`Math.round(NaN)` 后夹取仍 NaN，不兜底成 0）", () => {
    const nanX = selectionToNormalizedBBox({ x1: Number.NaN, y1: 0, x2: 0.5, y2: 0.5 });
    expect(nanX.x1).toBeNaN();
    expect(nanX.x2).toBeNaN();
    expect(nanX.y1).toBe(0);
    expect(nanX.y2).toBe(500);
    const nanY = selectionToNormalizedBBox({ x1: 0, y1: Number.NaN, x2: 0.5, y2: 0.5 });
    expect(nanY.y1).toBeNaN();
    expect(nanY.y2).toBeNaN();
    expect(nanY.x1).toBe(0);
    expect(nanY.x2).toBe(500);
  });
});

describe("selectionsToNormalizedBBoxes：多个框 ＋ 丢掉退化的", () => {
  it("★ 退化框（x1==x2 或 y1==y2）**在千分那一层**被丢掉 —— 0.0005 宽的那条换算后是 0", () => {
    const boxes = selectionsToNormalizedBBoxes([
      { x1: 0.1, y1: 0.1, x2: 0.2, y2: 0.2 },
      { x1: 0.3, y1: 0.3, x2: 0.3005, y2: 0.5 }, // 换算后 x1==x2 ⇒ 丢
      { x1: 0.5, y1: 0.5, x2: 0.8, y2: 0.8 },
    ]);
    expect(boxes).toEqual([
      { x1: 100, y1: 100, x2: 200, y2: 200 },
      { x1: 500, y1: 500, x2: 799, y2: 799 },
    ]);
  });

  it("一个都没有 ⇒ 空表（不是 null、不是抛）", () => {
    expect(selectionsToNormalizedBBoxes([])).toEqual([]);
  });

  it("★ 含 NaN 的框整条丢掉（`keepsArea` 的 `>` 比较遇 NaN 为假）", () => {
    const boxes = selectionsToNormalizedBBoxes([
      { x1: 0.1, y1: 0.1, x2: 0.2, y2: 0.2 },
      { x1: Number.NaN, y1: 0.1, x2: 0.2, y2: 0.2 },
      { x1: 0.5, y1: 0.5, x2: 0.8, y2: 0.8 },
    ]);
    expect(boxes).toEqual([
      { x1: 100, y1: 100, x2: 200, y2: 200 },
      { x1: 500, y1: 500, x2: 799, y2: 799 },
    ]);
    expect(selectionsToNormalizedBBoxes([{ x1: Number.NaN, y1: 0, x2: 1, y2: 1 }])).toEqual([]);
  });
});

describe("containRect：元素框 → 图上真画出来的那一块（`object-contain` 的信箱边）", () => {
  it("元素框比图更宽 ⇒ 左右各留一条边（图居中）", () => {
    // 元素 200×100 装 1:1 的图 ⇒ 图上那块是 100×100，水平居中（左边空 50）。
    expect(containRect({ x: 10, y: 20, width: 200, height: 100 }, 1)).toEqual({
      x: 60,
      y: 20,
      width: 100,
      height: 100,
    });
  });

  it("★ 宽支 ＋ **aspect≠1**：宽度＝高×宽高比（不是高÷宽高比）——这一支是突变 M2 的哨兵", () => {
    // 元素 300×100（比例 3）装 2:1 的图 ⇒ 图上那块高＝100、宽＝100×2＝200，水平居中（两边各空 50）。
    // ⚑ 2026-10-14 复核 M2 补：原用例这一支只喂过 aspect=1（`100×1` 与 `100÷1` 同值）
    // ⇒ 「宽支」乘错方向也全绿（12 文件 200 例）。这一条喂 2 把方向钉死。
    expect(containRect({ x: 0, y: 0, width: 300, height: 100 }, 2)).toEqual({
      x: 50,
      y: 0,
      width: 200,
      height: 100,
    });
  });

  it("元素框比图更窄 ⇒ 上下各留一条边", () => {
    // 元素 200×400 装 2:1 的图 ⇒ 图上那块是 200×100，垂直居中（上面空 150）。
    expect(containRect({ x: 0, y: 0, width: 200, height: 400 }, 2)).toEqual({
      x: 0,
      y: 150,
      width: 200,
      height: 100,
    });
  });

  it("比例刚好一样 ⇒ 原样返回（不动一个像素）", () => {
    expect(containRect({ x: 3, y: 4, width: 200, height: 100 }, 2)).toEqual({
      x: 3,
      y: 4,
      width: 200,
      height: 100,
    });
  });

  it("★ 比例量不到（0／NaN）⇒ 原样退回，不猜", () => {
    expect(containRect({ x: 1, y: 2, width: 30, height: 40 }, 0)).toEqual({
      x: 1,
      y: 2,
      width: 30,
      height: 40,
    });
    expect(containRect({ x: 1, y: 2, width: 30, height: 40 }, Number.NaN)).toEqual({
      x: 1,
      y: 2,
      width: 30,
      height: 40,
    });
  });
});

describe("regionConfirmBlocker：确认按钮为什么还不能点（逐句出处见 `regionSelect.ts`）", () => {
  it("★ 擦除：没有提示词 ⇒ 拦住并说清当前工作流按提示词整图擦除", () => {
    const reason = regionConfirmBlocker({ kind: "erase", boxCount: 0, prompt: "   " });
    expect(reason).not.toBeNull();
    expect(reason).toContain("说明");
    expect(reason).toContain("提示词");
  });

  it("★ 擦除：有文字描述 ⇒ 放行；框计数不再参与判据", () => {
    expect(
      regionConfirmBlocker({ kind: "erase", boxCount: 0, prompt: "擦掉画面左侧的行人" }),
    ).toBeNull();
    // 旧的多框上限已随框选 UI 收口；boxCount 传什么值都不影响判词。
    expect(regionConfirmBlocker({ kind: "erase", boxCount: 99, prompt: "擦掉行人" })).toBeNull();
  });

  it("★ 重绘：只要求提示词（不再要求框）", () => {
    expect(regionConfirmBlocker({ kind: "redraw", boxCount: 0, prompt: "" })).toBe(
      "想要什么效果，请在提示词里写清楚。",
    );
    expect(regionConfirmBlocker({ kind: "redraw", boxCount: 0, prompt: "换成蓝天" })).toBeNull();
    expect(regionConfirmBlocker({ kind: "redraw", boxCount: 1, prompt: "   " })).toContain(
      "提示词",
    );
  });

  it("★ 文字编辑：提示词必填、框**可选**（无框＝整图按提示词改）", () => {
    // 没有提示词 ⇒ 拦住（"改成什么"是这条口唯一的语义来源）。
    expect(regionConfirmBlocker({ kind: "text-edit", boxCount: 0, prompt: "" })).toContain("改");
    expect(regionConfirmBlocker({ kind: "text-edit", boxCount: 0, prompt: "   " })).toContain("改");
    // 只写提示词、不框 ⇒ 放行（无框分支）。
    expect(regionConfirmBlocker({ kind: "text-edit", boxCount: 0, prompt: "把英文改成中文" })).toBeNull();
    // 框了也写了 ⇒ 放行（有框分支）。
    expect(regionConfirmBlocker({ kind: "text-edit", boxCount: 1, prompt: "把英文改成中文" })).toBeNull();
  });
});
