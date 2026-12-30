/** 框选几何与确认判据：归一框、千分 bbox、信箱框换算，以及"为什么还不能确认"。
 *
 * 两套坐标规则：
 * - **归一框** `NormalizedRect`：0–1 浮点，屏幕拖动时用；它相对**图**，不是相对窗口。
 * - **千分框** `NormalizedBBox`：0–999 整数，出网请求体用。
 *
 * 换算必须是 `Math.round(value * 999)` 再夹到 0–999：×1000 会让整幅框算出 1000，
 * 越过 DTO 上限；向下取整又会白白少一格。窄框要在**千分那一层**过滤——归一化后
 * 看着有宽度、换算后两边重合的框发出去，只会换回一次必然失败的请求。
 *
 * 本模块不碰 DOM；界面那一半在 `RegionSelectOverlay.tsx`。
 */

/** 图上那三个 op —— 它们共用这一层框选（文字编辑的框**可选**）。 */
export type RegionSelectKind = "erase" | "redraw" | "text-edit";

/** 屏幕上的框：四边都是 0–1 的比例（相对**图**，不是相对窗口）。 */
export interface NormalizedRect {
  x1: number;
  y1: number;
  x2: number;
  y2: number;
}

/** 出网那种框：四边都是 **0–999 的整数**。 */
export interface NormalizedBBox {
  x1: number;
  y1: number;
  x2: number;
  y2: number;
}

/** 一个点（指针落在图上的归一化位置）。 */
export interface RegionPoint {
  x: number;
  y: number;
}

/** 小于这个边长的拖动不算一个框（默认判据）。 */
export const MIN_SELECTION_SIZE = 1e-3;

/** 千分坐标的满值。 */
export const BBOX_MAX = 999;

/** 把数值夹到 `[lower, upper]`，保持 `Math.min(Math.max(v, lower), upper)` 的次序语义
 *（`lower > upper` 时回 `upper`；NaN 穿过去）。 */
function clampToRange(value: number, lower: number, upper: number): number {
  // 不写兜底分支：NaN 经 max/min 原样穿出，正是上游依赖的穿透语义。
  return Math.min(Math.max(value, lower), upper);
}

/** 把单个坐标夹回 0–1。 */
function clampToUnit(value: number): number {
  return clampToRange(value, 0, 1);
}

/** 升序整理一对端点；任一为 NaN 时两边都保持 NaN（与夹取链同口径）。 */
function ascendingPair(first: number, second: number): [number, number] {
  // 任一端 NaN 就无法排序，两边一起置 NaN，让穿透语义保持到输出。
  if (Number.isNaN(first) || Number.isNaN(second)) {
    return [Number.NaN, Number.NaN];
  }
  if (first > second) {
    return [second, first];
  }
  return [first, second];
}

/** 两点 → 一个"正的"归一框（谁在左上无所谓），四边超界当场夹回。 */
export function normaliseRect(a: RegionPoint, b: RegionPoint): NormalizedRect {
  const horizontal = ascendingPair(a.x, b.x);
  const vertical = ascendingPair(a.y, b.y);
  return {
    x1: clampToUnit(horizontal[0]),
    y1: clampToUnit(vertical[0]),
    x2: clampToUnit(horizontal[1]),
    y2: clampToUnit(vertical[1]),
  };
}

/** 这个框算不算"框"：不是按住没动就松手的那一下。
 *
 * 两边都按 `>= minSize` 判——刚好到阈值算有效；宽度或高度差一点就拒。
 */
export function isValidSelectionRect(
  rect: NormalizedRect | null | undefined,
  minSize: number = MIN_SELECTION_SIZE,
): rect is NormalizedRect {
  if (rect === null || rect === undefined) {
    return false;
  }
  const width = rect.x2 - rect.x1;
  const height = rect.y2 - rect.y1;
  return width >= minSize && height >= minSize;
}

/** 归一值 → 千分整数：先四舍五入，再夹到 0–999。 */
function toThousandths(value: number): number {
  const scaled = Math.round(value * BBOX_MAX);
  return clampToRange(scaled, 0, BBOX_MAX);
}

/** 归一框 → 千分框。入参两端颠倒时这里自己也顺一遍端点顺序，不假设上游一定
 *  normalize 过；四边超界同样夹到 0–999。 */
export function selectionToNormalizedBBox(rect: NormalizedRect): NormalizedBBox {
  const horizontal = ascendingPair(rect.x1, rect.x2);
  const vertical = ascendingPair(rect.y1, rect.y2);
  return {
    x1: toThousandths(horizontal[0]),
    y1: toThousandths(vertical[0]),
    x2: toThousandths(horizontal[1]),
    y2: toThousandths(vertical[1]),
  };
}

/** 换算后的框是否还有面积：宽和高都必须严格为正（NaN 比较为假 ⇒ 丢弃）。 */
function keepsArea(bbox: NormalizedBBox): boolean {
  const hasWidth = bbox.x2 > bbox.x1;
  const hasHeight = bbox.y2 > bbox.y1;
  return hasWidth && hasHeight;
}

/**
 * 一串归一框 → 一串千分框，滤掉换算后宽或高为 0 的退化框。
 *
 * 在千分那一层过滤的原因：窄到 0.0005 的框归一化后"看着是个框"，乘 999 四舍五入
 * 后两边重合——发给后端就是一次必失败的请求。
 */
export function selectionsToNormalizedBBoxes(
  rects: readonly NormalizedRect[],
): NormalizedBBox[] {
  const boxes = rects.map((rect) => selectionToNormalizedBBox(rect));
  return boxes.filter((bbox) => keepsArea(bbox));
}

/** 屏幕上的一块矩形（单位 px）。 */
export interface ScreenRect {
  x: number;
  y: number;
  width: number;
  height: number;
}

/**
 * 把一个矩形按给定宽高比收成**居中的内接矩形**（`object-contain` 的信箱框）。
 *
 * Why 需要它：<img> 是 `object-contain`，元素框的宽高比一般不等于图的宽高比，
 * 图在里面居中留边。框选要的是"图上那一块"，所以先把元素框收成图上真正画出来
 * 的那一块；不这么做，框出来的比例会系统性偏移（错了不报错，只会擦错地方）。
 *
 * 宽高比量不到（非有限值或 ≤ 0）或元素框尺寸非正时原值退回，不猜。
 */
export function containRect(outer: ScreenRect, aspect: number): ScreenRect {
  const aspectUsable = Number.isFinite(aspect) && aspect > 0;
  if (!aspectUsable || outer.width <= 0 || outer.height <= 0) return outer;
  const outerAspect = outer.width / outer.height;
  if (outerAspect > aspect) {
    const fittedWidth = outer.height * aspect;
    return {
      x: outer.x + (outer.width - fittedWidth) / 2,
      y: outer.y,
      width: fittedWidth,
      height: outer.height,
    };
  }
  const fittedHeight = outer.width / aspect;
  return {
    x: outer.x,
    y: outer.y + (outer.height - fittedHeight) / 2,
    width: outer.width,
    height: fittedHeight,
  };
}

/** 确认那一格的入参。 */
export interface RegionConfirmInput {
  readonly kind: RegionSelectKind;
  /** 已经框住的处数（重绘恒 ≤ 1 —— 它只发一个 `bbox`）。 */
  readonly boxCount: number;
  /** 提示词：重绘必填；擦除在默认轨按提示词整图处理，因此也必须非空；
   * 文字编辑必填（"改成什么"是它唯一的语义来源）。 */
  readonly prompt: string;
}

/** 现在还不能确认的理由；`null` ＝可以确认。
 *
 * 三个 op 的判词都只看提示词：
 * - 擦除：默认轨按提示词描述整图擦除，没有描述就无从下手；
 * - 文字编辑：框可选（无框＝整图按提示词改），但"改成什么"必填；
 * - 重绘：框不参与判据，只要提示词。
 */
export function regionConfirmBlocker(input: RegionConfirmInput): string | null {
  const hasPrompt = input.prompt.trim() !== "";
  if (input.kind === "erase") {
    if (!hasPrompt) return "当前工作流会按提示词擦整张图，请说明要擦掉的是什么。";
    return null;
  }
  if (input.kind === "text-edit") {
    if (!hasPrompt) return "先想好改成什么样再提交，例如把包装上的英文换成中文。";
    return null;
  }
  if (!hasPrompt) return "想要什么效果，请在提示词里写清楚。";
  return null;
}
