/** 扩图几何 —— 单元测（2026-10-14 扩图接前端）。
 *
 * 钉的是**六条纯函数**的逐条行为：
 * 框的夹取／拖动／缩放、按比例出框、框+偏移 ⇒ 目标像素。
 * 期望值全部从实读数据算出来（每条的坐标写在 `outpaintGeometry.ts` 头注），
 * **不来自我们的实现反推**。
 */

import { describe, expect, it } from "vitest";
import {
  DEFAULT_IMAGE_OFFSET,
  DEFAULT_OUTPAINT,
  MAX_OUTPAINT_HALF,
  MAX_OUTPAINT_OUTPUT_LONGEST,
  OUTPAINT_SCALE_OPTIONS,
  calcOutpaintRect,
  calcOutpaintRectMove,
  clampImageOffset,
  clampOutpaintRect,
  isOutpaintScaleAllowed,
  outpaintRectForAspectRatio,
  rectToPixelParams,
  scaleRectAroundCenter,
} from "./outpaintGeometry";

describe("扩图几何：常量（逐字）", () => {
  it("框最多向外各 1.5 倍、缺省＝原图大小、偏移缺省＝(0,0)", () => {
    // `MAX_OUTPAINT_HALF = 1.5`／`DEFAULT_OUTPAINT`／
    // `DEFAULT_IMAGE_OFFSET`。
    expect(MAX_OUTPAINT_HALF).toBe(1.5);
    expect(DEFAULT_OUTPAINT).toEqual({ x: 0, y: 0, width: 1, height: 1 });
    expect(DEFAULT_IMAGE_OFFSET).toEqual({ x: 0, y: 0 });
  });

  it("缩放档＝1／1.5／2／3／4，输出最长边上限＝8000px", () => {
    // `OUTPAINT_SCALE_OPTIONS = [1, 1.5, 2, 3, 4]`／
    // `MAX_OUTPAINT_OUTPUT_LONGEST = 8e3`。
    expect([...OUTPAINT_SCALE_OPTIONS]).toEqual([1, 1.5, 2, 3, 4]);
    expect(MAX_OUTPAINT_OUTPUT_LONGEST).toBe(8000);
  });
});

describe("扩图几何：clampOutpaintRect", () => {
  it("左边最多到 -1.5、右边最多到 2.5（x 夹 [-1.5,0]，右/下边夹 [1,2.5]）", () => {
    // ⚑ 宽高由 right − x 反算（那一句就是 `right - x2`）——
    // 所以传进来的 1 不保证原样出去：左上被夹到 -1.5 之后，右边仍是 1 ⇒ 宽变 2.5。
    expect(clampOutpaintRect({ x: -3, y: -3, width: 1, height: 1 })).toEqual({
      x: -1.5,
      y: -1.5,
      width: 2.5,
      height: 2.5,
    });
    // x 被夹到 0，而右边 0.4+1=1.4 仍在 [1,2.5] 内 ⇒ 宽 1.4。
    expect(clampOutpaintRect({ x: 0.4, y: 0.4, width: 1, height: 1 })).toEqual({
      x: 0,
      y: 0,
      width: 1.4,
      height: 1.4,
    });
    // 右下角被拉到 2.5。
    expect(clampOutpaintRect({ x: 0, y: 0, width: 5, height: 5 })).toEqual({
      x: 0,
      y: 0,
      width: 2.5,
      height: 2.5,
    });
  });

  it("★ NaN 入参当场抛 `assertFinite`（不静默穿透到画布）", () => {
    expect(() => clampOutpaintRect({ x: Number.NaN, y: 0, width: 1, height: 1 })).toThrow(
      "扩图几何：rect.x 必须是有限数（收到 NaN）",
    );
    expect(() => clampOutpaintRect({ x: 0, y: 0, width: 1, height: Number.NaN })).toThrow(
      "扩图几何：rect.height 必须是有限数（收到 NaN）",
    );
  });
});

describe("扩图几何：clampImageOffset", () => {
  it("缺省偏移在框内 ⇒ 原样；框往左挪 ⇒ 偏移跟着被夹进框里", () => {
    // xMin = rect.x、xMax = rect.x + rect.width - 1（那两条）。
    expect(clampImageOffset(DEFAULT_OUTPAINT, DEFAULT_IMAGE_OFFSET)).toEqual({ x: 0, y: 0 });
    // ⚠️ 这一格用 toBeCloseTo 而不是 toEqual：xMax 由 -0.4 + 1.4 - 1 算出来，
    // 浮点是 -1.11e-16（不是精确 0）——**这个数不能"修"**，它是浮点计算本身的结果。
    const inside = clampImageOffset({ x: -0.4, y: -0.2, width: 1.4, height: 1.2 }, { x: 0, y: 0 });
    expect(inside.x).toBeCloseTo(0, 10);
    expect(inside.y).toBeCloseTo(0, 10);
    // 框右边缩到 0.6 ⇒ xMax = -0.4 + 1.0 - 1 = -0.4 ⇒ 偏移被推到 -0.4（图被挤出框）。
    const shrunk = clampImageOffset({ x: -0.4, y: 0, width: 1, height: 1 }, { x: 0, y: 0 });
    expect(shrunk.x).toBeCloseTo(-0.4, 10);
  });

  it("★ 框比图小（xMin > xMax）⇒ 夹取回 max、不是 min（顺序怪癖，K1/K3 哨兵）", () => {
    // width=0.5 ⇒ xMin = 0、xMax = 0 + 0.5 − 1 = −0.5 ⇒ min > max。
    // Math.min(Math.max(v, 0), −0.5) 恒回 −0.5（max）；换成"安全版 clamp"或反序会回 0。
    const squashed = clampImageOffset({ x: 0, y: 0, width: 0.5, height: 0.5 }, { x: 0.2, y: -0.3 });
    expect(squashed.x).toBeCloseTo(-0.5, 10);
    expect(squashed.y).toBeCloseTo(-0.5, 10);
  });

  it("★ NaN 穿透：偏移或框为 NaN ⇒ 该轴原样 NaN（本函数无 `assertFinite`，不兜底成 0）", () => {
    const offsetNaN = clampImageOffset(DEFAULT_OUTPAINT, { x: Number.NaN, y: 0 });
    expect(offsetNaN.x).toBeNaN();
    expect(offsetNaN.y).toBe(0);
    const rectNaN = clampImageOffset({ x: Number.NaN, y: 0, width: 1, height: 1 }, { x: 0, y: 0 });
    expect(rectNaN.x).toBeNaN();
    expect(rectNaN.y).toBe(0);
  });
});

describe("扩图几何：calcOutpaintRect 拖手柄", () => {
  it("handle=null ⇒ 原样回", () => {
    const initialRect = { x: 0.1, y: 0.2, width: 0.3, height: 0.4 };
    expect(
      calcOutpaintRect({ initialRect, deltaX: 0.3, deltaY: 0.3, handle: null }),
    ).toBe(initialRect);
  });

  it("拖左上角 ⇒ 左边与上边动、右边与下边不动，之后再夹一遍", () => {
    const next = calcOutpaintRect({
      initialRect: DEFAULT_OUTPAINT,
      deltaX: -0.25,
      deltaY: -0.5,
      handle: "tl",
    });
    expect(next).toEqual({ x: -0.25, y: -0.5, width: 1.25, height: 1.5 });
  });

  it("拖右边 ⇒ 只有右边动（left/top/bottom 三个都不动）", () => {
    const next = calcOutpaintRect({
      initialRect: { x: -0.2, y: 0, width: 1.2, height: 1 },
      deltaX: 0.3,
      deltaY: 0.9,
      handle: "r",
    });
    expect(next).toEqual({ x: -0.2, y: 0, width: 1.5, height: 1 });
  });

  it("拖出界 ⇒ 落回夹取后的框（右边到 2.5 就停）", () => {
    const next = calcOutpaintRect({
      initialRect: DEFAULT_OUTPAINT,
      deltaX: 5,
      deltaY: 5,
      handle: "br",
    });
    expect(next).toEqual({ x: 0, y: 0, width: 2.5, height: 2.5 });
  });
});

describe("扩图几何：calcOutpaintRectMove 整体拖", () => {
  it("原图大小这一档 ⇒ 框动不了（xMin=xMax=0）", () => {
    expect(
      calcOutpaintRectMove({ initialRect: DEFAULT_OUTPAINT, deltaX: 0.4, deltaY: -0.4 }),
    ).toEqual(DEFAULT_OUTPAINT);
  });

  it("放大过的框 ⇒ 可以拖，但左边不出 -1.5、右边不越界", () => {
    const moved = calcOutpaintRectMove({
      initialRect: { x: -0.5, y: -0.5, width: 2, height: 2 },
      deltaX: -0.2,
      deltaY: 0.2,
    });
    expect(moved).toEqual({ x: -0.7, y: -0.3, width: 2, height: 2 });
    // 左边界不是 -1.5：宽 2 的框最多能挪到 1-2 = -1（xMin 那一句左边那项）。
    const floored = calcOutpaintRectMove({
      initialRect: { x: -0.5, y: -0.5, width: 2, height: 2 },
      deltaX: -9,
      deltaY: -9,
    });
    expect(floored.x).toBeCloseTo(-1, 10);
    expect(floored.y).toBeCloseTo(-1, 10);
    expect(floored.width).toBe(2);
    expect(floored.height).toBe(2);
  });

  it("★ 非方框（3×2）⇒ 两轴 movableRange 不同，上／下界分别夹取", () => {
    // width=3 ⇒ x ∈ [-1.5, -0.5]（lower=max(-1.5, 1-3)=-1.5；upper=min(0, 2.5-3)=-0.5）；
    // height=2 ⇒ y ∈ [-1, 0]。两轴区间不同，同一公式写死会当场露馅。
    const floored = calcOutpaintRectMove({
      initialRect: { x: 0, y: 0, width: 3, height: 2 },
      deltaX: -9,
      deltaY: -9,
    });
    expect(floored).toEqual({ x: -1.5, y: -1, width: 3, height: 2 });
    // 往右下拖到头：x 只到 -0.5（宽 3 的框容不下左到 -1.5 同时右不越 2.5），y 到 0。
    const ceiling = calcOutpaintRectMove({
      initialRect: { x: 0, y: 0, width: 3, height: 2 },
      deltaX: 9,
      deltaY: 9,
    });
    expect(ceiling).toEqual({ x: -0.5, y: 0, width: 3, height: 2 });
  });

  it("★ 非方框且只碰一轴边界：y 到 -0.5 就停、x 还在半路（-0.25 原样保留）", () => {
    // width=2 ⇒ x ∈ [-1, 0]；height=1.5 ⇒ y ∈ [-0.5, 0]。
    const moved = calcOutpaintRectMove({
      initialRect: { x: 0, y: 0, width: 2, height: 1.5 },
      deltaX: -0.25,
      deltaY: -0.9,
    });
    expect(moved).toEqual({ x: -0.25, y: -0.5, width: 2, height: 1.5 });
  });
});

describe("扩图几何：scaleRectAroundCenter 缩放档", () => {
  it("scale=1 ⇒ 原样回（一个字都不动）", () => {
    const rect = { x: -0.3, y: -0.1, width: 1.6, height: 1.2 };
    expect(scaleRectAroundCenter(rect, 1)).toEqual(rect);
  });

  it("2 倍 ⇒ 从中心往两边长，长到边界就夹住", () => {
    expect(scaleRectAroundCenter(DEFAULT_OUTPAINT, 2)).toEqual({
      x: -0.5,
      y: -0.5,
      width: 2,
      height: 2,
    });
    // 3 倍会到 ±1.0，仍在 ±1.5 之内 ⇒ 3x3。
    expect(scaleRectAroundCenter(DEFAULT_OUTPAINT, 3)).toEqual({
      x: -1,
      y: -1,
      width: 3,
      height: 3,
    });
  });
});

describe("扩图几何：outpaintRectForAspectRatio 按比例出框", () => {
  it("ratio=null（原始比例）⇒ 缺省框", () => {
    expect(outpaintRectForAspectRatio(null, 1.5)).toEqual(DEFAULT_OUTPAINT);
  });

  it("目标比例与图同 ⇒ 1:1 的框", () => {
    expect(outpaintRectForAspectRatio(1, 1)).toEqual({ x: 0, y: 0, width: 1, height: 1 });
  });

  it("★ 宽图（imageAspect=2）要 1:1 ⇒ 竖着长（height=2、y=-0.5、x=0）", () => {
    // normRatio = 1/2 = 0.5 < 1 ⇒ width=1、height=1/0.5=2；x=0.5-0.5=0、y=0.5-1=-0.5。
    expect(outpaintRectForAspectRatio(1, 2)).toEqual({ x: 0, y: -0.5, width: 1, height: 2 });
  });

  it("★ 竖图（imageAspect=0.5）要 9:16 ⇒ 横着长（width=1.125）", () => {
    // normRatio = (9/16)/0.5 = 1.125 ≥ 1 ⇒ height=1、width=1.125；
    // x = 0.5-0.5625 = -0.0625、y = 0.5-0.5 = 0。
    const rect = outpaintRectForAspectRatio(9 / 16, 0.5);
    expect(rect.width).toBeCloseTo(1.125, 10);
    expect(rect.height).toBe(1);
    expect(rect.x).toBeCloseTo(-0.0625, 10);
    expect(rect.y).toBeCloseTo(0, 10);
  });

  it("要 3:1（超出 1.5 倍上限）⇒ 落到夹取后的框：左 -1、宽 3（右边才封在 2.5）", () => {
    // normRatio=3 ⇒ height=1、width=3；x=0.5-1.5=-1、y=0。
    // clamp 管的是**右/下边**（[1,2.5]）与**左/上边**（[-1.5,0]），不是宽高本身
    // ⇒ x=-1 与 right=2 都在界内，宽就是 3。
    const rect = outpaintRectForAspectRatio(3, 1);
    expect(rect.width).toBe(3);
    expect(rect.height).toBe(1);
    expect(rect.x).toBeCloseTo(-1, 10);
    expect(rect.y).toBeCloseTo(0, 10);
  });
});

describe("扩图几何：rectToPixelParams ＋ isOutpaintScaleAllowed", () => {
  it("框＝原图大小、偏移＝0 ⇒ 目标＝原图尺寸、图贴在 (0,0)", () => {
    expect(rectToPixelParams(DEFAULT_OUTPAINT, DEFAULT_IMAGE_OFFSET, 1024, 768)).toEqual({
      targetWidth: 1024,
      targetHeight: 768,
      offsetX: 0,
      offsetY: 0,
    });
  });

  it("★ 框 2×1.5 倍、左上往外挪半格 ⇒ target=2W×1.5H、图贴在 (0.5W, 0.25H)", () => {
    // targetWidth=round(rect.width*W)、offsetX=round((-rect.x+offset.x)*W)。
    expect(
      rectToPixelParams({ x: -0.5, y: -0.25, width: 2, height: 1.5 }, DEFAULT_IMAGE_OFFSET, 1000, 800),
    ).toEqual({ targetWidth: 2000, targetHeight: 1200, offsetX: 500, offsetY: 200 });
  });

  it("★ 缩放档按**输出最长边 ≤ 8000px** 判：4000×2=8000 放行、4000×3=12000 不放行", () => {
    expect(isOutpaintScaleAllowed(4000, 2)).toBe(true);
    expect(isOutpaintScaleAllowed(4000, 3)).toBe(false);
    expect(isOutpaintScaleAllowed(8000, 1.5)).toBe(false);
    // scale=1 恒放行（第一句就 return true）。
    expect(isOutpaintScaleAllowed(20000, 1)).toBe(true);
  });
});
